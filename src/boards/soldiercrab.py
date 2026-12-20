# SPDX-License-Identifier: BSD-3-Clause

import os
import subprocess

from amaranth.build import Attrs, Clock, Pins, PinsN, Resource
from amaranth.vendor import LatticeECP5Platform
from amaranth_boards.resources import UARTResource

__all__ = ["SoldierCrabR3Platform"]


class SoldierCrabR3Platform(LatticeECP5Platform):
    device      = "LFE5U-25F"
    package     = "BG256"
    speed       = "6"
    default_clk = "clk48"

    resources = [
        Resource("clk48", 0, Pins("A8", dir="i"), Clock(48e6), Attrs(IO_TYPE="LVCMOS33")),

        Resource("led", 0, PinsN("T14", dir="o"), Attrs(IO_TYPE="LVCMOS33")),
        Resource("led", 1, PinsN("T15", dir="o"), Attrs(IO_TYPE="LVCMOS33")),

        UARTResource(0, rx="B7", tx="A6", attrs=Attrs(IO_TYPE="LVCMOS33", PULLMODE="UP")),
    ]
    connectors = []

    def toolchain_program(self, products, name):
        tool = os.environ.get("OPENFPGALOADER", "openFPGALoader")
        with products.extract(f"{name}.bit") as bitstream:
            for attempt in range(3):
                if subprocess.run([tool, "-c", "dirtyJtag", bitstream]).returncode == 0:
                    return
        raise RuntimeError("openFPGALoader failed")
