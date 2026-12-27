"""The complete memory: small, with the full number of rows, with more columns, and at full size."""
import re
from collections import Counter, defaultdict
from math import floor
from pathlib import Path

import gdstk
import pytest

from sramgen.bitcell import load_bitcell
from sramgen.circuits.macro import macro_circuit
from sramgen.flop import load_flop
from sramgen.macro import build_macro
from sramgen.replica import REPLICA_CELLS
from sramgen.tech import load_tech
from sramgen.verify import metal_nets, run_antenna, run_drc, run_lvs, run_magic_drc

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
FLOP = load_flop(Path("tech/sky130_flop.yaml"))
SIZES = [(16, 8), (64, 8), (16, 32), (64, 128)]  # the last one is the memory of the design
sizes = pytest.mark.parametrize("rows,cols", SIZES, ids=[f"{rows}x{cols}" for rows, cols in SIZES])


def build(folder, rows, cols=8):
    made = build_macro(CELL, TECH, FLOP, rows, cols, REPLICA_CELLS, folder, folder / "macro.gds")
    macro_circuit(CELL, TECH, FLOP, rows, cols, REPLICA_CELLS, folder).write_spice(folder / "macro.spice")
    return folder / "macro.gds", folder / "macro.spice", made


@pytest.mark.parametrize("deck", ["pdk", "shuttle"])
@sizes
def test_macro_is_drc_clean(rows, cols, deck, tmp_path):
    gds, _, made = build(tmp_path, rows, cols)
    violations = run_drc(gds, made.name, TECH, tmp_path, *([TECH.shuttle_deck] if deck == "shuttle" else [])).violations
    ours = [v for v in violations if not CELL.allows(v)]
    print(deck, len(violations), len(ours), sorted({v.rule for v in ours}), [(v.rule, v.bbox, v.cell) for v in ours[:8]])
    assert not ours


@pytest.mark.parametrize("rows,cols", [(16, 8), (64, 128)], ids=["16x8", "64x128"])
def test_magic_finds_nothing_beyond_the_foundry_arrays(rows, cols, tmp_path):
    """Magic does not accept the foundry's cells. Inside the two arrays the macro draws only vias and wires from the second
    via up, so there an error on a lower layer is the foundry's. So is one on an upper layer that the array has alone too.

    The arrays end 50 nm late here: in the foundry's corner cell the core marker ends 0.13 um before the local interconnect
    does. Magic takes that last strip for a wire of its own that is too narrow, and draws the error 40 nm outside the cell."""
    gds, _, made = build(tmp_path, rows, cols)
    top = next(c for c in gdstk.read_gds(gds).cells if c.name == made.name)
    x, y = next(ref for ref in top.references if ref.cell.name.startswith("replica_")).origin
    boxes, known = [], defaultdict(list)  # known: rule and square micrometre -> boxes, as Magic cuts them up differently
    for name, dx, dy in (("array", 0, 0), ("replica_array", x, y)):
        cell = next(c for c in gdstk.read_gds(tmp_path / f"{name}.gds").cells if c.name.startswith("array_"))
        (x0, y0), (x1, y1) = cell.bounding_box()
        boxes.append((x0 + dx, y0 + dy, x1 + dx, y1 + dy))
        for v in run_magic_drc(tmp_path / f"{name}.gds", cell.name, TECH, tmp_path / name).violations:
            x0, y0, x1, y1 = box = tuple(p + (dx, dy)[i % 2] for i, p in enumerate(v.bbox))
            for i in range(floor(x0), floor(x1) + 1):
                for j in range(floor(y0), floor(y1) + 1):
                    known[v.rule, i, j].append(box)

    drawn = set()
    for polygon in top.polygons:
        low, high = polygon.bounding_box()
        if any(low[0] < x1 and high[0] > x0 and low[1] < y1 and high[1] > y0 for x0, y0, x1, y1 in boxes):
            drawn.add((polygon.layer, polygon.datatype))
    names = {tuple(number): name for name, number in TECH.layers.items()}
    assert {names[layer] for layer in drawn} <= {"via2", "wire3", "via3", "wire4", "wire4_pin", "deep_well"}

    def foundry(v):
        inside = any(x0 - 0.05 <= v.bbox[0] and v.bbox[2] <= x1 + 0.05 and y0 - 0.05 <= v.bbox[1] and v.bbox[3] <= y1 + 0.05
                     for x0, y0, x1, y1 in boxes)
        x, y = (v.bbox[0] + v.bbox[2]) / 2, (v.bbox[1] + v.bbox[3]) / 2
        alone = any(x0 - 0.001 < x < x1 + 0.001 and y0 - 0.001 < y < y1 + 0.001 for x0, y0, x1, y1 in known[v.rule, floor(x), floor(y)])
        return inside and (alone or not re.search(r"(metal|met|via)[2-5]|dnwell|deep", v.rule, re.I))

    found = run_magic_drc(gds, made.name, TECH, tmp_path / "magic").violations
    ours = [v for v in found if not foundry(v)]
    print("magic", len(found), len(ours), Counter(v.rule for v in ours), [(v.rule, v.bbox) for v in ours[:12]])
    print("magic rules in the arrays", Counter(v.rule for v in found if foundry(v)).most_common(60))
    assert not ours


