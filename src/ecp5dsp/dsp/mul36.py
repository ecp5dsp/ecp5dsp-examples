# SPDX-License-Identifier: BSD-3-Clause

from amaranth import *
from amaranth.lib import wiring
from amaranth.lib.wiring import In, Out

from ..model import AMux, BMux, CMux, DSPHalf, Operation

__all__ = ["Mul36"]


class Mul36(wiring.Component):
    a: In(36)
    b: In(36)
    p: Out(72)

    def __init__(self, *, signed=True, impl=None):
        self._signed = signed
        self._impl = impl

        super().__init__()

    def elaborate(self, platform):
        m = Module()

        signed = int(self._signed)

        m.submodules.first = first = DSPHalf(impl=self._impl)
        m.submodules.second = second = DSPHalf(impl=self._impl)

        for dsp, a_part, a_signed in ((first, self.a[:18], 0), (second, self.a[18:], signed)):
            b_parts = ((dsp.mult0, self.b[:18], 0), (dsp.mult1, self.b[18:], signed))
            for mul, b_part, b_signed in b_parts:
                m.d.comb += mul.a.eq(a_part)
                m.d.comb += mul.signed_a.eq(a_signed)
                m.d.comb += mul.b.eq(b_part)
                m.d.comb += mul.signed_b.eq(b_signed)
            m.d.comb += dsp.alu.opcode.a.eq(AMux.MA)
            m.d.comb += dsp.alu.opcode.b.eq(BMux.MB_SHL18)
            m.d.comb += dsp.alu.opcode.op.eq(Operation.A_PLUS_B_PLUS_C)

        m.d.comb += [
            first.alu.opcode.c.eq(CMux.ZERO),
            second.alu.opcode.c.eq(CMux.CIN_SHR18),
            second.alu.cin.eq(first.alu.r),
            second.alu.signed_cin.eq(first.alu.signed_r),
            self.p.eq(Cat(first.alu.r[:18], second.alu.r)),
        ]

        return m
