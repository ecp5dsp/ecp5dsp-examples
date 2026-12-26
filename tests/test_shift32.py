import random

from amaranth.sim import Simulator

from ecp5dsp.dsp.shift32 import Shift32

M = (1 << 32) - 1
OPERATIONS = [(1, 0), (0, 0), (0, 1), (1, 1)]


def shift(x, s, left, signed):
    if left:
        return x << s & M
    return (x - (1 << 32) if signed and x >> 31 else x) >> s & M


def cases():
    rng = random.Random(1)
    values = [0, 1, M, 1 << 31, (1 << 31) - 1, 0x80000001, 0x12345678, 0xfedcba98]
    values += [rng.getrandbits(32) for _ in range(8)]
    return [(x, s, left, signed) for left, signed in OPERATIONS for x in values for s in range(32)]


def test_shift():
    core = Shift32(impl="sim")

    async def bench(ctx):
        for x, s, left, signed in cases():
            ctx.set(core.value, x)
            ctx.set(core.amount, s)
            ctx.set(core.left, left)
            ctx.set(core.arithmetic, signed)
            await ctx.delay(1e-9)
            assert ctx.get(core.result) == shift(x, s, left, signed)

    sim = Simulator(core)
    sim.add_testbench(bench)
    sim.run()
