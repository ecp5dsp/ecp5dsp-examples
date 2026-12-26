from math import cos, pi, sin

import numpy as np
import pytest
from amaranth import *
from amaranth.sim import Simulator

from ecp5dsp.dsp.fft18 import FFT18
from ecp5dsp.lib import fixed

SZ = 16
A = 0.9

STIMULI = {
    "r_impulse":      lambda n: A if n == 0 else 0,
    "i_impulse":      lambda n: A * 1j if n == 0 else 0,
    "all_zero":       lambda n: 0,
    "r_constant":     lambda n: A,
    "i_constant":     lambda n: A * 1j,
    "r_alternate":    lambda n: A if n % 2 == 0 else -A,
    "i_alternate":    lambda n: A * 1j if n % 2 == 0 else -A * 1j,
    "e_bin":          lambda n: A * (cos(3 * 2 * pi * n / SZ) + 1j * sin(3 * 2 * pi * n / SZ)),
    "e_fraction":     lambda n: A * (cos((43 / 7) * 2 * pi * n / SZ) +
                                     1j * sin((43 / 7) * 2 * pi * n / SZ)),
    "r_cos_fraction": lambda n: A * cos((43 / 7) * 2 * pi * n / SZ),
    "r_cos_small":    lambda n: 0.1 * cos((43 / 7) * 2 * pi * n / SZ),
    "i_sin_fraction": lambda n: A * 1j * sin((43 / 7) * 2 * pi * n / SZ),
    "r_pulse":        lambda n: A if n < 4 else 0,
}


def round_trip(sz, stimulus, *, ready=lambda: 1):
    m = Module()
    m.submodules.fft = fft = FFT18(sz=sz, impl="sim")
    m.submodules.ifft = ifft = FFT18(sz=sz, inverse=True, impl="sim")
    m.d.comb += [
        ifft.i.valid.eq(fft.o.valid),
        fft.o.ready.eq(ifft.i.ready),
        ifft.i.p.first.eq(fft.o.p.first),
        ifft.i.p.sample.real.eq(fft.o.p.sample.real),
        ifft.i.p.sample.imag.eq(fft.o.p.sample.imag),
    ]
    shape = fft.shape
    s_i, s_f, s_o = [], [], []

    async def stimulus_i(ctx):
        n = 0
        while True:
            value = complex(stimulus(n))
            real, imag = fixed.Const(value.real, shape=shape), fixed.Const(value.imag, shape=shape)
            ctx.set(fft.i.p, {"first": n % sz == 0, "sample": {"real": real, "imag": imag}})
            ctx.set(fft.i.valid, 1)
            await ctx.tick().until(fft.i.ready)
            s_i.append(real.as_float() + 1j * imag.as_float())
            n += 1

    async def testbench(ctx):
        number = lambda real, imag: real.as_float() + 1j * imag.as_float()
        taps = (fft.o.valid & fft.o.ready, fft.o.p.sample.real, fft.o.p.sample.imag,
                ifft.o.valid & ifft.o.ready, ifft.o.p.sample.real, ifft.o.p.sample.imag)
        ctx.set(ifft.o.ready, ready())
        samples = ctx.tick().sample(*taps)
        async for _, _, f_taken, f_real, f_imag, o_taken, o_real, o_imag in samples:
            if f_taken:
                s_f.append(number(f_real, f_imag))
            if o_taken:
                s_o.append(number(o_real, o_imag))
                if len(s_o) == sz:
                    break
            ctx.set(ifft.o.ready, ready())

    sim = Simulator(m)
    sim.add_clock(1e-6)
    sim.add_testbench(stimulus_i, background=True)
    sim.add_testbench(testbench)
    sim.run()
    return np.array(s_i[:sz]), np.array(s_f[:sz]), np.array(s_o[:sz]), 2.0 ** -shape.f_bits


def check(s_i, s_f, s_o, lsb):
    sz = len(s_i)
    assert np.max(np.abs(s_f - np.fft.fft(s_i, norm="forward"))) < 2 * lsb
    if sz * lsb < 0.5:
        assert np.max(np.abs(s_o - s_i)) < sz * lsb


@pytest.mark.parametrize("name", STIMULI)
def test_fft(name):
    check(*round_trip(SZ, STIMULI[name]))


def test_larger():
    rng = np.random.default_rng(1)
    tone = lambda n: 0.5 * (cos(11.3 * 2 * pi * n / 256) + 1j * sin(40 * 2 * pi * n / 256))
    check(*round_trip(256, tone, ready=lambda: int(rng.random() < 0.6)))
