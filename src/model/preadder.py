from dataclasses import dataclass

from amaranth import *
from amaranth.lib import enum
from amaranth.lib.wiring import In, Out

from .common import WIRE, Primitive, Register, ResetMode, Stage

__all__ = ["PreSourceA", "PreSourceB", "Symmetry", "Feedback", "PreAdderConfig", "PreAdder18"]


class PreSourceA(enum.Enum):
    A_SHIFT = "A_SHIFT"
    C_SHIFT = "C_SHIFT"
    A_C_DYNAMIC = "A_C_DYNAMIC"
    HIGHSPEED = "HIGHSPEED"


class PreSourceB(enum.Enum):
    SHIFT = "SHIFT"
    PARALLEL = "PARALLEL"
    INTERNAL = "INTERNAL"


class Symmetry(enum.Enum):
    DIRECT = "DIRECT"
    INTERNAL = "INTERNAL"


class Feedback(enum.Enum):
    SHIFT = "SHIFT"
    SHIFT_BYPASS = "SHIFT_BYPASS"
    DISABLED = "DISABLED"


@dataclass(frozen=True)
class PreAdderConfig:
    input_a: Stage = WIRE
    input_b: Stage = WIRE
    oppre: Stage = WIRE
    source_a: PreSourceA = PreSourceA.A_SHIFT
    source_b: PreSourceB = PreSourceB.PARALLEL
    symmetry: Symmetry = Symmetry.INTERNAL
    feedback: Feedback = Feedback.SHIFT
    reset_mode: ResetMode = ResetMode.SYNC
    gsr: bool = True


class PreAdder18(Primitive):
    pa: In(18)
    pb: In(18)
    c: In(18)
    source_a: In(1)
    oppre: In(1)
    sri_a: In(18)
    sri_b: In(18)
    ce: In(4, init=0b1111)
    rst: In(4)

    po: Out(18)
    sro_a: Out(18)
    sro_b: Out(18)

    def __init__(self, config=PreAdderConfig(), *, input_c=WIRE, impl=None, highspeed=False,
                 internal=()):
        self.input_c = input_c
        self.highspeed = highspeed or config.source_a == PreSourceA.HIGHSPEED

        super().__init__(config, impl, self.stages_of(config, input_c), internal)

    @staticmethod
    def stages_of(cfg, input_c=WIRE):
        return {
            "input_a": cfg.input_a,
            "input_b": cfg.input_b,
            "input_c": input_c,
            "oppre": cfg.oppre,
        }

    def _model(self):
        m = Module()

        cfg = self.config
        m.submodules.reg_input_a = input_a = Register(18, cfg.input_a, cfg.reset_mode)
        m.submodules.reg_input_b = input_b = Register(18, cfg.input_b, cfg.reset_mode)
        m.submodules.reg_input_c = input_c = Register(18, self.input_c, cfg.reset_mode,
                                                      divided=True)
        m.submodules.reg_oppre = oppre = Register(1, cfg.oppre, cfg.reset_mode)
        for register in (input_a, input_b, input_c, oppre):
            m.d.comb += register.ce.eq(self.ce)
            m.d.comb += register.rst.eq(self.rst)

        m.d.comb += input_c.d.eq(self.c)
        c = input_c.q

        if cfg.source_a == PreSourceA.A_SHIFT:
            a_in = Mux(self.source_a, self.sri_a, self.pa)
        elif cfg.source_a == PreSourceA.C_SHIFT:
            a_in = Mux(self.source_a, self.sri_a, c)
        elif cfg.source_a == PreSourceA.A_C_DYNAMIC:
            a_in = Mux(self.source_a, c, self.pa)
        else:
            use_c = Signal()
            m.d.sync += use_c.eq(~use_c)
            a_in = Mux(use_c, c, self.pa)
        m.d.comb += input_a.d.eq(a_in)
        a = input_a.q

        if cfg.source_b == PreSourceB.SHIFT:
            b_in = self.sri_b
        elif cfg.source_b == PreSourceB.PARALLEL:
            b_in = self.pb
        else:
            b_in = a
        m.d.comb += input_b.d.eq(b_in)
        b = input_b.q

        m.d.comb += oppre.d.eq(self.oppre)

        if cfg.symmetry == Symmetry.DIRECT:
            a_add = self.pa
        else:
            a_add = a
        if cfg.feedback == Feedback.SHIFT:
            sro_b = b
        elif cfg.feedback == Feedback.SHIFT_BYPASS:
            sro_b = a
        else:
            sro_b = self.sri_b
        m.d.comb += self.po.eq(Mux(oppre.q, a_add - b, a_add + b))
        m.d.comb += self.sro_a.eq(a)
        m.d.comb += self.sro_b.eq(sro_b)

        return m

    def parameters(self):
        cfg = self.config
        stages = {
            "INPUTA": cfg.input_a,
            "INPUTB": cfg.input_b,
            "INPUTC": self.input_c,
            "OPPRE": cfg.oppre,
        }
        return self._parameters(
            stages,
            SOURCEA_MODE=cfg.source_a.value,
            HIGHSPEED_CLK="CLK0" if self.highspeed else "NONE",
            SOURCEB_MODE=cfg.source_b.value,
            SYMMETRY_MODE=cfg.symmetry.value,
            FB_MUX=cfg.feedback.value)

    def _primitive(self):
        ports = {
            "i_SOURCEA": self.source_a,
            "i_OPPRE": self.oppre,
        }
        pins = [
            ("i", "PA", self.pa),
            ("i", "PB", self.pb),
            ("i", "C", self.c),
            ("i", "SRIA", self.sri_a),
            ("i", "SRIB", self.sri_b),
            ("o", "PO", self.po),
            ("o", "SROA", self.sro_a),
            ("o", "SROB", self.sro_b),
        ]
        return self._instance("pradd", "PRADD18A", ports, pins)


def check_pair(name, pre, mult):
    if pre.reset_mode != mult.reset_mode or pre.gsr != mult.gsr:
        raise ValueError(f"{name}: pre-adder and multiplier need the same reset_mode and gsr")
