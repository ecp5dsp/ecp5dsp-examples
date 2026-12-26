from dataclasses import dataclass

from amaranth import *
from amaranth.lib import enum, wiring
from amaranth.lib.wiring import In, Out

__all__ = [
    "Stage", "WIRE", "REG", "ResetMode", "implementation", "CrossSignature", "Register",
    "Primitive", "check_stages", "check_shared",
]


@dataclass(frozen=True)
class Stage:
    registered: bool = False
    ce: int = 0
    rst: int = 0

    def __post_init__(self):
        if self.ce not in range(4) or self.rst not in range(4):
            raise ValueError(f"Stage: ce/rst must be 0..3, got {self.ce}/{self.rst}")


WIRE = Stage()
REG = Stage(registered=True)


class ResetMode(enum.Enum):
    SYNC = "SYNC"
    ASYNC = "ASYNC"


def check_stages(name, stages):
    used = [s for s in stages.values() if s.registered]
    ce = {s.ce for s in used}
    rst = {s.rst for s in used}
    if len(rst) == 4 and len(used) < len(stages):
        raise ValueError(f"{name}: can't use all 4 rst inputs unless every stage is registered")
    return ce, rst


def check_shared(name, stages):
    used = {k: s for k, s in stages.items() if s.registered}
    for what in ("ce", "rst"):
        if len({getattr(s, what) for s in used.values()}) > 1:
            raise ValueError(f"{name}: {', '.join(used)} must use the same {what}")


def implementation(impl, platform):
    if impl is not None:
        if impl not in ("hw", "sim"):
            raise ValueError(f"impl must be 'hw' or 'sim', not {impl!r}")
        return impl
    return "hw" if getattr(platform, "family", None) == "ecp5" else "sim"


class CrossSignature(wiring.Signature):
    def __init__(self):
        super().__init__({
            "product_used": In(1, init=1),
            "signed_operands": Out(1),
        })


class Register(wiring.Component):
    def __init__(self, shape, stage, reset_mode, *, divided=False):
        self.stage = stage
        self.reset_mode = reset_mode
        self.divided = divided

        super().__init__({
            "d": In(shape),
            "q": Out(shape),
            "ce": In(4, init=0b1111),
            "rst": In(4),
        })

    def elaborate(self, platform):
        m = Module()

        if not self.stage.registered:
            m.d.comb += self.q.eq(self.d)
            return m

        ce = self.ce[self.stage.ce]
        rst = self.rst[self.stage.rst]
        if self.divided:
            phase = Signal()
            m.d.sync += phase.eq(~phase)
            edge = phase if self.reset_mode == ResetMode.ASYNC else ~phase
        else:
            edge = Const(1)

        if self.reset_mode == ResetMode.ASYNC:
            m.domains.arst = cd = ClockDomain(async_reset=True, local=True)
            m.d.comb += cd.clk.eq(ClockSignal())
            m.d.comb += cd.rst.eq(rst)
            with m.If(edge & ce):
                m.d.arst += self.q.eq(self.d)
        else:
            with m.If(edge):
                with m.If(rst):
                    m.d.sync += self.q.eq(0)
                with m.Elif(ce):
                    m.d.sync += self.q.eq(self.d)

        return m


class _Ports:
    def __init__(self, component, internal):
        members = {}
        for name, member in component.signature.members.items():
            if name not in internal:
                members[name] = member
                setattr(self, name, getattr(component, name))
        self.signature = wiring.Signature(members)


class Primitive(wiring.Component):
    def __init__(self, config, impl, stages, internal=()):
        self.config = config
        self.impl = impl
        self._ce_used, self._rst_used = check_stages(type(self).__name__, stages)

        super().__init__()

        self.external = _Ports(self, internal)

    def elaborate(self, platform):
        if implementation(self.impl, platform) == "hw":
            return self._primitive()
        return self._model()

    def _parameters(self, stages, **modes):
        p = {}
        for name, stage in stages.items():
            p[f"REG_{name}_CLK"] = "CLK0" if stage.registered else "NONE"
            p[f"REG_{name}_CE"] = f"CE{stage.ce}"
            p[f"REG_{name}_RST"] = f"RST{stage.rst}"
        return {
            **p,
            **modes,
            "RESETMODE": self.config.reset_mode.value,
            "GSR": "ENABLED" if self.config.gsr else "DISABLED",
        }

    def _instance(self, name, primitive, ports, pins, **last):
        m = Module()

        ports = {"i_CLK0": ClockSignal(), **ports}
        ports.update({f"i_CE{n}": self.ce[n] for n in self._ce_used})
        ports.update({f"i_RST{n}": self.rst[n] for n in self._rst_used})
        for d, pin, sig in pins:
            ports.update({f"{d}_{pin}{i}": sig[i] for i in range(len(sig))})
        parameters = {f"p_{k}": v for k, v in self.parameters().items()}
        m.submodules[name] = Instance(primitive, **parameters, **ports, **last)

        return m
