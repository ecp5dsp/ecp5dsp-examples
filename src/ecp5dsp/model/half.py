from dataclasses import dataclass, field

from amaranth import *
from amaranth.lib import wiring
from amaranth.lib.wiring import In, Out

from .alu import Alu54, Alu54Config
from .common import check_shared, check_stages, implementation
from .multiplier import Multiplier18, MultiplierConfig, SourceB
from .preadder import Feedback, PreAdder18, PreAdderConfig, PreSourceA, check_pair

__all__ = ["DSPHalfConfig", "DSPHalf"]


@dataclass(frozen=True)
class DSPHalfConfig:
    mult0: MultiplierConfig = field(default_factory=MultiplierConfig)
    mult1: MultiplierConfig = field(default_factory=MultiplierConfig)
    alu: Alu54Config = field(default_factory=Alu54Config)
    pre0: PreAdderConfig = None
    pre1: PreAdderConfig = None

    def __post_init__(self):
        alu = self.alu
        check_shared("DSPHalf", {
            "alu.input_c_lo": alu.input_c_lo,
            "alu.input_c_hi": alu.input_c_hi,
            "alu.input_cfb": alu.input_cfb,
            "mult0.input_c": self.mult0.input_c,
            "mult1.input_c": self.mult1.input_c,
        })
        c_regs = {
            "alu.input_c_lo": alu.input_c_lo,
            "alu.input_c_hi": alu.input_c_hi,
            "mult0.input_c": self.mult0.input_c,
            "mult1.input_c": self.mult1.input_c,
        }
        c_registered = {stage.registered for stage in c_regs.values()}
        if len(c_registered) > 1:
            raise ValueError(f"DSPHalf: {', '.join(c_regs)} must be all registered or all wires")

        alu_registered = alu.input_c_lo.registered or alu.output.registered or alu.flags.registered
        reset_modes = {alu.reset_mode, self.mult0.reset_mode, self.mult1.reset_mode}
        if alu_registered and len(reset_modes) > 1:
            raise ValueError("DSPHalf: alu/mult0/mult1 reset_mode must match if alu C, output or "
                             "flags are registered")
        if self.mult0.output.registered:
            raise ValueError("DSPHalf: mult0.output can't be registered, use pipeline")
        if self.mult1.output.registered:
            raise ValueError("DSPHalf: mult1.output can't be registered, use pipeline")

        if self.pre0 is not None and self.pre0.feedback != Feedback.DISABLED:
            raise ValueError("DSPHalf: pre0 needs Feedback.DISABLED")
        if self.pre1 is not None and self.pre1.feedback == Feedback.DISABLED:
            raise ValueError("DSPHalf: pre1 needs Feedback.SHIFT or SHIFT_BYPASS")
        if self.pre0 is not None:
            check_pair("DSPHalf pre0", self.pre0, self.mult0)
        if self.pre1 is not None:
            check_pair("DSPHalf pre1", self.pre1, self.mult1)

        parts = {
            "mult0": Multiplier18.stages_of(self.mult0),
            "mult1": Multiplier18.stages_of(self.mult1),
            "alu": Alu54.stages_of(alu),
        }
        if self.pre0 is not None:
            parts["pre0"] = PreAdder18.stages_of(self.pre0)
        if self.pre1 is not None:
            parts["pre1"] = PreAdder18.stages_of(self.pre1)
        stages = {}
        for part, part_stages in parts.items():
            for name, stage in part_stages.items():
                if part in ("pre0", "pre1") and name == "input_c":
                    continue
                stages[f"{part}.{name}"] = stage
        check_stages("DSPHalf", stages)


