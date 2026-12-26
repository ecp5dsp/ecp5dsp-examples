# SPDX-License-Identifier: BSD-3-Clause

from math import cos, pi, sin

from amaranth import *
from amaranth.lib import data, memory, stream, wiring
from amaranth.lib.wiring import In, Out
from amaranth.utils import exact_log2

from ..lib import fixed
from ..model import (REG, AMux, Alu54Config, BMux, CMux, DSPHalf, DSPHalfConfig, Feedback,
                     MultiplierConfig, Operation, PreAdderConfig, PreSourceB, Stage, Symmetry)

__all__ = ["FFT18"]


class FFT18(wiring.Component):
    TWIDDLE = fixed.SQ(2, 16)

    def __init__(self, sz=1024, shape=fixed.SQ(1, 15), *, inverse=False, impl=None):
        self._sz = sz
        self.shape = shape
        self._inverse = inverse
        self._impl = impl
        self._n_stages = exact_log2(sz)
        if shape.width > 16 or self._n_stages < 2:
            raise ValueError(f"FFT18: need shape <= 16 bits and sz >= 4, "
                             f"got {shape.width} bits and sz={sz}")
        self.value = fixed.SQ(shape.i_bits + 1, shape.f_bits + 1)

        one = 1 << self.TWIDDLE.f_bits
        self._rom = []
        for k in range(sz // 2):
            angle = 2 * pi * k / sz
            self._rom.append(round(one * cos(angle)))
            self._rom.append(round(one * sin(angle)))

        self._shift = self.TWIDDLE.f_bits + (0 if inverse else 1)
        self._rounding = (1 << (self._shift - 1)) - 1

        sample_i = data.StructLayout({"real": shape, "imag": shape})
        sample_o = data.StructLayout({"real": self.value, "imag": self.value})
        super().__init__({
            "i": In(stream.Signature(data.StructLayout({"sample": sample_i, "first": 1}))),
            "o": Out(stream.Signature(data.StructLayout({"sample": sample_o, "first": 1}))),
        })

    def elaborate(self, platform):
        m = Module()

        sz = self._sz
        n = self._n_stages
        ft = self.TWIDDLE.f_bits
        vw = self.value.width
        forward = not self._inverse

        m.submodules.sequencer = seq = Module()
        m.submodules.datapath = dp = Module()

        m.submodules.re = re_ram = memory.Memory(shape=signed(vw), depth=sz, init=[])
        re_rd = re_ram.read_port()
        re_wr = re_ram.write_port()
        re_addr = Signal(n)
        re_reading = Signal()
        seq.d.comb += re_rd.addr.eq(re_addr)
        seq.d.comb += re_wr.addr.eq(re_addr)
        seq.d.comb += re_rd.en.eq(re_reading & ~re_wr.en)

        m.submodules.im = im_ram = memory.Memory(shape=signed(vw), depth=sz, init=[])
        im_rd = im_ram.read_port()
        im_wr = im_ram.write_port()
        im_addr = Signal(n)
        im_reading = Signal()
        seq.d.comb += im_rd.addr.eq(im_addr)
        seq.d.comb += im_wr.addr.eq(im_addr)
        seq.d.comb += im_rd.en.eq(im_reading & ~im_wr.en)

        m.submodules.w = w_rom = memory.Memory(shape=signed(18), depth=sz, init=self._rom)
        w0 = w_rom.read_port()
        w1 = w_rom.read_port()

        t = Signal(n + 2)
        ph = t[:2]
        c = t[2:]
        below = Signal(n)
        ring = Signal(n + 1, init=1 << n)
        at = ring[:n]
        idle = ring[n]
        in_stage = Signal()
        loading = Signal()

        j = Signal(n)
        ab = Signal()
        base = Signal(n)
        fill = Cat(Mux(below[p] | idle, ab, c[p]) for p in range(n))
        seq.d.comb += j.eq(Mux(loading, c[::-1], c))
        seq.d.comb += ab.eq(~ph[1])
        seq.d.comb += base.eq(j + fill + ab)

        re_w = Signal(n)
        im_w = Signal(n)
        with seq.If(ph == 3):
            seq.d.sync += re_w.eq(base)
        with seq.Elif(ph == 1):
            seq.d.sync += re_w.eq(re_w | at)
            seq.d.sync += im_w.eq(re_w)
        with seq.If(ph == 3):
            seq.d.sync += im_w.eq(im_w | at)
        seq.d.comb += re_addr.eq(Mux(ph[0] ^ ph[1], re_w, base))
        seq.d.comb += im_addr.eq(Mux(in_stage & ~(ph[0] ^ ph[1]), im_w, base))

        restart = Signal()
        k = Signal(n - 1)
        k_mul = Signal(n - 1)
        w0_addr = Signal(n, init=1)
        k_step = Cat(at[n - 1 - q] for q in range(n - 1))
        with seq.If(restart):
            seq.d.sync += k.eq(0)
        with seq.Elif(ph == 3):
            seq.d.sync += k.eq(k + k_step)
        with seq.If(ph == 1):
            seq.d.sync += k_mul.eq(k)
        with seq.If(~ph[0]):
            seq.d.sync += w0_addr.eq(1)
        with seq.Else():
            seq.d.sync += w0_addr.eq(Cat(ph[1] ^ forward, k))
        seq.d.comb += w0.addr.eq(w0_addr)
        seq.d.comb += w1.addr.eq(Cat(ph[1] ^ forward, k_mul))

        mult = MultiplierConfig(input_b=Stage(True, ce=1), pipeline=REG)
        pre = PreAdderConfig(input_a=REG, source_b=PreSourceB.INTERNAL, symmetry=Symmetry.DIRECT,
                             feedback=Feedback.DISABLED)
        config = DSPHalfConfig(pre0=pre, mult0=mult, mult1=mult, alu=Alu54Config(output=REG))
        m.submodules.dsp = dsp = DSPHalf(config, impl=self._impl)

        if forward:
            b_first = im_rd.data
            b_second = re_rd.data
        else:
            b_first = re_rd.data
            b_second = im_rd.data
        dp.d.comb += [
            dsp.ce.eq(Cat(1, ph == 2, 1, 1)),
            dsp.pre0.pa.eq(w0.data),
            dsp.pre0.oppre.eq(~ph[0]),
            dsp.pre0.pb.eq(b_first),
            dsp.mult1.a.eq(w1.data),
            dsp.mult1.b.eq(b_second),
        ]
        for mul in (dsp.mult0, dsp.mult1):
            dp.d.comb += mul.signed_a.eq(1)
            dp.d.comb += mul.signed_b.eq(1)

        a_part = Signal.like(re_rd.data)
        with dp.If(ph == 0):
            dp.d.sync += a_part.eq(re_rd.data)
        with dp.Elif(ph == 1):
            dp.d.sync += a_part.eq(im_rd.data)

        if forward:
            minus = ph[0] ^ ph[1]
        else:
            minus = ~(ph[0] ^ ph[1])
        c_part = Mux(ph == 0, re_rd.data, a_part)
        dp.d.comb += [
            dsp.alu.c.eq(Cat(Const(self._rounding, ft), c_part).as_signed()),
            dsp.alu.opcode.a.eq(AMux.MA),
            dsp.alu.opcode.b.eq(BMux.MB),
            dsp.alu.opcode.c.eq(CMux.C),
            dsp.alu.opcode.op.eq(Mux(minus, Operation.A_MINUS_B_PLUS_C, Operation.A_PLUS_B_PLUS_C)),
        ]

        result = dsp.alu.r[self._shift:self._shift + vw]
        with dp.If(loading):
            dp.d.comb += re_wr.data.eq(self.i.p.sample.real.as_value().as_signed() << 1)
            dp.d.comb += im_wr.data.eq(self.i.p.sample.imag.as_value().as_signed() << 1)
        with dp.Else():
            dp.d.comb += re_wr.data.eq(result)
            dp.d.comb += im_wr.data.eq(result)
        dp.d.comb += self.o.p.sample.real.as_value().eq(re_rd.data)
        dp.d.comb += self.o.p.sample.imag.as_value().eq(im_rd.data)

        step = Signal()
        start = Signal()
        stage_end = Signal()
        with seq.If(restart):
            seq.d.sync += t.eq(0)
        with seq.Elif(step):
            seq.d.sync += t.eq(Cat(ph | (~in_stage).replicate(2), c) + 1)
        with seq.If(start):
            seq.d.sync += below.eq(0)
        with seq.Elif(stage_end):
            seq.d.sync += below.eq(Cat(1, below[:-1]))
        with seq.If(start | stage_end):
            seq.d.sync += ring.eq(Cat(ring[n], ring[:n]))

        with seq.FSM():
            with seq.State("LOAD"):
                seq.d.comb += self.i.ready.eq(1)
                seq.d.comb += loading.eq(1)
                with seq.If(self.i.valid & (c.any() | self.i.p.first)):
                    seq.d.comb += re_wr.en.eq(1)
                    seq.d.comb += im_wr.en.eq(1)
                    seq.d.comb += step.eq(1)
                    with seq.If(c.all()):
                        seq.d.comb += restart.eq(1)
                        seq.d.comb += start.eq(1)
                        seq.next = "STAGE"

            with seq.State("STAGE"):
                first = c.any()
                last = c[n - 1] & c[0]
                seq.d.comb += [
                    in_stage.eq(1),
                    step.eq(1),
                    re_reading.eq(~(ph[0] ^ ph[1])),
                    im_reading.eq(ph[0] ^ ph[1]),
                    re_wr.en.eq((ph[0] ^ ph[1]) & first & ~last),
                    im_wr.en.eq(Mux(ph[0], ph[1] & first & ~last, ~ph[1] & c[1:].any())),
                    restart.eq(last),
                    stage_end.eq(last),
                ]
                with seq.If(last & at[n - 1]):
                    seq.d.sync += self.o.p.first.eq(1)
                    seq.next = "OUTPUT"

            with seq.State("OUTPUT"):
                seq.d.comb += re_reading.eq(1)
                seq.d.comb += im_reading.eq(1)
                seq.next = "READOUT"

            with seq.State("READOUT"):
                seq.d.comb += self.o.valid.eq(1)
                with seq.If(self.o.ready):
                    seq.d.comb += step.eq(1)
                    seq.d.comb += restart.eq(c.all())
                    seq.d.sync += self.o.p.first.eq(0)
                    seq.next = "OUTPUT"
                    with seq.If(c.all()):
                        seq.next = "LOAD"

        return m
