"""LVS joins every ground through the substrate, so it cannot see a ground wire that is open. Metal alone has to do it."""
from pathlib import Path

import gdstk
import pytest

from sramgen.array import bitline_positions, wordline_positions
from sramgen.assemble import assemble
from sramgen.bitcell import load_bitcell
from sramgen.column import build_columns
from sramgen.flop import build_flops, load_flop
from sramgen.logic import build_logic
from sramgen.row import build_rows
from sramgen.tech import load_tech
from sramgen.verify import ToolError, metal_nets
from test_logic import BLOCKS

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
FLOP = load_flop(Path("tech/sky130_flop.yaml"))


def build(name, gds):
    if name == "columns":
        return build_columns(TECH, *bitline_positions(CELL, 4), 3, gds).name
    if name == "rows":
        return build_rows(TECH, wordline_positions(CELL, 64), gds).name
    if name == "flops":
        return build_flops(FLOP, TECH, 3, 10, gds).name
    build_logic(BLOCKS[name], TECH, gds)
    return name


def tapped(gds, top) -> list:
    """Names of every metal net that has a well or substrate tap, sorted; an empty tuple for one without a name."""
    return sorted(net.names for net in metal_nets(gds, top, TECH) if net.taps)


@pytest.mark.parametrize("name", ["columns", "rows", "flops", *BLOCKS])
def test_each_supply_is_one_piece_of_metal(name, tmp_path):
    assert tapped(tmp_path / "x.gds", build(name, tmp_path / "x.gds")) == [("gnd",), ("vdd",)]


@pytest.mark.parametrize("name", ["columns", "rows"])
def test_an_open_ground_wire_is_noticed(name, tmp_path):
    top = build(name, tmp_path / "x.gds")
    library = gdstk.read_gds(tmp_path / "x.gds")
    for cell in library.cells:
        cell.remove(*(p for p in cell.polygons if (p.layer, p.datatype) == TECH.layers["via1"]))
    library.write_gds(tmp_path / "open.gds")
    assert () in tapped(tmp_path / "open.gds", top)


def test_a_name_beside_the_metal_is_an_error(tmp_path):
    """The pin shape under it must not count as metal: it would hide a gap."""
    cell = gdstk.Cell("x")
    cell.add(gdstk.rectangle((0, 0), (1, 1), *TECH.layers["wire1"]), gdstk.rectangle((2, 0), (3, 1), *TECH.layers["wire1_pin"]))
    layer, texttype = TECH.layers["wire1_label"]
    cell.add(gdstk.Label("a", (2.5, 0.5), layer=layer, texttype=texttype))
    library = gdstk.Library()
    library.add(cell)
    library.write_gds(tmp_path / "x.gds")
    with pytest.raises(ToolError, match="the name a is not on metal"):
        metal_nets(tmp_path / "x.gds", "x", TECH)


def test_the_parts_of_the_core_still_lack_a_power_grid(tmp_path):
    """The only net without a name is the ground of the rows. The grid that joins it to the columns comes with the macro."""
    made = assemble(CELL, TECH, 8, 8, tmp_path, tmp_path / "core.gds")
    names = tapped(tmp_path / "core.gds", made.name)
    print(names)
    assert [n for n in names if n not in (("gnd_well",), ("vdd_well",))] == [(), ("gnd",), ("vdd_columns",), ("vdd_rows",)]
