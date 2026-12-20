# SPDX-License-Identifier: BSD-3-Clause

import sys
import time

from amaranth import *
from amaranth.lib import io, stream, wiring
from amaranth.lib.wiring import In, Out
from amaranth.sim import Simulator

__all__ = ["Noise", "Streamed", "Frames", "UartTx", "Top", "reference", "capture", "check"]

MAGIC = bytes.fromhex("ec5fd5b9")


class Noise(wiring.Component):
    def __init__(self, width):
        self._width = width

        super().__init__({
            "bits": Out(width),
            "next": In(1),
            "restart": In(1),
        })

    def elaborate(self, platform):
        m = Module()

        states = []
        for j in range(-(-self._width // 64)):
            seed = (0x9E3779B97F4A7C15 * (j + 1)) & (1 << 64) - 1
            x = Signal(64, init=seed, name=f"x{j}")
            a = x ^ (x << 13)[:64]
            b = a ^ (a >> 7)
            with m.If(self.restart):
                m.d.sync += x.eq(seed)
            with m.Elif(self.next):
                m.d.sync += x.eq(b ^ (b << 17)[:64])
            states.append(x)
        m.d.comb += self.bits.eq(Cat(states))

        return m


class Streamed(wiring.Component):
    def __init__(self, core):
        self._core = core
        self._ins = []
        self._outs = []
        for name, member in core.signature.members.items():
            if member.flow == In:
                self._ins.append(getattr(core, name))
            else:
                self._outs.append(getattr(core, name))

        super().__init__({
            "i": In(stream.Signature(len(Cat(self._ins)))),
            "o": Out(stream.Signature(len(Cat(self._outs)))),
        })

    def elaborate(self, platform):
        m = Module()

        m.submodules.core = self._core

        m.d.comb += Cat(self._ins).eq(self.i.p)
        m.d.comb += self.o.p.eq(Cat(self._outs))
        m.d.comb += self.o.valid.eq(self.i.valid)
        m.d.comb += self.i.ready.eq(self.o.ready)

        return m


class Frames(wiring.Component):
    o: Out(stream.Signature(8))

    def __init__(self, core, *, count, flush=0, discard=0, block=None, info=0):
        if "i" not in core.signature.members:
            core = Streamed(core)
        self.core = core
        self.count = count
        self._flush = flush
        self._discard = discard
        self._block = block
        self._info = info
        self.word_bytes = -(-len(Value.cast(core.o.p)) // 8)
        self.length = len(MAGIC) + 4 + count * self.word_bytes

        super().__init__()

    def elaborate(self, platform):
        m = Module()

        restart = Signal()
        m.submodules.core = core = ResetInserter(restart)(self.core)
        payload_i = Value.cast(core.i.p)
        payload_o = Value.cast(core.o.p)
        m.submodules.noise = noise = Noise(len(payload_i))
        header = Array(MAGIC + self._info.to_bytes(4, "little"))

        running = Signal()
        flushing = Signal(range(self._flush + 1), init=self._flush)
        sample = Signal(range(self._block or 1))
        dropping = Signal(range(self._discard + 1), init=self._discard)
        left = Signal(range(self.count + 1), init=self.count)
        at = Signal(range(max(len(header), self.word_bytes)))

        stimulus = Signal.like(payload_i)
        m.d.comb += stimulus.eq(noise.bits)
        m.d.comb += core.i.valid.eq(running)
        m.d.comb += noise.restart.eq(restart)
        if self._block:
            m.d.comb += stimulus[-1].eq(sample == 0)
        m.d.comb += payload_i.eq(Mux(flushing.any(), 0, stimulus))
        with m.If(core.i.valid & core.i.ready):
            with m.If(flushing.any()):
                m.d.sync += flushing.eq(flushing - 1)
            with m.Else():
                m.d.comb += noise.next.eq(1)
                m.d.sync += sample.eq(Mux(sample == (self._block or 1) - 1, 0, sample + 1))

        last_byte = at == self.word_bytes - 1
        with m.If(~running):
            m.d.comb += self.o.valid.eq(1)
            m.d.comb += self.o.p.eq(header[at])
            with m.If(self.o.ready):
                m.d.sync += at.eq(at + 1)
                with m.If(at == len(header) - 1):
                    m.d.sync += at.eq(0)
                    m.d.sync += running.eq(1)
        with m.Elif(left == 0):
            m.d.comb += restart.eq(1)
            m.d.sync += [
                running.eq(0),
                flushing.eq(self._flush),
                sample.eq(0),
                dropping.eq(self._discard),
                left.eq(self.count),
            ]
        with m.Elif(dropping.any()):
            m.d.comb += core.o.ready.eq(1)
            with m.If(core.o.valid):
                m.d.sync += dropping.eq(dropping - 1)
        with m.Else():
            m.d.comb += self.o.valid.eq(core.o.valid)
            m.d.comb += self.o.p.eq(payload_o.word_select(at, 8))
            m.d.comb += core.o.ready.eq(self.o.ready & last_byte)
            with m.If(self.o.valid & self.o.ready):
                m.d.sync += at.eq(Mux(last_byte, 0, at + 1))
                with m.If(last_byte):
                    m.d.sync += left.eq(left - 1)

        return m


class UartTx(wiring.Component):
    i: In(stream.Signature(8))

    def __init__(self, port, *, divisor):
        self._port = port
        self._divisor = divisor

        super().__init__()

    def elaborate(self, platform):
        m = Module()

        m.submodules.buffer = buffer = io.Buffer("o", self._port)

        shift = Signal(10, init=0x3ff)
        bits = Signal(range(11))
        timer = Signal(range(self._divisor))
        m.d.comb += buffer.o.eq(shift[0])
        m.d.comb += self.i.ready.eq(bits == 0)
        with m.If(bits == 0):
            with m.If(self.i.valid):
                m.d.sync += shift.eq(Cat(0, self.i.p, 1))
                m.d.sync += bits.eq(10)
                m.d.sync += timer.eq(self._divisor - 1)
        with m.Elif(timer == 0):
            m.d.sync += shift.eq(Cat(shift[1:], 1))
            m.d.sync += bits.eq(bits - 1)
            m.d.sync += timer.eq(self._divisor - 1)
        with m.Else():
            m.d.sync += timer.eq(timer - 1)

        return m


class Top(Elaboratable):
    def __init__(self, frames, *, baud=115200):
        self._frames = frames
        self._baud = baud

    def elaborate(self, platform):
        m = Module()

        m.submodules.frames = self._frames

        tx = platform.request("uart", 0, dir="-").tx
        divisor = round(platform.default_clk_frequency / self._baud)
        m.submodules.uart = uart = UartTx(tx, divisor=divisor)
        wiring.connect(m, self._frames.o, uart.i)

        return m


def reference(frames, *, frame=0):
    got = []

    async def bench(ctx):
        ctx.set(frames.o.ready, 1)
        while len(got) < (frame + 1) * frames.length:
            byte, = await ctx.tick().sample(frames.o.p).until(frames.o.valid)
            got.append(byte)

    sim = Simulator(frames)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
    return bytes(got[frame * frames.length:])


def capture(port, baud, length, *, timeout=30):
    import serial
    data = b""
    deadline = time.monotonic() + timeout
    with serial.Serial(port, baud, timeout=1) as line:
        line.reset_input_buffer()
        while time.monotonic() < deadline:
            data += line.read(length)
            start = data.find(MAGIC)
            while start >= 0 and start + 2 * length <= len(data):
                if data[start:start + length] == data[start + length:start + 2 * length]:
                    return data[start:start + length]
                start = data.find(MAGIC, start + 1)
    sys.exit(f"no frame on {port} after {timeout}s ({len(data)} bytes read, frame is {length})")


def check(frames, expected, got):
    head = len(MAGIC) + 4
    n = frames.word_bytes

    def words(data):
        return [int.from_bytes(data[k:k + n], "little") for k in range(head, len(data), n)]

    if got[:head] != expected[:head]:
        got_id = got[len(MAGIC):head].hex()
        expected_id = expected[len(MAGIC):head].hex()
        print(f"design id mismatch: got {got_id}, expected {expected_id}")
        return False
    bad = [(k, g, e) for k, (g, e) in enumerate(zip(words(got), words(expected))) if g != e]
    print(f"{frames.count - len(bad)}/{frames.count} outputs match")
    for k, g, e in bad[:10]:
        print(f"  output {k}: got {g:#x}, simulated {e:#x}")
    return not bad
