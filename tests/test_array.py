from collections import Counter
from dataclasses import replace
from pathlib import Path

import gdstk
import pytest

from sramgen.array import build_array
from sramgen.bitcell import Cell, load_bitcell
from sramgen.circuits.array import array_circuit
from sramgen import characterize_array
from sramgen.characterize_array import bitline_load, march, operate, port_load
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs
from limits import LOADS

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))


def build(cell, tmp_path, rows=2, cols=2):
    gds = tmp_path / "array.gds"
    layout = build_array(cell, rows, cols, gds)
    spice = tmp_path / "array.spice"
    array_circuit(cell, rows, cols).write_spice(spice)
    return gds, spice, layout


SIZES = pytest.mark.parametrize("rows,cols", [(2, 2), (2, 4), (4, 6)])


@pytest.mark.parametrize("deck", [None, TECH.shuttle_deck], ids=["pdk", "shuttle"])
@SIZES
def test_array_is_drc_clean(rows, cols, deck, tmp_path):
    gds, _, layout = build(CELL, tmp_path, rows, cols)
    violations = run_drc(gds, layout.name, TECH, tmp_path, deck).violations
    print(Counter(v.rule for v in violations), violations[:5])
    assert not [v for v in violations if not (deck and CELL.allows(v))]
    # The exceptions must all still be needed in the shuttle deck.
    assert {v.rule for v in violations} == (CELL.drc_exceptions.keys() if deck else set())


def test_exception_does_not_cover_a_generated_contact(tmp_path):
    """A contact without any metal over it, beside the array, breaks the same rule as the foundry cells."""
    gds, _, layout = build(CELL, tmp_path)
    lib = gdstk.read_gds(gds)
    top = next(cell for cell in lib.cells if cell.name == layout.name)
    top.add(gdstk.rectangle((-5, -5), (-4.83, -4.83), layer=67, datatype=44))
    lib.write_gds(gds)
    found = run_drc(gds, layout.name, TECH, tmp_path, TECH.shuttle_deck).violations
    refused = [v for v in found if not CELL.allows(v)]
    print(refused)
    assert any(v.rule in CELL.drc_exceptions and v.bbox[0] < -4 for v in refused)


@SIZES
def test_array_matches_schematic(rows, cols, tmp_path):
    gds, spice, layout = build(CELL, tmp_path, rows, cols)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path)
    print(result.log.read_text()[-6000:])
    assert result.match


def test_array_with_a_turned_column_fails_lvs(tmp_path):
    """Even columns turned like odd ones: their bitlines no longer reach the end cells."""
    even, odd = (list(CELL.columns.sizes).index(name) for name in ("even", "odd"))
    tiles = {row: list(line) for row, line in CELL.tiles.items()}
    for row in ("lower", "upper"):
        tiles[row][even] = tiles[row][odd]
    gds, spice, layout = build(replace(CELL, tiles=tiles), tmp_path)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path).match


def test_array_with_open_rows_fails_lvs(tmp_path):
    """Rows too far apart to touch: supply and bitlines are open although the labels agree."""
    rows = replace(CELL.rows, sizes={**CELL.rows.sizes, "lower": 2.2})
    gds, spice, layout = build(replace(CELL, rows=rows), tmp_path)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path).match


# The edge cells only fit on an even number of rows and columns.
@pytest.mark.parametrize("rows,cols", [(0, 2), (2, -2), (1.5, 2), (3, 2), (2, 3), (True, 2)])
def test_bad_size(rows, cols, tmp_path):
    with pytest.raises(ValueError, match="rows|cols"):
        build_array(CELL, rows, cols, tmp_path / "a.gds")
    with pytest.raises(ValueError, match="rows|cols"):
        array_circuit(CELL, rows, cols)


POINTS = [("tt", 27, 1.8), ("ss", 100, 1.62), ("ss", -40, 1.62), ("fs", 100, 1.62), ("fs", -40, 1.62),
          ("ff", 100, 1.98), ("sf", 100, 1.98)]


@pytest.mark.parametrize("corner,temp,vdd", POINTS)
def test_extracted_array_keeps_and_changes_data(corner, temp, vdd, tmp_path):
    gds, _, layout = build(CELL, tmp_path)
    for what, expected, read, weakest in march(CELL, TECH, gds, layout.name, [[0, 1], [1, 0]], tmp_path, corner, temp, vdd):
        print(f"extracted array {corner} {temp}C {vdd}V {what}: {read}, weakest {1000 * weakest:.0f} mV")
        assert read == expected, what
        assert weakest > 0.25  # the slowest cell alone needs 0.3 ns for 0.1 V, and this is measured after 1 ns


def test_each_bit_of_the_array_is_its_own(tmp_path):
    gds, _, layout = build(CELL, tmp_path, 4, 4)
    bits = [[0, 0, 1, 1], [0, 1, 0, 1], [1, 0, 0, 0], [1, 1, 0, 1]]
    for what, expected, read, _ in march(CELL, TECH, gds, layout.name, bits, tmp_path, *TECH.nominal):
        assert read == expected, what


