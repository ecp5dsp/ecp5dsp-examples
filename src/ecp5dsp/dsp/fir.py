# SPDX-License-Identifier: BSD-3-Clause

from amaranth import *
from amaranth.lib import memory, stream, wiring
from amaranth.lib.wiring import In, Out
from amaranth.utils import ceil_log2, exact_log2
from scipy import signal

from ..lib import fixed
from ..model import (REG, Alu54Config, AMux, BMux, CMux, DSPHalf, DSPHalfConfig, Feedback,
                     MultiplierConfig, Operation, PreAdderConfig, PreSourceB, SourceB, Stage,
                     Symmetry)

__all__ = ["FIR18"]


class FIR18(wiring.Component):
    TAP = fixed.SQ(2, 16)
    PRODUCTS = 2
    SHAPE = fixed.SQ(1, 15)
    SAMPLE_BITS = 17
    LATENCY = 3

    def __init__(self, fs, filter_cutoff_hz, filter_order, filter_type='lowpass', prescale=1,
                 stride_i=1, stride_o=1, shape=None, *, taps=None, symmetric=None, impl=None):
        name = type(self).__name__
        shape = self.SHAPE if shape is None else shape
        if taps is None:
            taps = signal.firwin(numtaps=filter_order, cutoff=filter_cutoff_hz, fs=fs,
                                 pass_zero=filter_type, window='hamming')
        if len(taps) != filter_order or filter_order % stride_i:
            raise ValueError(f"{name}: filter_order must be len(taps) and divisible by stride_i")
        if shape.width > self.SAMPLE_BITS:
            raise ValueError(f"{name}: shape is {shape.width} bits, max {self.SAMPLE_BITS}")

        self.shape = shape
        self._impl = impl
        self.stride_i = stride_i
        self.stride_o = stride_o
        self.taps = [fixed.Const(t * prescale, shape=self.TAP).as_value().value for t in taps]

        sym = stride_i == 1 and self.taps == self.taps[::-1]
        if symmetric and not sym:
            raise ValueError(f"{name}: symmetric needs stride_i == 1 and symmetric taps")
        self._symmetric = sym if symmetric is None else symmetric

        if self._symmetric:
            self._terms = (filter_order + 1) // 2
            self._span = filter_order
        else:
            self._terms = filter_order // stride_i
            self._span = filter_order // stride_i
        self._cycles = (self._terms + self.PRODUCTS - 1) // self.PRODUCTS
        self._slots = self.PRODUCTS << ceil_log2(self._cycles)

        super().__init__({
            "i": In(stream.Signature(shape)),
            "o": Out(stream.Signature(shape)),
        })

    def tap_rom(self):
        if self._symmetric:
            phases = 1
        else:
            phases = self.stride_i

        rom = []
        for phase in range(phases):
            for slot in range(self._slots):
                if slot < self._terms:
                    rom.append(self.taps[phase + phases * slot])
                else:
                    rom.append(0)
        return rom

    def elaborate(self, platform):
        m = Module()

        n = len(self.taps)
        s = self.stride_i
        c = self._cycles
        w = self.shape.width
        nt = self.PRODUCTS
        lg = exact_log2(nt)
        hb = max(1, ceil_log2(self._span) - lg)

        pos = Signal(hb + lg)
        high = pos[lg:]
        low = pos[:lg]
        store = Signal()

        wr_ports = []
        newer_ports = []
        older_ports = []
        for a in range(nt):
            m.submodules[f"ram{a}"] = mem = memory.Memory(shape=signed(w), depth=1 << hb, init=[])
            wr = mem.write_port()
            newer_rd = mem.read_port()
            m.d.comb += newer_rd.en.eq(~wr.en)
            m.d.comb += wr.data.eq(self.i.p.as_value())
            m.d.comb += wr.en.eq(store & ((pos + 1)[:lg] == a))
            wr_ports.append(wr)
            newer_ports.append(newer_rd)
            if self._symmetric:
                older_rd = mem.read_port(transparent_for=(wr,))
                older_ports.append(older_rd)

        tw = self.TAP.width
        tap_mask = (1 << tw) - 1
        rom = [tap & tap_mask for tap in self.tap_rom()]
        m.submodules.taps_mem = taps_mem = memory.Memory(
            shape=unsigned(tw), depth=len(rom), init=rom)
        tap_rd = [taps_mem.read_port() for _ in range(nt)]

        stride_i_pos = Signal(range(max(2, s)))
        stride_o_pos = Signal(range(max(2, self.stride_o)))
        first = self.LATENCY
        k = Signal(range(c + first + 1))

        oldest = Signal.like(pos)
        m.d.comb += oldest.eq(pos - (n - 1))

        for a in range(nt):
            newer_at = (high - k - (low < a))[:hb]
            older_at = (oldest[lg:] + k + (oldest[:lg] > a))[:hb]
            if self._symmetric:
                m.d.comb += older_ports[a].addr.eq(older_at)
            shared = Signal(hb, name=f"ram{a}_addr")
            m.d.comb += shared.eq(Mux(self.i.ready, (pos + 1)[lg:], newer_at))
            m.d.comb += wr_ports[a].addr.eq(shared)
            m.d.comb += newer_ports[a].addr.eq(shared)

        for a in range(nt):
            term = Cat((low - a)[:lg], k[:ceil_log2(c)])
            if not self._symmetric and s > 1:
                m.d.comb += tap_rd[a].addr.eq(Cat(term, stride_i_pos))
            else:
                m.d.comb += tap_rd[a].addr.eq(term)

        newer = []
        older = []
        for a in range(nt):
            newer.append(newer_ports[a].data.as_signed())
            if self._symmetric:
                older.append(older_ports[(1 - n - a) % nt].data.as_signed())
            else:
                older.append(C(0, signed(w)))

        middle = None
        if self._symmetric and n % 2:
            middle = []
            for a in range(nt):
                at_cycle = k == (n // 2 >> lg) + 1
                at_ram = (low - a)[:lg] == (n // 2) % nt
                middle.append(at_cycle & at_ram)

        taps = [rd.data for rd in tap_rd]

        running = Signal()
        result = self.datapath(m, newer=newer, older=older, middle=middle, taps=taps,
                               first=k == first, running=running)
        m.d.comb += self.o.p.as_value().eq(result)

        advance = [
            stride_i_pos.eq(Mux(stride_i_pos == s - 1, 0, stride_i_pos + 1)),
            stride_o_pos.eq(Mux(stride_o_pos == self.stride_o - 1, 0, stride_o_pos + 1)),
        ]

        with m.FSM():
            with m.State('WAIT-VALID'):
                m.d.comb += self.i.ready.eq(1)
                m.d.comb += store.eq(self.i.valid & (stride_i_pos == 0))
                with m.If(self.i.valid):
                    with m.If(stride_i_pos == 0):
                        m.d.sync += pos.eq(pos + 1)
                    m.d.sync += k.eq(0)
                    with m.If(stride_o_pos == 0):
                        m.next = 'MAC'
                    with m.Else():
                        m.d.sync += advance

            with m.State('MAC'):
                m.d.comb += running.eq(1)
                m.d.sync += k.eq(k + 1)
                with m.If(k == c - 1 + first):
                    m.next = 'WAIT-READY'

            with m.State('WAIT-READY'):
                m.d.comb += self.o.valid.eq(1)
                with m.If(self.o.ready):
                    m.d.sync += advance
                    m.next = 'WAIT-VALID'

        return m

    def datapath(self, m, *, newer, older, middle, taps, first, running):
        w = self.shape.width
        ft = self.TAP.f_bits

        if middle:
            rst0 = 1
            rst1 = 2
        else:
            rst0 = 0
            rst1 = 0
        pre0 = PreAdderConfig(input_a=REG, input_b=Stage(True, rst=rst0),
                              source_b=PreSourceB.PARALLEL, symmetry=Symmetry.INTERNAL,
                              feedback=Feedback.DISABLED)
        pre1 = PreAdderConfig(input_a=REG, input_b=Stage(True, rst=rst1),
                              source_b=PreSourceB.PARALLEL, symmetry=Symmetry.INTERNAL,
                              feedback=Feedback.SHIFT)
        mult = MultiplierConfig(input_b=REG, pipeline=REG, source_b=SourceB.C_SHIFT)
        held = Stage(True, ce=1)
        alu = Alu54Config(output=held, flags=held, rndpat=1 << (ft - 1),
                          mask01=(1 << (ft + w - 1)) - 1)
        config = DSPHalfConfig(pre0=pre0, pre1=pre1, mult0=mult, mult1=mult, alu=alu)

        m.submodules.dsp = dsp = DSPHalf(config, impl=self._impl)

        m.d.comb += dsp.ce[1].eq(running)
        if middle:
            m.d.comb += dsp.rst[1:3].eq(Cat(middle))

        m.d.comb += [
            dsp.pre0.pa.eq(newer[0]),
            dsp.pre0.pb.eq(older[0]),
            dsp.mult0.signed_a.eq(1),
            dsp.mult0.signed_b.eq(1),
            dsp.pre1.pa.eq(newer[1]),
            dsp.pre1.pb.eq(older[1]),
            dsp.mult1.signed_a.eq(1),
            dsp.mult1.signed_b.eq(1),
        ]
        m.d.comb += [
            dsp.alu.c.eq(Cat(taps[0], C(0, 9), taps[1])),
            dsp.alu.opcode.a.eq(AMux.MA),
            dsp.alu.opcode.b.eq(BMux.MB),
            dsp.alu.opcode.c.eq(Mux(first, CMux.RNDPAT, CMux.R)),
            dsp.alu.opcode.op.eq(Operation.A_PLUS_B_PLUS_C),
        ]

        in_range = dsp.alu.flags.eqzm | dsp.alu.flags.eqom
        lo = -(1 << (w - 1))
        hi = (1 << (w - 1)) - 1
        return Mux(in_range, dsp.alu.r[ft:ft + w], Mux(dsp.alu.r[53], lo, hi))
