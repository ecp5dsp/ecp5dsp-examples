import random

import pytest
from amaranth.sim import Simulator

from ecp5dsp.dsp.mul36 import Mul36


def operands(n, seed=1):
    rng = random.Random(seed)
    corners = [0, 1, (1 << 36) - 1, 1 << 35, (1 << 35) - 1, (1 << 18) - 1, 1 << 18, 1 << 17]
    pairs = [(a, b) for a in corners for b in corners]
    while len(pairs) < n:
        pair = []
        for _ in range(2):
            value = rng.getrandbits(rng.randint(1, 36))
            pair.append(value ^ rng.choice((0, (1 << 36) - 1)))
        pairs.append(tuple(pair))
    return pairs[:n]


def product(a, b, signed):
    if signed:
        a, b = (v - (1 << 36) if v >> 35 else v for v in (a, b))
    return a * b & (1 << 72) - 1


@pytest.mark.parametrize("signed", [True, False])
def test_product(signed):
    core = Mul36(signed=signed, impl="sim")

    async def bench(ctx):
        for a, b in operands(300):
            ctx.set(core.a, a)
            ctx.set(core.b, b)
            await ctx.delay(1e-9)
            assert ctx.get(core.p) == product(a, b, signed)

    sim = Simulator(core)
    sim.add_testbench(bench)
    sim.run()