def test_the_assumed_bitline_load_covers_64_rows(tmp_path):
    """The load per cell is the slope between two array heights, so the end cells do not count."""
    load = {}
    for rows in (2, 6):
        (tmp_path / str(rows)).mkdir()
        gds, _, layout = build(CELL, tmp_path / str(rows), rows, 2)
        load[rows] = bitline_load(TECH, gds, layout.name, tmp_path / str(rows), *TECH.nominal)
    column = 64 * (load[6] - load[2]) / 4
    print(f"extracted bitline load tt 27C 1.8V: {column * 1e15:.1f} fF for 64 cells")
    assert 0.3 * CELL.bitline_load_ff < column * 1e15 < 0.9 * CELL.bitline_load_ff  # the rest is for column circuits


def test_the_assumed_wordline_load_covers_128_columns(tmp_path):
    vdd = TECH.nominal[2]
    gds, _, layout = build(CELL, tmp_path, 2, 128)
    levels = {f"{side}_{col}": vdd for side in ("bl", "br") for col in range(128)} | {"wl_1": 0}
    load = port_load(TECH, gds, layout.name, "wl_0", levels, tmp_path / "sim", *TECH.nominal) * 1e15
    print(f"extracted wordline load tt 27C 1.8V: {load:.0f} fF for 128 cells")
    assert 0.6 * LOADS["wl"] < load < LOADS["wl"]


def test_wrong_row_order_is_visible(tmp_path):
    """LVS cannot see a renumbering made on both sides, so pin down where each pin is."""
    _, spice, layout = build(CELL, tmp_path, 4, 6)
    x = [layout.pins[f"bl_{col}"][1] for col in range(6)]
    y = [layout.pins[f"wl_{row}"][2] for row in range(4)]
    assert x == sorted(x) and y == sorted(y)
    calls = [line for line in spice.read_text().split(".subckt array_4x6")[1].splitlines() if line.startswith("x")]
    kinds = Counter(line.split()[-1].rsplit("__sram_sp_", 1)[1] for line in calls)
    assert kinds == {"cell_opt1": 12, "cell_opt1a": 12, "colend": 6, "colenda": 6}


def test_every_net_has_a_pin_shape_under_its_label(tmp_path):
    gds, _, layout = build(CELL, tmp_path, 2, 2)
    assert layout.pins.keys() == {"vdd", "gnd", "vpb", "vnb", "bl_0", "bl_1", "br_0", "br_1", "wl_0", "wl_1"}
    top = next(cell for cell in gdstk.read_gds(gds).cells if cell.name == layout.name)
    for name, (layer, x, y) in layout.pins.items():
        pin = tuple(CELL.pin_layers[layer])
        assert any(p.contain((x, y)) for p in top.polygons if (p.layer, p.datatype) == pin), name


def test_boundary_includes_the_edge_cells(tmp_path):
    _, _, layout = build(CELL, tmp_path, 4, 6)
    width = 6 * 1.2 + (2 + 3 + 2) * 1.3  # bits, then two edges, three substrate straps, two well straps
    assert layout.boundary == pytest.approx((0, 0, width, 4 * 1.58 + 2 * 2.055))


def other_cell(tmp_path):
    """A bitcell with other port names and no well ports. It always pulls its second bitline low."""
    spice = tmp_path / "other.spice"
    spice.write_text(".subckt other D DN SEL VP VG\nr0 DN VG 1k\nr1 D VP 1meg\nr2 SEL VG 1meg\n.ends\n")
    other = Cell("other", ["D", "DN", "SEL", "VP", "VG"], tmp_path / "other.gds", spice)
    return replace(CELL, ports=other.ports, cells={"other": other}, bit_cells=["other"], column_ends=[], lvs_corrections={},
                   roles={"D": "bitline", "DN": "bitline_bar", "SEL": "wordline", "VP": "power", "VG": "ground"})


def test_ports_are_named_by_role(tmp_path):
    cell = other_cell(tmp_path)
    work = tmp_path / "out.spice"
    array_circuit(cell, 2, 2).write_spice(work)
    assert "bl_1 br_1 wl_0 vdd gnd other" in work.read_text()


def test_array_without_well_ports_can_be_simulated(tmp_path, monkeypatch):
    netlist = tmp_path / "array.spice"
    circuit = array_circuit(other_cell(tmp_path), 2, 2)
    circuit.write_spice(netlist)
    monkeypatch.setattr(characterize_array, "extract", lambda *args, **kwargs: netlist)
    splits = operate(other_cell(tmp_path), TECH, None, circuit.name, 2, 2, [("read", 0)], tmp_path, *TECH.nominal)
    assert min(splits[0]) > 1


@pytest.mark.parametrize("change,message", [
    ({"pin_layers": {}}, "pin_layers"),
    ({"cells": {**CELL.cells, "opt1": replace(CELL.cells["opt1"], name="nosuch")}}, "nosuch"),
])
def test_layout_data_that_does_not_fit_is_named(change, message, tmp_path):
    with pytest.raises(ValueError, match=message):
        build_array(replace(CELL, **change), 2, 2, tmp_path / "a.gds")
