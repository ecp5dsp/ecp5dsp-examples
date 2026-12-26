# SPDX-License-Identifier: BSD-3-Clause

import argparse
import importlib
import os
import sys
import zlib
from math import lcm

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from ecp5dsp.dsp.fft18 import FFT18
from ecp5dsp.dsp.fir import FIR18
from ecp5dsp.dsp.mul36 import Mul36
from ecp5dsp.dsp.shift32 import Shift32


def fir_options(p):
    p.add_argument("--samples", type=int, default=500, help="outputs per test frame")
    f = p.add_argument_group("filter")
    f.add_argument("--fs", type=float, default=48000, help="sample rate (Hz)")
    f.add_argument("--cutoff", type=float, default=4000, help="cutoff frequency (Hz)")
    f.add_argument("--order", type=int, default=63, help="number of taps")
    f.add_argument("--type", default="lowpass", choices=("lowpass", "highpass"))
    f.add_argument("--prescale", type=float, default=1, help="tap gain")
    f.add_argument("--stride-i", type=int, default=1, help="interpolation factor")
    f.add_argument("--stride-o", type=int, default=1, help="decimation factor")


def fir_setup(args):
    core = dict(fs=args.fs, filter_cutoff_hz=args.cutoff, filter_order=args.order,
                filter_type=args.type, prescale=args.prescale, stride_i=args.stride_i,
                stride_o=args.stride_o)
    period = lcm(args.stride_i, args.stride_o)
    flush = -(-args.order // period) * period
    return core, dict(count=args.samples, flush=flush, discard=flush // args.stride_o)


def fft_options(p):
    p.add_argument("--size", type=int, default=1024, help="block size (power of 2)")
    p.add_argument("--inverse", action="store_true", help="inverse FFT")
    p.add_argument("--blocks", type=int, default=1, help="blocks per test frame")


def fft_setup(args):
    core = dict(sz=args.size, inverse=args.inverse)
    frame = dict(count=args.blocks * args.size, block=args.size)
    return core, frame


def mul36_options(p):
    p.add_argument("--unsigned", action="store_true", help="unsigned operands")
    p.add_argument("--samples", type=int, default=500, help="products per test frame")


def mul36_setup(args):
    return dict(signed=not args.unsigned), dict(count=args.samples)


def shift32_options(p):
    p.add_argument("--samples", type=int, default=500, help="shifts per test frame")


def shift32_setup(args):
    return dict(), dict(count=args.samples)


CORES = {
    "fir18": (FIR18, fir_options, fir_setup,
              "FIR filter, 16-bit samples, 18-bit taps, using half a DSP tile"),
    "fft18": (FFT18, fft_options, fft_setup,
              "radix-2 FFT, 16-bit samples, using half a DSP tile"),
    "mul36": (Mul36, mul36_options, mul36_setup,
              "combinational 36x36 multiplier using 1 DSP tile"),
    "shift32": (Shift32, shift32_options, shift32_setup,
                "combinational 32-bit barrel shifter using half a DSP tile"),
}


def load_platform(spec):
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)()


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in CORES:
        sys.exit(f"usage: {os.path.basename(sys.argv[0])} {{{','.join(CORES)}}} [options]")
    name = sys.argv[1]
    cls, options, setup, description = CORES[name]
    p = argparse.ArgumentParser(prog=name, description=description,
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument("--build", action="store_true", help="build the bitstream")
    p.add_argument("--program", action="store_true", help="program the bitstream")
    p.add_argument("--test", action="store_true", help="hardware self-test over UART")
    p.add_argument("--area", action="store_true", help="area and Fmax")
    p.add_argument("--verilog", metavar="FILE", help="write verilog")
    p.add_argument("--seeds", type=int, default=5, help="nextpnr seeds for --area")
    p.add_argument("--freq", type=float, default=100, help="target clock for --area (MHz)")
    p.add_argument("--platform", default="boards.soldiercrab:SoldierCrabR3Platform",
                   metavar="MODULE:CLASS", help="amaranth platform")
    p.add_argument("--build-dir", default=os.path.join("build", name))
    p.add_argument("--impl", choices=("hw", "sim"), default="hw",
                   help="DSP primitives (hw) or their models (sim)")
    p.add_argument("--port", default="/dev/ttyACM0", help="serial port for --test")
    p.add_argument("--baud", type=int, default=115200, help="UART baud rate")
    options(p)
    args = p.parse_args(sys.argv[2:])
    if not (args.build or args.program or args.test or args.area or args.verilog):
        p.error("need at least one of --build, --program, --test, --area, --verilog")

    from top.selftest import Frames, Top, capture, check, reference
    core, frame = setup(args)
    info = zlib.crc32(repr((name, sorted(core.items()), sorted(frame.items()))).encode())
    frames = lambda impl: Frames(cls(impl=impl, **core), info=info, **frame)

    toolchain = os.environ.get("ECP5DSP_TOOLCHAIN")
    if toolchain:
        bin_dir = os.path.join(os.path.expanduser(toolchain), "bin")
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ["PATH"]
    if args.build or args.program or args.area:
        platform = load_platform(args.platform)
    if args.verilog:
        from amaranth.back import verilog
        with open(args.verilog, "w") as f:
            f.write(verilog.convert(cls(impl=args.impl, **core), name=cls.__name__))
        print(f"wrote {args.verilog}")
    if args.area:
        from amaranth.back import rtlil
        from top import area
        work = os.path.join(args.build_dir, "area")
        os.makedirs(work, exist_ok=True)
        il = os.path.join(work, "top.il")
        with open(il, "w") as f:
            f.write(rtlil.convert(cls(impl=args.impl, **core), name="top"))
        result = area.measure(il, work, device_options=area.device_options(platform),
                              seeds=args.seeds, freq=args.freq)
        area.report(result, f"{cls.__name__} on {platform.device} ({args.impl})")
    if args.build:
        platform.build(Top(frames(args.impl), baud=args.baud), name="top", build_dir=args.build_dir,
                       do_program=args.program)
        print(f"built {os.path.join(args.build_dir, 'top.bit')}")
    elif args.program:
        from amaranth.build.run import LocalBuildProducts
        platform.toolchain_program(LocalBuildProducts(args.build_dir), "top")
    if args.test:
        simulated = frames("sim")
        ok = check(simulated, reference(simulated), capture(args.port, args.baud, simulated.length))
        print("PASS" if ok else "FAIL")
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
