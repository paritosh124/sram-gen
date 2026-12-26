from dataclasses import replace
from itertools import product
from pathlib import Path

import gdstk
import pytest

from sramgen.array import wordline_positions
from sramgen.assemble import assemble
from sramgen.bitcell import load_bitcell
from sramgen.characterize_array import port_load
from sramgen.characterize_core import operate_core, wordline_timing
from sramgen.circuits.core import core_circuit
from sramgen.circuits.row import row_circuit
from sramgen.row import build_rows, predecode_lines
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc
from limits import LOADS

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
SENSE_NS = 1.2  # from the select line to the sense amplifier


def rows_only(tmp_path, rows, tech=TECH):
    layout = build_rows(tech, wordline_positions(CELL, rows), tmp_path / "rows.gds")
    row_circuit(TECH, rows, tmp_path).write_spice(tmp_path / "rows.spice")
    return tmp_path / "rows.gds", tmp_path / "rows.spice", layout


def core(tmp_path, rows, cols):
    made = assemble(CELL, TECH, rows, cols, tmp_path, tmp_path / "core.gds")
    core_circuit(CELL, TECH, rows, cols, tmp_path).write_spice(tmp_path / "core.spice")
    return tmp_path / "core.gds", tmp_path / "core.spice", made


def test_predecode_lines():
    assert predecode_lines(64) == (8, 8)
    assert predecode_lines(4) == (4, 1)


@pytest.mark.parametrize("rows", [0, 2, 12, 64.0])
def test_a_number_of_rows_that_cannot_be_decoded_is_named(rows):
    with pytest.raises(ValueError, match="power of two"):
        predecode_lines(rows)


def test_wordlines_leave_the_array_in_mirrored_pairs():
    assert wordline_positions(CELL, 4) == pytest.approx([2.435, 4.835, 5.595, 7.995])


@pytest.mark.parametrize("deck", ["pdk", "shuttle", "magic"])
@pytest.mark.parametrize("rows", [4, 64])
def test_rows_are_drc_clean(rows, deck, tmp_path):
    gds, _, layout = rows_only(tmp_path, rows)
    check = {"pdk": lambda: run_drc(gds, layout.name, TECH, tmp_path),
             "shuttle": lambda: run_drc(gds, layout.name, TECH, tmp_path, TECH.shuttle_deck),
             "magic": lambda: run_magic_drc(gds, layout.name, TECH, tmp_path)}[deck]
    violations = check().violations
    print(deck, len(violations), sorted({v.rule for v in violations}), [(v.rule, v.bbox, v.cell) for v in violations[:8]])
    assert not violations


@pytest.mark.parametrize("rows", [4, 64])
def test_rows_match_schematic(rows, tmp_path):
    gds, spice, layout = rows_only(tmp_path, rows)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


def test_a_smaller_driver_fails_lvs(tmp_path):
    small = replace(TECH, sizes={**TECH.sizes, "row_drive_n": [1.5, 3]})
    gds, spice, layout = rows_only(tmp_path, 4, small)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs").match


@pytest.mark.parametrize("line", ["low_0", "high_7"])
def test_the_assumed_predecoder_load_covers_64_rows(line, tmp_path):
    gds, _, layout = rows_only(tmp_path, 64)
    levels = {f"{side}_{i}": 0 for side in ("low", "high") for i in range(8) if f"{side}_{i}" != line}
    load = port_load(TECH, gds, layout.name, line, levels, tmp_path / "sim", *TECH.nominal) * 1e15
    print(f"extracted load of {line} tt 27C 1.8V: {load:.0f} fF for 64 rows")
    assert 0.5 * LOADS[line] < load < LOADS[line]


@pytest.mark.parametrize("deck", ["pdk", "shuttle"])
def test_core_is_drc_clean(deck, tmp_path):
    gds, _, made = core(tmp_path, 8, 8)
    result = run_drc(gds, made.name, TECH, tmp_path, *([TECH.shuttle_deck] if deck == "shuttle" else []))
    ours = [v for v in result.violations if not CELL.allows(v)]
    print(deck, len(result.violations), len(ours), sorted({v.rule for v in ours}), [(v.rule, v.bbox, v.cell) for v in ours[:8]])
    assert not ours


def test_the_well_ring_is_the_only_thing_magic_misses_around_the_core(tmp_path):
    """Magic also checks the wells around the array. The ring of n-well that they need comes with the macro."""
    gds, _, made = core(tmp_path, 8, 8)
    inside = 0.5  # um; Magic does not accept the foundry cells themselves
    boxes = gdstk.read_gds(gds)
    array = next(r for c in boxes.cells if c.name == made.name for r in c.references if r.cell.name == made.array)
    (x0, y0), (x1, y1) = array.bounding_box()
    rules = {v.rule for v in run_magic_drc(gds, made.name, TECH, tmp_path).violations
             if not (x0 + inside < v.bbox[0] and v.bbox[2] < x1 - inside and y0 + inside < v.bbox[1] and v.bbox[3] < y1 - inside)}
    print(sorted(rules))
    assert rules and all("nwell.5" in rule or "nwell.7" in rule for rule in rules)


def test_core_matches_schematic(tmp_path):
    gds, spice, made = core(tmp_path, 8, 8)
    result = run_lvs(gds, made.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


@pytest.mark.parametrize("corner,temp,vdd", [("tt", 27, 1.8), ("ss", 100, 1.62), ("fs", -40, 1.62), ("fs", 100, 1.62), ("ff", 100, 1.98)])
def test_every_word_keeps_its_own_data(corner, temp, vdd, tmp_path):
    gds, _, made = core(tmp_path, 4, 8)
    words = list(product(range(4), range(4)))
    data = {(row, c): [(row * 5 + c * 3) >> 1 & 1, (row * 3 + c) >> 1 & 1] for row, c in words}
    operations = [*(("write", *w, data[w]) for w in words), *(("read", *w, None) for w in words)]
    results = operate_core(CELL, TECH, gds, made.name, 4, 8, operations, SENSE_NS, tmp_path / "sim", corner, temp, vdd)
    reads = dict(zip(words, results[16:]))
    split = min(abs(difference) for read in reads.values() for _, difference in read)
    print(f"4x8 core extracted, {corner} {temp}C {vdd}V: weakest bitline difference {SENSE_NS} ns after the select line "
          f"{1000 * split:.0f} mV, written low level {1000 * max(results[:16]):.0f} mV")
    assert {w: [bit for bit, _ in read] for w, read in reads.items()} == data
    assert max(results[:16]) < 0.1
    assert split > 0.1


@pytest.mark.parametrize("corner,temp,vdd", [("ss", 100, 1.62), ("ss", -40, 1.62), ("sf", -40, 1.62), ("ff", -40, 1.98)])
def test_the_driver_moves_a_wordline_of_128_cells(corner, temp, vdd, tmp_path):
    gds, _, made = core(tmp_path, 4, 128)
    for row, (delay, rise, fall, other) in zip((0, 3), wordline_timing(
            TECH, gds, made.name, 4, 128, [0, 3], tmp_path / "sim", corner, temp, vdd)):
        print(f"4x128 core extracted, {corner} {temp}C {vdd}V, row {row}: delay {delay * 1e12:.0f} ps, rise "
              f"{rise * 1e12:.0f} ps, fall delay {fall * 1e12:.0f} ps, other wordlines up to {1000 * other:.0f} mV")
        assert delay < 0.6e-9 and rise < 0.6e-9 and fall < 0.6e-9
        assert other < 0.1
