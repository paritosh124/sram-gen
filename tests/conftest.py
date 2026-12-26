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


# One deliberate error per rule group of the DRC deck, all near x = 5 um.
DRC_ERRORS = {
    "spacing": [((5, 0), (5.3, 0.3), 68), ((5.35, 0), (5.65, 0.3), 68)],
    "poly width": [((5, 0), (5.1, 1), 66)],
    "off grid": [((5.002, 0), (5.502, 0.5), 68)],
}


@pytest.fixture
def drc_gds(tmp_path):
    """Tap cell abutted to an inverter, plus the shapes of one entry of DRC_ERRORS."""
    def make(error=None):
        cells = _cells()
        top = gdstk.Cell("fixture")
        top.add(gdstk.Reference(cells[TAP], (0, 0)), gdstk.Reference(cells[INV], (0.46, 0)))
        for low, high, layer in DRC_ERRORS.get(error, []):
            top.add(gdstk.rectangle(low, high, layer=layer, datatype=20))
        return _write(tmp_path / "fixture.gds", top)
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


@pytest.fixture
def parent_gds(tmp_path):
    """A cell that only contains the inverter, with the inverter's pins brought to its own level."""
    inv = _cells()[INV]
    top = gdstk.Cell("parent")
    pin_shapes = [p.copy() for p in inv.polygons if p.datatype == 16]
    top.add(gdstk.Reference(inv, (0, 0)), *pin_shapes, *(label.copy() for label in inv.labels if label.text != INV))
    return _write(tmp_path / "parent.gds", top)


@pytest.fixture
def parent_netlist(tmp_path, inv_netlist):
    """Schematic of `parent`. resized=True makes the NMOS of the inverter wider than drawn."""
    def make(resized=False):
        text = inv_netlist().read_text()
        ports = re.search(rf"^\.subckt {INV} (.*)$", text, re.M | re.I).group(1)
        if resized:
            text, count = re.subn(r"(nfet_01v8\b.*?\bw=)[\d.]+", r"\g<1>900000", text, flags=re.I)
            assert count == 1
        path = tmp_path / f"parent_{int(resized)}.spice"
        path.write_text(f"{text}.subckt parent {ports}\nx0 {ports} {INV}\n.ends\n")
        return path
    return make
