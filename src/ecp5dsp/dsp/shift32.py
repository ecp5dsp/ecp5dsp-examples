# SPDX-License-Identifier: BSD-3-Clause

from amaranth import *
from amaranth.lib import wiring
from amaranth.lib.wiring import In, Out

from ..model import AMux, BMux, CMux, DSPHalf, Operation

__all__ = ["Shift32"]


class Shift32(wiring.Component):
    value: In(32)
    amount: In(5)
    left: In(1)
    arithmetic: In(1)
    result: Out(32)

    def __init__(self, *, impl=None):
        self._impl = impl

        super().__init__()

    def elaborate(self, platform):
        m = Module()

        x = self.value
        amount = self.amount
        left = self.left
        signed = self.arithmetic & ~left

        high = Signal()
        onehot = Signal(18)
        power = Signal(18)
        m.d.comb += high.eq(amount >= 18)
        m.d.comb += onehot.eq(Cat((amount == j) | (amount == j + 18) for j in range(18)))
        m.d.comb += power.eq(Mux(left, onehot, onehot[::-1]))

        m.submodules.dsp = dsp = DSPHalf(impl=self._impl)
        m.d.comb += [
            dsp.mult0.a.eq(x[:18]),
            dsp.mult0.b.eq(power),
            dsp.mult1.a.eq(Cat(x[18:], (signed & x[31]).replicate(4))),
            dsp.mult1.b.eq(power),
            dsp.mult1.signed_a.eq(signed),
            dsp.mult1.source_a.eq(left & high),
            dsp.alu.opcode.a.eq(Mux(high, AMux.ZERO, AMux.MA)),
            dsp.alu.opcode.b.eq(Mux(high & ~left, BMux.MB, BMux.MB_SHL18)),
            dsp.alu.opcode.c.eq(CMux.ZERO),
            dsp.alu.opcode.op.eq(Operation.A_PLUS_B_PLUS_C),
            self.result.eq(Mux(left, dsp.alu.r[:32], dsp.alu.r[17:49])),
        ]

        return m
