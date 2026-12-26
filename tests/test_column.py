from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from sramgen.array import bitline_positions
from sramgen.bitcell import load_bitcell
from sramgen.characterize_column import operate_columns, sense_offsets
from sramgen.circuits.column import column_circuit
from sramgen.column import build_columns
from sramgen.margins import required_sigma, spread
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
POINTS = [("tt", 27, 1.8), ("ss", 100, 1.62), ("ss", -40, 1.62), ("fs", 100, 1.62), ("fs", -40, 1.62),
          ("ff", 100, 1.98), ("sf", 100, 1.98)]
SENSE_NS = 1.0  # from the wordline to the sense amplifier
AMPLIFIERS = 32


def build(tmp_path, groups, tech=TECH):
    bitlines, pitch = bitline_positions(CELL, 4)
    layout = build_columns(tech, bitlines, pitch, groups, tmp_path / "columns.gds")
    column_circuit(TECH, groups, tmp_path).write_spice(tmp_path / "columns.spice")
    return tmp_path / "columns.gds", tmp_path / "columns.spice", layout


def test_bitlines_are_where_the_array_has_them():
    bitlines, pitch = bitline_positions(CELL, 4)
    assert pitch == pytest.approx(10)
    assert sorted(bitlines, key=bitlines.get) == ["br_0", "bl_0", "bl_1", "br_1", "br_2", "bl_2", "bl_3", "br_3"]
    assert bitlines["br_0"] == pytest.approx(0.42) and bitlines["br_3"] == pytest.approx(8.28)


@pytest.mark.parametrize("deck", ["pdk", "shuttle", "magic"])
@pytest.mark.parametrize("groups", [1, 3])
def test_columns_are_drc_clean(groups, deck, tmp_path):
    gds, _, layout = build(tmp_path, groups)
    check = {"pdk": lambda: run_drc(gds, layout.name, TECH, tmp_path),
             "shuttle": lambda: run_drc(gds, layout.name, TECH, tmp_path, TECH.shuttle_deck),
             "magic": lambda: run_magic_drc(gds, layout.name, TECH, tmp_path)}[deck]
    violations = check().violations
    print(deck, len(violations), sorted({v.rule for v in violations}), [(v.rule, v.bbox, v.cell) for v in violations[:8]])
    assert not violations


@pytest.mark.parametrize("groups", [1, 3])
def test_columns_match_schematic(groups, tmp_path):
    gds, spice, layout = build(tmp_path, groups)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


def test_a_smaller_transistor_fails_lvs(tmp_path):
    small = replace(TECH, sizes={**TECH.sizes, "sense_p": [0.8, 1], "sense_pass": [0.8, 1]})
    gds, spice, layout = build(tmp_path, 1, small)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs").match


@pytest.mark.parametrize("corner,temp,vdd", POINTS)
def test_data_goes_in_and_out(corner, temp, vdd, tmp_path):
    gds, _, layout = build(tmp_path, 1)
    first, second = [0, 1, 1, 0], [1, 0, 1, 0]
    write = lambda bits: [("write", c, [bit]) for c, bit in enumerate(bits)]
    read = [("read", c, None) for c in range(4)]
    # `second` changes only two of the bits, so the write of an equal value and the untouched columns are covered too
    results = operate_columns(CELL, TECH, gds, layout.name, [*write(first), *read, *write(second), *read],
                              [1 - bit for bit in first], SENSE_NS, tmp_path / "sim", corner, temp, vdd)
    low = max(results[:4] + results[8:12])
    reads = [groups[0] for groups in results[4:8] + results[12:]]
    split = min(abs(difference) for _, difference in reads)
    print(f"columns extracted, cells schematic, {corner} {temp}C {vdd}V: read {[bit for bit, _ in reads]}, weakest "
          f"bitline difference after {SENSE_NS} ns {1000 * split:.0f} mV, written low level {1000 * low:.0f} mV")
    assert [bit for bit, _ in reads] == first + second
    assert low < 0.1  # the weakest of 8,192 cells still writes at 0.2 V, see test_margins
    assert split > 0.1


@pytest.mark.parametrize("corner,temp,vdd", [("tt", 27, 1.8), ("ss", -40, 1.62), ("fs", 100, 1.62)])
def test_the_sense_amplifier_sees_the_smallest_difference(corner, temp, vdd, tmp_path):
    column_circuit(TECH, 1, tmp_path)
    offsets = sense_offsets(TECH, tmp_path / "sense.spice", corner, temp, vdd, 200, tmp_path / "sim")
    mean, sigma = spread(offsets)
    needed = abs(mean) + required_sigma(AMPLIFIERS, 2, 0.99) * sigma
    print(f"sense amplifier schematic, 200 samples, {corner} {temp}C {vdd}V: mean {1000 * mean:.1f} mV, sigma "
          f"{1000 * sigma:.1f} mV, needs {1000 * needed:.0f} mV")
    assert np.abs(offsets).max() < 0.06, "the sweep is too narrow"
    assert needed < 0.1  # the least that test_data_goes_in_and_out accepts