class DSPHalf(wiring.Component):
    def __init__(self, config=DSPHalfConfig(), *, impl=None, cross_primitive=True):
        self.config = config
        self.impl = impl
        self.cross_primitive = cross_primitive

        mult0_internal = ["c", "ce", "rst"]
        mult1_internal = ["c", "ce", "rst", "sri_a", "sri_b"]
        alu_internal = ["a", "b", "ma", "mb", "signed_ia", "signed_ib", "ce", "rst"]
        pre0_internal = ["c", "ce", "rst"]
        pre1_internal = ["c", "ce", "rst"]
        mult0_highspeed = False
        mult1_highspeed = False
        if config.pre0 is not None:
            mult0_internal += ["a", "b", "source_a"]
            mult0_highspeed = config.pre0.source_a == PreSourceA.HIGHSPEED
        if config.pre1 is not None:
            mult1_internal += ["a", "b", "source_a"]
            mult1_highspeed = config.pre1.source_a == PreSourceA.HIGHSPEED
        if config.pre0 is not None and config.pre1 is not None:
            pre0_internal.append("sri_b")
            pre1_internal.append("sri_a")

        self._mult0 = Multiplier18(config.mult0, impl=impl, highspeed=mult0_highspeed,
                                   internal=mult0_internal)
        self._mult1 = Multiplier18(config.mult1, impl=impl, highspeed=mult1_highspeed,
                                   internal=mult1_internal)
        self._alu = Alu54(config.alu, impl=impl, cross_primitive=cross_primitive,
                          internal=alu_internal)
        self._pre0 = None
        self._pre1 = None
        if config.pre0 is not None:
            pre0_highspeed = config.mult0.source_b == SourceB.HIGHSPEED
            self._pre0 = PreAdder18(config.pre0, input_c=config.mult0.input_c, impl=impl,
                                    highspeed=pre0_highspeed, internal=pre0_internal)
        if config.pre1 is not None:
            pre1_highspeed = config.mult1.source_b == SourceB.HIGHSPEED
            self._pre1 = PreAdder18(config.pre1, input_c=config.mult1.input_c, impl=impl,
                                    highspeed=pre1_highspeed, internal=pre1_internal)

        members = {
            "ce": In(4, init=0b1111),
            "rst": In(4),
            "mult0": Out(self._mult0.external.signature),
            "mult1": Out(self._mult1.external.signature),
            "alu": Out(self._alu.external.signature),
        }
        if self._pre0 is not None:
            members["pre0"] = Out(self._pre0.external.signature)
        if self._pre1 is not None:
            members["pre1"] = Out(self._pre1.external.signature)

        super().__init__(members)

    def elaborate(self, platform):
        m = Module()

        m.submodules.mult0 = mult0 = self._mult0
        m.submodules.mult1 = mult1 = self._mult1
        m.submodules.alu = alu = self._alu
        pre0 = self._pre0
        pre1 = self._pre1

        wiring.connect(m, wiring.flipped(self.mult0), mult0.external)
        wiring.connect(m, wiring.flipped(self.mult1), mult1.external)
        wiring.connect(m, wiring.flipped(self.alu), alu.external)
        m.d.comb += [
            alu.ma.eq(mult0.p),
            alu.mb.eq(mult1.p),
            alu.a.eq(Cat(mult0.ro_a, mult0.ro_b)),
            alu.b.eq(Cat(mult1.ro_a, mult1.ro_b)),
            alu.signed_ia.eq(mult0.signed_p),
            alu.signed_ib.eq(mult1.signed_p),
            mult0.c.eq(alu.c[0:18]),
            mult1.c.eq(alu.c[27:45]),
            mult1.sri_a.eq(mult0.sro_a),
            mult1.sri_b.eq(mult0.sro_b),
        ]

        if pre0 is not None:
            m.submodules.pre0 = pre0
            wiring.connect(m, wiring.flipped(self.pre0), pre0.external)
            m.d.comb += mult0.a.eq(pre0.po)
            m.d.comb += mult0.b.eq(pre0.pb)
            m.d.comb += pre0.c.eq(mult0.c)
            m.d.comb += mult0.source_a.eq(0)
        if pre1 is not None:
            m.submodules.pre1 = pre1
            wiring.connect(m, wiring.flipped(self.pre1), pre1.external)
            m.d.comb += mult1.a.eq(pre1.po)
            m.d.comb += mult1.b.eq(pre1.pb)
            m.d.comb += pre1.c.eq(mult1.c)
            m.d.comb += mult1.source_a.eq(0)
        if pre0 is not None and pre1 is not None:
            m.d.comb += pre1.sri_a.eq(pre0.sro_a)
            m.d.comb += pre0.sri_b.eq(pre1.sro_b)

        for part in (mult0, mult1, alu, pre0, pre1):
            if part is not None:
                m.d.comb += part.ce.eq(self.ce)
                m.d.comb += part.rst.eq(self.rst)

        if implementation(self.impl, platform) == "sim" and self.cross_primitive:
            wiring.connect(m, mult0.cross, alu.cross_a)
            wiring.connect(m, mult1.cross, alu.cross_b)

        return m
