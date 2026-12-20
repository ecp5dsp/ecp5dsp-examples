# SPDX-License-Identifier: BSD-3-Clause

import argparse
import json
import os
import re
import statistics
import subprocess
import sys

__all__ = ["measure", "report"]

CELLS = [
    "LUT4", "CCU2C", "PFUMX", "L6MUX21", "TRELLIS_FF", "TRELLIS_DPR16X4", "DP16KD", "MULT18X18D",
    "ALU54B", "PRADD18A",
]


def _tool(name):
    return os.environ.get(name.upper().replace("-", "_"), name)


def _stat(il, work, name, flatten):
    out = os.path.join(work, f"{name}.stat.json")
    json_out = "-json " + os.path.join(work, "top.json") if flatten else ""
    script = (f"read_rtlil {il}; synth_ecp5 -top top {'' if flatten else '-noflatten'} "
              f"{json_out}; tee -q -o {out} stat -json")
    log = os.path.join(work, f"{name}.yosys.log")
    subprocess.run([_tool("yosys"), "-q", "-l", log, "-p", script], check=True)
    with open(out) as f:
        modules = json.load(f)["modules"]
    counts = {}
    for module, stat in modules.items():
        cells = {k.lstrip("\\"): v for k, v in stat["num_cells_by_type"].items()}
        counts[module.lstrip("\\")] = {
            k: v for k, v in cells.items() if k in CELLS or not k.startswith(("top", "$"))
        }
    return counts


def measure(il, work, *, device_options, seeds=5, freq=100.0):
    os.makedirs(work, exist_ok=True)
    cells = _stat(il, work, "flat", True)["top"]
    parts = _stat(il, work, "parts", False)
    runs = []
    for seed in range(1, seeds + 1):
        log = os.path.join(work, f"pnr{seed}.log")
        runs.append((log, subprocess.Popen(
            [_tool("nextpnr-ecp5"), *device_options, "--freq", str(freq), "--seed", str(seed),
             "--timing-allow-fail", "--json", os.path.join(work, "top.json"), "--log", log, "-q"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)))
    fmax, clock = [], None
    for log, process in runs:
        if process.wait():
            raise RuntimeError(f"nextpnr failed: see {log}")
        with open(log) as f:
            found = re.findall(r"Max frequency for clock\s+'(.*)': ([0-9.]+) MHz", f.read())
        clocks = {name: float(mhz) for name, mhz in found}
        if clocks:
            clock = min(clocks, key=clocks.get)
            fmax.append(clocks[clock])
    return dict(cells=cells, parts=parts, fmax=fmax, clock=clock, freq=freq)


def luts(cells):
    return cells.get("LUT4", 0) + 2 * cells.get("CCU2C", 0) + 4 * cells.get("TRELLIS_DPR16X4", 0)


def report(result, title="", file=sys.stdout):
    def cell_order(item):
        return (CELLS + [item[0]]).index(item[0])

    def row(name, cells):
        counted = ("LUT4", "CCU2C", "TRELLIS_FF", "TRELLIS_DPR16X4")
        other = {k: v for k, v in cells.items() if k not in counted}
        rest = " ".join(f"{v} {k}" for k, v in sorted(other.items(), key=cell_order))
        return f"  {name:28s} {luts(cells):6d} {cells.get('TRELLIS_FF', 0):6d}   " + rest

    total = result["cells"]
    print(f"{title}\n  {'':28s} {'LUTs':>6s} {'FFs':>6s}", file=file)
    print(row("total (flattened)", total), file=file)
    print(f"  {'':28s} ({total.get('LUT4', 0)} LUT4, {total.get('CCU2C', 0)} carry cells, "
          f"{total.get('TRELLIS_DPR16X4', 0)} 16x4 RAMs)", file=file)
    for name, cells in sorted(result["parts"].items()):
        if luts(cells) or cells.get("TRELLIS_FF") or len(cells) > 0:
            print(row("top" if name == "top" else name.removeprefix("top."), cells), file=file)
    fmax = sorted(result["fmax"])
    if not fmax:
        print("  no Fmax (no registers)", file=file)
        return
    print(f"  Fmax ({len(fmax)} seeds, target {result['freq']:g} MHz): "
          f"median {statistics.median(fmax):.1f}, worst {fmax[0]:.1f}, best {fmax[-1]:.1f} MHz",
          file=file)


def device_options(platform):
    return [*platform._nextpnr_device_options[platform.device].split(),
            "--package", platform._nextpnr_package_options[platform.package].upper(),
            "--speed", str(platform.speed)]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("il", help="RTLIL file (top module `top`)")
    p.add_argument("--work", default=None, help="working directory")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--freq", type=float, default=100)
    p.add_argument("--device", default="--25k --package CABGA256 --speed 6",
                   help="nextpnr device options")
    args = p.parse_args()
    toolchain = os.environ.get("ECP5DSP_TOOLCHAIN")
    if toolchain:
        bin_dir = os.path.join(os.path.expanduser(toolchain), "bin")
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ["PATH"]
    work = args.work or os.path.splitext(args.il)[0] + ".area"
    result = measure(args.il, work, device_options=args.device.split(), seeds=args.seeds,
                     freq=args.freq)
    report(result, args.il)


if __name__ == "__main__":
    main()
