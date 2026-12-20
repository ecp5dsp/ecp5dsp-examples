import random

from amaranth import *
from amaranth.sim import Simulator


async def put(ctx, stream, payload):
    ctx.set(Value.cast(stream.p), payload)
    ctx.set(stream.valid, 1)
    await ctx.tick().until(stream.ready)
    ctx.set(stream.valid, 0)


async def get(ctx, stream):
    ctx.set(stream.ready, 1)
    payload, = await ctx.tick().sample(Value.cast(stream.p)).until(stream.valid)
    ctx.set(stream.ready, 0)
    return payload


def run_stream(core, xs, n_out, *, valid=1.0, ready=1.0, clocks=200):
    outs = []
    rng = random.Random(2)

    async def stimulus(ctx):
        for x in xs:
            while rng.random() >= valid:
                await ctx.tick()
            await put(ctx, core.i, x)

    async def bench(ctx):
        while len(outs) < n_out:
            while rng.random() >= ready:
                await ctx.tick()
            outs.append(await get(ctx, core.o))

    sim = Simulator(core)
    sim.add_clock(1e-6)
    sim.add_testbench(stimulus, background=True)
    sim.add_testbench(bench)
    sim.run_until(1e-6 * clocks * max(1, len(xs)))
    return outs
