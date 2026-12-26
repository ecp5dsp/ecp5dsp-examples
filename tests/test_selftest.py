from amaranth.lib import io
from amaranth.sim import Simulator

from ecp5dsp.dsp.fir import FIR18
from top.selftest import MAGIC, Frames, UartTx, reference


def test_frames_repeat():
    def make():
        core = FIR18(fs=48000, filter_cutoff_hz=8000, filter_order=17, impl="sim")
        return Frames(core, count=40, flush=17, discard=17, info=0x12345678)

    first, third = reference(make()), reference(make(), frame=2)
    assert first == third and len(first) == 8 + 2 * 40
    assert first[:4] == MAGIC and first[4:8] == bytes.fromhex("78563412")
    assert len(set(first[8:])) > 10


def test_uart():
    port = io.SimulationPort("o", 1)
    dut = UartTx(port, divisor=4)
    bits = []

    async def bench(ctx):
        ctx.set(dut.i.p, 0xa5)
        ctx.set(dut.i.valid, 1)
        await ctx.tick().until(dut.i.ready)
        ctx.set(dut.i.valid, 0)
        for _ in range(10):
            bits.append(ctx.get(port.o))
            await ctx.tick().repeat(4)
        assert ctx.get(port.o) == 1 and ctx.get(dut.i.ready)

    sim = Simulator(dut)
    sim.add_clock(1e-6)
    sim.add_testbench(bench)
    sim.run()
    assert bits == [0, 1, 0, 1, 0, 0, 1, 0, 1, 1]
