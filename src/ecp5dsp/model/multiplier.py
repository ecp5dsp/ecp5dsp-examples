from dataclasses import dataclass

from amaranth import *
from amaranth.lib import data, enum
from amaranth.lib.wiring import In, Out

from .common import WIRE, CrossSignature, Primitive, Register, ResetMode, Stage

__all__ = ["SourceB", "MultiplierConfig", "Multiplier18"]


class SourceB(enum.Enum):
    B_SHIFT = "B_SHIFT"
    C_SHIFT = "C_SHIFT"
    B_C_DYNAMIC = "B_C_DYNAMIC"
    HIGHSPEED = "HIGHSPEED"


@dataclass(frozen=True)
class MultiplierConfig:
    input_a: Stage = WIRE
    input_b: Stage = WIRE
    input_c: Stage = WIRE
    pipeline: Stage = WIRE
    output: Stage = WIRE
    source_b: SourceB = SourceB.B_SHIFT
    reset_mode: ResetMode = ResetMode.SYNC
    gsr: bool = True


class _Operand(data.Struct):
    value: 18
    signed: 1


class _Product(data.Struct):
    value: 36
    signed: 1


class Multiplier18(Primitive):
    a: In(18)
    b: In(18)
    c: In(18)
    signed_a: In(1)
    signed_b: In(1)
    source_a: In(1)
    source_b: In(1)
    sri_a: In(18)
    sri_b: In(18)
    ce: In(4, init=0b1111)
    rst: In(4)

    p: Out(36)
    ro_a: Out(18)
    ro_b: Out(18)
    ro_c: Out(18)
    sro_a: Out(18)
    sro_b: Out(18)
    signed_p: Out(1)

    def __init__(self, config=MultiplierConfig(), *, impl=None, highspeed=False, internal=()):
        self.highspeed = highspeed or config.source_b == SourceB.HIGHSPEED
        self.cross = CrossSignature().create(path=("cross",))

        super().__init__(config, impl, self.stages_of(config), internal)

    @staticmethod
    def stages_of(cfg):
        return {
            "input_a": cfg.input_a,
            "input_b": cfg.input_b,
            "input_c": cfg.input_c,
            "pipeline": cfg.pipeline,
            "output": cfg.output,
        }

    def _model(self):
        m = Module()

        cfg = self.config
        m.submodules.reg_input_a = input_a = Register(_Operand, cfg.input_a, cfg.reset_mode)
        m.submodules.reg_input_b = input_b = Register(_Operand, cfg.input_b, cfg.reset_mode)
        m.submodules.reg_input_c = input_c = Register(18, cfg.input_c, cfg.reset_mode, divided=True)
        m.submodules.reg_pipeline = pipeline = Register(_Product, cfg.pipeline, cfg.reset_mode)
        m.submodules.reg_output = output = Register(36, cfg.output, cfg.reset_mode)
        for register in (input_a, input_b, input_c, pipeline, output):
            m.d.comb += register.ce.eq(self.ce)
            m.d.comb += register.rst.eq(self.rst)

        m.d.comb += input_c.d.eq(self.c)
        c = input_c.q

        a_in = Mux(self.source_a, self.sri_a, self.a)
        if cfg.source_b == SourceB.B_SHIFT:
            b_in = Mux(self.source_b, self.sri_b, self.b)
        elif cfg.source_b == SourceB.C_SHIFT:
            b_in = Mux(self.source_b, self.sri_b, c)
        elif cfg.source_b == SourceB.B_C_DYNAMIC:
            b_in = Mux(self.source_b, c, self.b)
        else:
            use_c = Signal()
            m.d.sync += use_c.eq(~use_c)
            b_in = Mux(use_c, c, self.b)

        m.d.comb += input_a.d.value.eq(a_in)
        m.d.comb += input_a.d.signed.eq(self.signed_a)
        m.d.comb += input_b.d.value.eq(b_in)
        m.d.comb += input_b.d.signed.eq(self.signed_b)
        a = input_a.q
        b = input_b.q

        a_ext = Mux(a.signed, a.value.as_signed(), a.value)
        b_ext = Mux(b.signed, b.value.as_signed(), b.value)
        product = Signal(36)
        m.d.comb += product.eq(a_ext * b_ext)

        m.d.comb += pipeline.d.value.eq(Mux(self.cross.product_used, product, 0))
        m.d.comb += pipeline.d.signed.eq(a.signed | b.signed)
        m.d.comb += output.d.eq(pipeline.q.value)
        m.d.comb += [
            self.p.eq(output.q),
            self.signed_p.eq(pipeline.q.signed),
            self.cross.signed_operands.eq(a.signed | b.signed),
            self.sro_a.eq(a.value),
            self.sro_b.eq(b.value),
            self.ro_a.eq(a.value),
            self.ro_b.eq(b.value),
            self.ro_c.eq(c),
        ]

        return m

    def parameters(self):
        cfg = self.config
        stages = {
            "INPUTA": cfg.input_a,
            "INPUTB": cfg.input_b,
            "INPUTC": cfg.input_c,
            "PIPELINE": cfg.pipeline,
            "OUTPUT": cfg.output,
        }
        return self._parameters(
            stages,
            SOURCEB_MODE=cfg.source_b.value,
            HIGHSPEED_CLK="CLK0" if self.highspeed else "NONE")

    def _primitive(self):
        ports = {
            "i_SIGNEDA": self.signed_a,
            "i_SIGNEDB": self.signed_b,
            "i_SOURCEA": self.source_a,
            "i_SOURCEB": self.source_b,
            "o_SIGNEDP": self.signed_p,
        }
        pins = [
            ("i", "A", self.a),
            ("i", "B", self.b),
            ("i", "C", self.c),
            ("i", "SRIA", self.sri_a),
            ("i", "SRIB", self.sri_b),
            ("o", "P", self.p),
            ("o", "SROA", self.sro_a),
            ("o", "SROB", self.sro_b),
            ("o", "ROA", self.ro_a),
            ("o", "ROB", self.ro_b),
            ("o", "ROC", self.ro_c),
        ]
        return self._instance("mult", "MULT18X18D", ports, pins)
