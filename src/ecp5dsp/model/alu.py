from dataclasses import dataclass

from amaranth import *
from amaranth.lib import data, enum
from amaranth.lib.wiring import In, Out

from .common import WIRE, CrossSignature, Primitive, Register, ResetMode, Stage, check_shared

__all__ = [
    "AMux", "BMux", "CMux", "Operation", "Opcode", "Flags", "PatternSource",
    "Alu54Config", "Alu54",
]


class AMux(enum.Enum, shape=2):
    R = 0b00
    MA = 0b01
    C_A = 0b10
    ZERO = 0b11


class BMux(enum.Enum, shape=2):
    MB_SHL18 = 0b00
    MB = 0b01
    C_B = 0b10
    ZERO = 0b11


class CMux(enum.Enum, shape=3):
    ZERO = 0b000
    CIN_SHR18 = 0b001
    CIN = 0b010
    C = 0b011
    C_A = 0b100
    R = 0b101
    RNDPAT = 0b110
    RNDPAT_LOW = 0b111


class Operation(enum.Enum, shape=4):
    A_PLUS_B_PLUS_C = 0b0100
    A_MINUS_B_PLUS_C = 0b0101
    A_PLUS_B_MINUS_C = 0b0110
    A_MINUS_B_MINUS_C = 0b0111
    B_AND_C = 0b1000
    B_OR_C = 0b0011
    B_NAND_C = 0b0000
    B_NOR_C = 0b1011
    B_XOR_C = 0b1110
    B_XNOR_C = 0b1100


ARITHMETIC = {
    Operation.A_PLUS_B_PLUS_C: (1, 1),
    Operation.A_MINUS_B_PLUS_C: (-1, 1),
    Operation.A_PLUS_B_MINUS_C: (1, -1),
    Operation.A_MINUS_B_MINUS_C: (-1, -1),
}


class _OpcodeMux(data.Struct):
    a: AMux
    b: BMux
    c: CMux


class Opcode(data.Struct):
    a: AMux
    b: BMux
    c: CMux
    op: Operation


class Flags(data.Struct):
    eqz: 1
    eqzm: 1
    eqom: 1
    eqpat: 1
    eqpatb: 1
    over: 1
    under: 1
    overunder: 1


class PatternSource(enum.Enum):
    STATIC = "STATIC"
    DYNAMIC = "DYNAMIC"


@dataclass(frozen=True)
class Alu54Config:
    opcode_mux: tuple = (WIRE, WIRE)
    opcode_op: tuple = (WIRE, WIRE)
    input_c_lo: Stage = WIRE
    input_c_hi: Stage = WIRE
    input_cfb: Stage = WIRE
    output: Stage = WIRE
    flags: Stage = WIRE
    mask01: int = 0
    mcpat: int = 0
    maskpat: int = 0
    rndpat: int = 0
    mcpat_source: PatternSource = PatternSource.STATIC
    maskpat_source: PatternSource = PatternSource.STATIC
    legacy: bool = False
    force_zero_barrel_shift: bool = False
    reset_mode: ResetMode = ResetMode.SYNC
    gsr: bool = True


