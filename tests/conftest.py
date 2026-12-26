import os
import re
from pathlib import Path

import gdstk
import pytest

from sramgen.tech import load_tech

HD = Path(os.environ.get("PDK_ROOT", "")) / "sky130A/libs.ref/sky130_fd_sc_hd"
INV = "sky130_fd_sc_hd__inv_1"
TAP = "sky130_fd_sc_hd__tapvpwrvgnd_1"


@pytest.fixture(scope="session")
def tech():
    return load_tech(Path("tech/sky130.yaml"))


def _cells():
    lib = gdstk.read_gds(HD / "gds/sky130_fd_sc_hd.gds")
    return {c.name: c for c in lib.cells}


def _write(path, *tops):
    lib = gdstk.Library()
    seen = {}
    for top in tops:
        for c in [top, *top.dependencies(True)]:
            seen[c.name] = c
    lib.add(*seen.values())
    lib.write_gds(path)
    return path


@pytest.fixture
def drc_gds(tmp_path):
    """Tap cell abutted to an inverter. bad=True adds two met1 shapes 0.05 um apart."""
    def make(bad=False):
        cells = _cells()
        top = gdstk.Cell("fixture")
        top.add(gdstk.Reference(cells[TAP], (0, 0)), gdstk.Reference(cells[INV], (0.46, 0)))
        if bad:
            top.add(gdstk.rectangle((5, 0), (5.3, 0.3), layer=68, datatype=20))
            top.add(gdstk.rectangle((5.35, 0), (5.65, 0.3), layer=68, datatype=20))
        return _write(tmp_path / f"fix_{int(bad)}.gds", top)
    return make


@pytest.fixture
def inv_gds(tmp_path):
    return _write(tmp_path / "inv.gds", _cells()[INV])


@pytest.fixture
def inv_netlist(tmp_path):
    """The library netlist of the inverter. swapped=True exchanges output and ground."""
    def make(swapped=False):
        text = (HD / "spice/sky130_fd_sc_hd.spice").read_text()
        body = re.search(rf"^\.subckt {INV} .*?^\.ends.*?$", text, re.M | re.S).group(0)
        if swapped:
            head, rest = body.split("\n", 1)
            rest = re.sub(r"\b(VGND|Y)\b", lambda m: "Y" if m[1] == "VGND" else "VGND", rest)
            body = head + "\n" + rest
        path = tmp_path / f"inv_{int(swapped)}.spice"
        path.write_text(body + "\n")
        return path
    return make
