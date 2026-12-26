from dataclasses import replace
from pathlib import Path

import gdstk
import pytest

from sramgen.cell import Device, Port, add_pins, draw, fingers
from sramgen.netlist import write_transistors
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc

TECH = load_tech(Path("tech/sky130.yaml"))

# name -> (PFETs, NFETs, ports of the layout, order of the ports, transistors of the schematic)
CELLS = {
    "inverter": ([Device("a", "vdd", "y", 1.0)], [Device("a", "gnd", "y", 0.65)], {"a": None, "y": None},
                 [("p", "a", "y", "vdd", "vdd", 1.0, 1, None), ("n", "a", "y", "gnd", "gnd", 0.65, 1, None)]),
    "big_inverter": (fingers("a", "vdd", "y", 1.26, 4), fingers("a", "gnd", "y", 0.65, 4),
                     {"a": Port(-0.2, up=True), "y": Port(1.7, down=True)},
                     [("p", "a", "y", "vdd", "vdd", 1.26, 4, None), ("n", "a", "y", "gnd", "gnd", 0.65, 4, None)]),
    "nand": ([Device("a", "vdd", "y", 1.0), Device("b", "y", "vdd", 1.0)],
             [Device("a", "gnd", "x", 0.65), Device("b", "x", "y", 0.65)], {"a": None, "b": None, "y": None},
             [("p", "a", "y", "vdd", "vdd", 1.0, 1, None), ("p", "b", "y", "vdd", "vdd", 1.0, 1, None),
              ("n", "a", "x", "gnd", "gnd", 0.65, 1, None), ("n", "b", "y", "x", "gnd", 0.65, 1, None)]),
    "gates_of_two_sizes": ([Device("s", "a", "y", 1.0), Device("r", "b", "y", 0.42, 0.25)],
                           [Device("r", "a", "y", 0.42), None, Device("r", "b", "y", 0.8)],
                           {"a": None, "b": None, "y": Port(1.0, True, True), "s": None, "r": None},
                           [("p", "s", "y", "a", "vdd", 1.0, 1, None), ("p", "r", "y", "b", "vdd", 0.42, 1, 0.25),
                            ("n", "r", "y", "a", "gnd", 0.42, 1, None), ("n", "r", "y", "b", "gnd", 0.8, 1, None)]),
    "only_pfets": ([Device("en", "a", "vdd", 0.6), Device("en", "vdd", "b", 0.6), Device("en", "b", "a", 0.6)], [],
                   {"en": None, "a": Port(0.0, True), "b": Port(1.36, True)},
                   [("p", "en", "a", "vdd", "vdd", 0.6, 1, None), ("p", "en", "b", "vdd", "vdd", 0.6, 1, None),
                    ("p", "en", "a", "b", "vdd", 0.6, 1, None)]),
}


def build(name, tmp_path, cell=None):
    top, bottom, ports, transistors = cell or CELLS[name]
    layout = draw(name, top, bottom, TECH, ports=ports)
    add_pins(layout.cell, layout.pins, TECH)
    lib = gdstk.Library()
    lib.add(layout.cell)
    lib.write_gds(tmp_path / "cell.gds")
    nets = [*ports, "vdd", *(["gnd"] if bottom else [])]
    write_transistors(tmp_path / "cell.spice", name, nets, transistors, TECH)
    return tmp_path / "cell.gds", tmp_path / "cell.spice"


@pytest.mark.parametrize("name", CELLS)
def test_cell_is_drc_clean(name, tmp_path):
    gds, _ = build(name, tmp_path)
    found = {"pdk": run_drc(gds, name, TECH, tmp_path / "pdk"),
             "shuttle": run_drc(gds, name, TECH, tmp_path / "shuttle", TECH.shuttle_deck),
             "magic": run_magic_drc(gds, name, TECH, tmp_path / "magic")}
    for deck, report in found.items():
        print(name, deck, [(v.rule, v.bbox) for v in report.violations][:12])
    assert not any(report.violations for report in found.values())


@pytest.mark.parametrize("name", CELLS)
def test_cell_matches_schematic(name, tmp_path):
    gds, spice = build(name, tmp_path)
    result = run_lvs(gds, name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-2500:])
    assert result.match


def test_a_cell_too_wide_for_its_place_is_named():
    with pytest.raises(ValueError, match="big needs 3.49"):
        draw("big", [], fingers("a", "gnd", "y", 1, 4), TECH, span=(-0.5, 2.5))


def test_a_wire_into_the_next_cell_is_named():
    with pytest.raises(ValueError, match="wire of y"):
        draw("wide", [], [Device("a", "gnd", "y", 1)], TECH, ports={"y": Port(2.4)}, span=(-0.5, 2.5))


def test_a_wrong_gate_fails_lvs(tmp_path):
    top, bottom, ports, transistors = CELLS["nand"]
    wrong = [bottom[0], replace(bottom[1], gate="a")]
    gds, spice = build("nand", tmp_path, (top, wrong, ports, transistors))
    assert not run_lvs(gds, "nand", spice, TECH, tmp_path / "lvs").match


@pytest.mark.parametrize("top,bottom,ports,message", [
    ([], [Device("a", "gnd", "y", 0.3)], {}, "transistor a is smaller"),
    ([], [Device("a", "gnd", "y", 1, 0.9)], {}, "gate longer than"),
    ([Device("a", "gnd", "y", 1)], [], {}, "gnd is used in the top row"),
    ([], [Device("a", "gnd", "y", 1)], {"z": None}, "port z"),
    # a has to be below b in the first column and above it in the last
    ([Device("s", "b", "a", 1)], [Device("s", "a", "b", 1)], {"a": None, "b": None}, "cannot wire a, b"),
])
def test_impossible_cells_are_named(top, bottom, ports, message):
    with pytest.raises(ValueError, match=message):
        draw("bad", top, bottom, TECH, ports=ports)


def test_vias_too_close_together_are_named():
    """A net on a gate and on the drain beside it would need two vias in neighbouring columns."""
    with pytest.raises(ValueError, match="y needs vias in neighbouring columns"):
        draw("bad", [], [Device("y", "gnd", "y", 1)], TECH)


def test_a_cell_without_transistors_is_named():
    with pytest.raises(ValueError, match="empty: no transistors"):
        draw("empty", [], [], TECH)