class Alu54(Primitive):
    a: In(36)
    b: In(36)
    ma: In(36)
    mb: In(36)
    signed_ia: In(1)
    signed_ib: In(1)
    c: In(54)
    cin: In(54)
    signed_cin: In(1)
    cfb: In(54)
    opcode: In(Opcode)
    ce: In(4, init=0b1111)
    rst: In(4)

    r: Out(54)
    co: Out(54)
    flags: Out(Flags)
    signed_r: Out(1)

    def __init__(self, config=Alu54Config(), *, impl=None, cross_primitive=False, internal=()):
        check_shared("Alu54", {
            "output": config.output,
            "flags": config.flags,
        })
        check_shared("Alu54", {
            "input_c_lo": config.input_c_lo,
            "input_c_hi": config.input_c_hi,
            "input_cfb": config.input_cfb,
        })

        self.cross_primitive = cross_primitive
        self.cross_a = CrossSignature().flip().create(path=("cross_a",))
        self.cross_b = CrossSignature().flip().create(path=("cross_b",))

        super().__init__(config, impl, self.stages_of(config), internal)

    @staticmethod
    def stages_of(cfg):
        return {
            "opcode_mux_0": cfg.opcode_mux[0],
            "opcode_mux_1": cfg.opcode_mux[1],
            "opcode_op_0": cfg.opcode_op[0],
            "opcode_op_1": cfg.opcode_op[1],
            "input_c_lo": cfg.input_c_lo,
            "input_c_hi": cfg.input_c_hi,
            "input_cfb": cfg.input_cfb,
            "output": cfg.output,
            "flags": cfg.flags,
        }

    def _model(self):
        m = Module()

        cfg = self.config
        m.submodules.reg_mux_0 = mux_0 = Register(_OpcodeMux, cfg.opcode_mux[0], cfg.reset_mode)
        m.submodules.reg_mux_1 = mux_1 = Register(_OpcodeMux, cfg.opcode_mux[1], cfg.reset_mode)
        m.submodules.reg_op_0 = op_0 = Register(Operation, cfg.opcode_op[0], cfg.reset_mode)
        m.submodules.reg_op_1 = op_1 = Register(Operation, cfg.opcode_op[1], cfg.reset_mode)
        m.submodules.reg_c_lo = c_lo = Register(27, cfg.input_c_lo, cfg.reset_mode, divided=True)
        m.submodules.reg_c_hi = c_hi = Register(27, cfg.input_c_hi, cfg.reset_mode, divided=True)
        m.submodules.reg_cfb = cfb = Register(54, cfg.input_cfb, cfg.reset_mode, divided=True)
        m.submodules.reg_output = output = Register(55, cfg.output, cfg.reset_mode)
        m.submodules.reg_flags = flags = Register(Flags, cfg.flags, cfg.reset_mode)
        for register in (mux_0, mux_1, op_0, op_1, c_lo, c_hi, cfb, output, flags):
            m.d.comb += register.ce.eq(self.ce)
            m.d.comb += register.rst.eq(self.rst)

        m.d.comb += mux_0.d.a.eq(self.opcode.a)
        m.d.comb += mux_0.d.b.eq(self.opcode.b)
        m.d.comb += mux_0.d.c.eq(self.opcode.c)
        m.d.comb += mux_1.d.eq(mux_0.q)
        m.d.comb += op_0.d.eq(self.opcode.op)
        m.d.comb += op_1.d.eq(op_0.q)
        m.d.comb += self.cross_a.product_used.eq(mux_0.q.a == AMux.MA)
        m.d.comb += self.cross_b.product_used.eq(
            (mux_0.q.b == BMux.MB) | (mux_0.q.b == BMux.MB_SHL18))

        m.d.comb += c_lo.d.eq(self.c[0:27])
        m.d.comb += c_hi.d.eq(self.c[27:54])
        c = Cat(c_lo.q, c_hi.q)
        m.d.comb += cfb.d.eq(self.cfb)
        if cfg.input_cfb.registered:
            m.d.comb += self.co.eq(cfb.q)

        if self.cross_primitive:
            sign_ia = self.cross_a.signed_operands
            sign_ib = self.cross_b.signed_operands
        else:
            sign_ia = self.signed_ia
            sign_ib = self.signed_ib
        signed_r = sign_ib

        def ext(value, signed):
            return Mux(signed, value.as_signed(), value)

        ma = Signal(55)
        mb = Signal(55)
        c_a = Signal(55)
        c_b = Signal(55)
        m.d.comb += [
            ma.eq(ext(self.ma, self.signed_ia)),
            mb.eq(ext(self.mb, self.signed_ib)),
            c_a.eq(ext(Cat(self.a, c[0:18]), signed_r)),
            c_b.eq(ext(Cat(self.b, c[27:45]), signed_r)),
            self.signed_r.eq(signed_r),
        ]

        r_fb = output.q if cfg.output.registered else Const(0, 55)
        rnd_low = sum(1 << i for i in range(54) if cfg.rndpat & ((2 << i) - 1) == 0)

        a = Signal(55)
        b = Signal(55)
        cc = Signal(55)
        with m.Switch(mux_1.q.a):
            with m.Case(AMux.R):
                m.d.comb += a.eq(r_fb)
            with m.Case(AMux.MA):
                m.d.comb += a.eq(ma)
            with m.Case(AMux.C_A):
                m.d.comb += a.eq(c_a)
            with m.Case(AMux.ZERO):
                m.d.comb += a.eq(0)
        with m.Switch(mux_1.q.b):
            with m.Case(BMux.MB_SHL18):
                m.d.comb += b.eq(ext(self.mb, self.signed_ib) << 18)
            with m.Case(BMux.MB):
                m.d.comb += b.eq(mb)
            with m.Case(BMux.C_B):
                m.d.comb += b.eq(c_b)
            with m.Case(BMux.ZERO):
                m.d.comb += b.eq(0)
        signed_cin = 0 if cfg.force_zero_barrel_shift else self.signed_cin
        with m.Switch(mux_1.q.c):
            with m.Case(CMux.ZERO):
                m.d.comb += cc.eq(0)
            with m.Case(CMux.CIN_SHR18):
                m.d.comb += cc.eq(ext(self.cin[18:54], signed_cin))
            with m.Case(CMux.CIN):
                m.d.comb += cc.eq(ext(self.cin, signed_cin))
            with m.Case(CMux.C):
                both_products = (mux_0.q.a == AMux.MA) & (mux_0.q.b == BMux.MB)
                c_signed = Mux(both_products, sign_ia | sign_ib, signed_r)
                m.d.comb += cc.eq(ext(c, c_signed))
            with m.Case(CMux.C_A):
                m.d.comb += cc.eq(c_a)
            with m.Case(CMux.R):
                m.d.comb += cc.eq(r_fb)
            with m.Case(CMux.RNDPAT):
                m.d.comb += cc.eq(cfg.rndpat)
            with m.Case(CMux.RNDPAT_LOW):
                m.d.comb += cc.eq(rnd_low)

        with m.Switch(op_1.q):
            for operation, (sb, sc) in ARITHMETIC.items():
                with m.Case(operation):
                    m.d.comb += output.d.eq(a + (b if sb > 0 else -b) + (cc if sc > 0 else -cc))
            with m.Case(Operation.B_AND_C):
                m.d.comb += output.d.eq(b & cc)
            with m.Case(Operation.B_OR_C):
                m.d.comb += output.d.eq(b | cc)
            with m.Case(Operation.B_NAND_C):
                m.d.comb += output.d.eq(~(b & cc))
            with m.Case(Operation.B_NOR_C):
                m.d.comb += output.d.eq(~(b | cc))
            with m.Case(Operation.B_XOR_C):
                m.d.comb += output.d.eq(b ^ cc)
            with m.Case(Operation.B_XNOR_C):
                m.d.comb += output.d.eq(~(b ^ cc))
        m.d.comb += self.r.eq(output.q[0:54])

        mask = cfg.mask01 & ((1 << 55) - 1)
        if cfg.mcpat_source == PatternSource.DYNAMIC:
            mcpat = c
        else:
            mcpat = Const(cfg.mcpat, 54)
        if cfg.maskpat_source == PatternSource.DYNAMIC:
            maskpat = c
        else:
            maskpat = Const(cfg.maskpat, 54)

        r = output.d
        eqnor = ~(flags.d.eqzm | flags.d.eqom)
        m.d.comb += [
            flags.d.eqz.eq(r[0:54] == 0),
            flags.d.eqzm.eq((r & ~mask) == 0),
            flags.d.eqom.eq((r | mask) == (1 << 55) - 1),
            flags.d.eqpat.eq((~(r[0:54] ^ mcpat) | maskpat).all()),
            flags.d.eqpatb.eq(((r[0:54] ^ mcpat) | maskpat).all()),
            flags.d.overunder.eq(eqnor),
        ]
        if cfg.legacy:
            with m.If(~(self.signed_ia & self.signed_ib)):
                m.d.comb += flags.d.overunder.eq((r ^ a ^ b ^ cc)[53])
        if cfg.flags.registered:
            m.d.comb += flags.d.over.eq(flags.q.eqzm & eqnor)
            m.d.comb += flags.d.under.eq(flags.q.eqom & eqnor)
        m.d.comb += self.flags.eq(flags.q)

        return m

    def parameters(self):
        cfg = self.config
        stages = {
            "INPUTC0": cfg.input_c_lo,
            "INPUTC1": cfg.input_c_hi,
            "INPUTCFB": cfg.input_cfb,
            "OUTPUT0": cfg.output,
            "OUTPUT1": cfg.output,
            "FLAG": cfg.flags,
            "OPCODEIN_0": cfg.opcode_mux[0],
            "OPCODEIN_1": cfg.opcode_mux[1],
            "OPCODEOP0_0": cfg.opcode_op[0],
            "OPCODEOP0_1": cfg.opcode_op[1],
        }
        return self._parameters(
            stages,
            REG_OPCODEOP1_0_CLK="CLK0" if cfg.opcode_op[0].registered else "NONE",
            REG_OPCODEOP1_1_CLK="CLK0" if cfg.opcode_op[1].registered else "NONE",
            MASK01=f"0x{cfg.mask01:014X}",
            MCPAT=f"0x{cfg.mcpat:014X}",
            MASKPAT=f"0x{cfg.maskpat:014X}",
            RNDPAT=f"0x{cfg.rndpat:014X}",
            MCPAT_SOURCE=cfg.mcpat_source.value,
            MASKPAT_SOURCE=cfg.maskpat_source.value,
            LEGACY="ENABLED" if cfg.legacy else "DISABLED",
            FORCE_ZERO_BARREL_SHIFT="ENABLED" if cfg.force_zero_barrel_shift else "DISABLED")

    def _primitive(self):
        ports = {
            "i_SIGNEDIA": self.signed_ia,
            "i_SIGNEDIB": self.signed_ib,
            "i_SIGNEDCIN": self.signed_cin,
            "o_SIGNEDR": self.signed_r,
        }
        pins = [
            ("i", "A", self.a),
            ("i", "B", self.b),
            ("i", "MA", self.ma),
            ("i", "MB", self.mb),
            ("i", "C", self.c),
            ("i", "CIN", self.cin),
            ("i", "OP", self.opcode.as_value()),
            ("o", "R", self.r),
        ]
        if self.config.input_cfb.registered:
            pins.append(("i", "CFB", self.cfb))
            pins.append(("o", "CO", self.co))
        flags = {
            "o_EQZ": self.flags.eqz,
            "o_EQZM": self.flags.eqzm,
            "o_EQOM": self.flags.eqom,
            "o_EQPAT": self.flags.eqpat,
            "o_EQPATB": self.flags.eqpatb,
            "o_OVER": self.flags.over,
            "o_UNDER": self.flags.under,
            "o_OVERUNDER": self.flags.overunder,
        }
        return self._instance("alu", "ALU54B", ports, pins, **flags)