@sizes
def test_macro_matches_schematic(rows, cols, tmp_path):
    gds, spice, made = build(tmp_path, rows, cols)
    result = run_lvs(gds, made.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-6000:])
    assert result.match


@sizes
def test_no_wire_collects_too_much_charge_for_its_gates(rows, cols, tmp_path):
    gds, _, made = build(tmp_path, rows, cols)
    assert run_antenna(gds, made.name, TECH, tmp_path / "antenna") == []


def test_two_swapped_address_bits_fail_lvs(tmp_path):
    gds, spice, made = build(tmp_path, 16)
    text = spice.read_text()
    head, tail = text.rsplit("\nxflops ", 1)
    (tmp_path / "swapped.spice").write_text(
        f"{head}\nxflops {tail.replace(' held_a2 ', ' X ').replace(' held_a3 ', ' held_a2 ').replace(' X ', ' held_a3 ')}")
    assert not run_lvs(gds, made.name, tmp_path / "swapped.spice", TECH, tmp_path / "lvs").match


def test_every_supply_strap_takes_a_via_to_the_chip(tmp_path):
    gds, _, made = build(tmp_path, 16)
    pins = [p.bounding_box() for c in gdstk.read_gds(gds).cells if c.name == made.name for p in c.polygons
            if (p.layer, p.datatype) == tuple(TECH.layers["wire4_pin"])]
    needed = TECH.rules["via4_size"] + 2 * TECH.rules["wire4_via4"] - 1e-6
    for x in made.supplies["vdd"] + made.supplies["gnd"]:
        assert any(low[0] <= x - needed / 2 and x + needed / 2 <= high[0] and high[1] - low[1] > 10 for low, high in pins), x


@sizes
def test_every_supply_is_one_piece_of_metal(rows, cols, tmp_path):
    gds, _, made = build(tmp_path, rows, cols)
    nets = metal_nets(gds, made.name, TECH)
    assert sorted(net.names for net in nets if net.taps) == [("gnd",), ("vdd",)]
    assert {net.names for net in nets if net.names} == {(name,) for name in (*made.pins, *made.supplies)}  # and every pin a net of its own


@pytest.mark.parametrize("rows,cols,what", [(8, 8, "at least 16 rows, got 8"), (128, 8, "at most 64 rows and 128 columns"),
                                            (16, 256, "at most 64 rows and 128 columns")])
def test_a_size_that_is_not_supported_is_named(rows, cols, what, tmp_path):
    with pytest.raises(ValueError, match=what):
        build(tmp_path, rows, cols)
