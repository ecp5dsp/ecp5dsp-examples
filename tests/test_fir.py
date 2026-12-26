# amaranth: UnusedElaboratable=no
import numpy as np
import pytest
from scipy import signal

from ecp5dsp.dsp.fir import FIR18
from streams import run_stream

CASES = {
    "lp16":       (dict(fs=48000, filter_cutoff_hz=8000, filter_order=16), "noise"),
    "lp17":       (dict(fs=48000, filter_cutoff_hz=8000, filter_order=17), "noise"),
    "lp31":       (dict(fs=48000, filter_cutoff_hz=4000, filter_order=31), "impulse"),
    "lp63":       (dict(fs=48000, filter_cutoff_hz=2000, filter_order=63), "noise"),
    "lp64":       (dict(fs=48000, filter_cutoff_hz=2000, filter_order=64), "noise"),
    "hp33":       (dict(fs=48000, filter_cutoff_hz=6000, filter_order=33,
                        filter_type="highpass"), "noise"),
    "bp40":       (dict(fs=48000, filter_cutoff_hz=[3000, 9000], filter_order=40,
                        filter_type="bandpass"), "noise"),
    "loud":       (dict(fs=48000, filter_cutoff_hz=8000, filter_order=16, prescale=1.9), "square"),
    "interp4":    (dict(fs=192000, filter_cutoff_hz=20000, filter_order=32, stride_i=4,
                        prescale=4), "noise"),
    "decim2":     (dict(fs=48000, filter_cutoff_hz=10000, filter_order=24, stride_o=2), "noise"),
    "interp3_d2": (dict(fs=144000, filter_cutoff_hz=20000, filter_order=27, stride_i=3,
                        stride_o=2, prescale=3), "noise"),
}
N = 120

STIMULI = {
    "noise":   lambda n, rng: rng.uniform(-1, 1),
    "impulse": lambda n, rng: 1.0 if n == 3 else 0.0,
    "square":  lambda n, rng: 1.0 if (n // 5) % 2 else -1.0,
}


def filtered(core, kind, **stream):
    shape = core.shape
    lsb, full = 2.0 ** -shape.f_bits, 1 << shape.width
    rng = np.random.default_rng(1)
    raw = []
    for n in range(N):
        value = round(STIMULI[kind](n, rng) / lsb)
        raw.append(int(np.clip(value, -full // 2, full // 2 - 1)))
    x = np.array(raw) * lsb
    counted = np.where(np.arange(N) % core.stride_i == 0, x, 0)
    n_out = len(counted[::core.stride_o])
    outs = run_stream(core, [v % full for v in raw], n_out, **stream)
    got = ((np.array(outs) + full // 2) % full - full // 2) * lsb

    def reference(taps):
        y = signal.lfilter(taps, 1, counted)[::core.stride_o]
        return np.clip(y, -full // 2 * lsb, (full // 2 - 1) * lsb)

    return got, reference, lsb


@pytest.mark.parametrize("name", CASES)
def test_fir(name):
    params, kind = CASES[name]
    core = FIR18(impl="sim", **params)
    got, reference, lsb = filtered(core, kind)
    taps = np.array(core.taps) * 2.0 ** -core.TAP.f_bits
    assert np.max(np.abs(got - reference(taps))) < 0.51 * lsb
    if kind == "square":
        assert got.max() == 1 - lsb and got.min() == -1


@pytest.mark.parametrize("name", ["lp17", "lp64", "hp33"])
def test_design(name):
    params, kind = CASES[name]
    core = FIR18(impl="sim", **params)
    got, reference, lsb = filtered(core, kind)
    designed = signal.firwin(numtaps=params["filter_order"], cutoff=params["filter_cutoff_hz"],
                             fs=params["fs"], pass_zero=params.get("filter_type", "lowpass"),
                             window="hamming")
    tap_error = len(core.taps) * 2.0 ** -(core.TAP.f_bits + 1)
    assert np.max(np.abs(got - reference(designed))) < 0.51 * lsb + tap_error


@pytest.mark.parametrize("name", ["lp17", "lp64", "interp3_d2"])
def test_backpressure(name):
    params, kind = CASES[name]
    core = FIR18(impl="sim", **params)
    got, reference, lsb = filtered(core, kind, valid=0.7, ready=0.6)
    taps = np.array(core.taps) * 2.0 ** -core.TAP.f_bits
    assert np.max(np.abs(got - reference(taps))) < 0.51 * lsb
