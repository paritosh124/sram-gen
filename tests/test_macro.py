"""The complete memory, small: 16 rows for the checks that depend on every net, 64 rows for the size of the design."""
from pathlib import Path

import gdstk
import pytest

from sramgen.bitcell import load_bitcell
from sramgen.circuits.macro import macro_circuit
from sramgen.flop import load_flop
from sramgen.macro import build_macro
from sramgen.tech import load_tech
from sramgen.verify import metal_nets, run_antenna, run_drc, run_lvs, run_magic_drc

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
FLOP = load_flop(Path("tech/sky130_flop.yaml"))
REPLICA_CELLS = 4


def build(folder, rows, cols=8):
    made = build_macro(CELL, TECH, FLOP, rows, cols, REPLICA_CELLS, folder, folder / "macro.gds")
    macro_circuit(CELL, TECH, FLOP, rows, cols, REPLICA_CELLS, folder).write_spice(folder / "macro.spice")
    return folder / "macro.gds", folder / "macro.spice", made


@pytest.mark.parametrize("deck", ["pdk", "shuttle"])
@pytest.mark.parametrize("rows", [16, 64])
def test_macro_is_drc_clean(rows, deck, tmp_path):
    gds, _, made = build(tmp_path, rows)
    violations = run_drc(gds, made.name, TECH, tmp_path, *([TECH.shuttle_deck] if deck == "shuttle" else [])).violations
    ours = [v for v in violations if not CELL.allows(v)]
    print(deck, len(violations), len(ours), sorted({v.rule for v in ours}), [(v.rule, v.bbox, v.cell) for v in ours[:8]])
    assert not ours


def test_magic_finds_nothing_beyond_the_foundry_arrays(tmp_path):
    """Magic does not accept the foundry's cells. What it reports inside the two arrays, or 50 nm around them, is left
    out. In the foundry's corner cell the core marker ends 0.13 um before the local interconnect does. Magic takes that
    last strip for a wire of its own that is too narrow, and draws the error 40 nm across the edge of the cell."""
    gds, _, made = build(tmp_path, 16)
    x, y = next(ref for ref in next(c for c in gdstk.read_gds(gds).cells if c.name == made.name).references
                if ref.cell.name.startswith("replica_")).origin
    arrays = [gdstk.read_gds(tmp_path / f"{name}.gds") for name in ("array", "replica_array")]
    boxes = [next(c for c in lib.cells if c.name.startswith("array_")).bounding_box() for lib in arrays]
    boxes = [boxes[0], tuple((px + x, py + y) for px, py in boxes[1])]
    found = run_magic_drc(gds, made.name, TECH, tmp_path / "magic").violations
    ours = [v for v in found if not any(low[0] - 0.05 <= v.bbox[0] and v.bbox[2] <= high[0] + 0.05
                                        and low[1] - 0.05 <= v.bbox[1] and v.bbox[3] <= high[1] + 0.05 for low, high in boxes)]
    print("magic", len(found), len(ours), sorted({v.rule for v in ours}), [(v.rule, v.bbox) for v in ours[:12]])
    assert not ours


@pytest.mark.parametrize("rows", [16, 64])
def test_macro_matches_schematic(rows, tmp_path):
    gds, spice, made = build(tmp_path, rows)
    result = run_lvs(gds, made.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-6000:])
    assert result.match


@pytest.mark.parametrize("rows", [16, 64])
def test_no_wire_collects_too_much_charge_for_its_gates(rows, tmp_path):
    gds, _, made = build(tmp_path, rows)
    assert run_antenna(gds, made.name, TECH, tmp_path / "antenna") == []


def test_two_swapped_address_bits_fail_lvs(tmp_path):
    gds, spice, made = build(tmp_path, 16)
    text = spice.read_text()
    head, tail = text.rsplit("\nxflops ", 1)
    (tmp_path / "swapped.spice").write_text(
        f"{head}\nxflops {tail.replace(' held_a2 ', ' X ').replace(' held_a3 ', ' held_a2 ').replace(' X ', ' held_a3 ')}")
    assert not run_lvs(gds, made.name, tmp_path / "swapped.spice", TECH, tmp_path / "lvs").match


def test_every_supply_is_one_piece_of_metal(tmp_path):
    gds, _, made = build(tmp_path, 16)
    nets = metal_nets(gds, made.name, TECH)
    assert sorted(net.names for net in nets if net.taps) == [("gnd",), ("vdd",)]
    assert {net.names for net in nets if net.names} == {(name,) for name in made.pins}  # and every pin a net of its own


@pytest.mark.parametrize("rows,cols,what", [(8, 8, "at least 16 rows, got 8"), (128, 8, "at most 64 rows and 128 columns"),
                                            (16, 256, "at most 64 rows and 128 columns")])
def test_a_size_that_is_not_supported_is_named(rows, cols, what, tmp_path):
    with pytest.raises(ValueError, match=what):
        build(tmp_path, rows, cols)
