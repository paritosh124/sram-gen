from dataclasses import replace
from pathlib import Path

import pytest

from sramgen.array import build_array
from sramgen.bitcell import load_bitcell
from sramgen.circuits.array import array_circuit
from sramgen.characterize_array import write_then_read
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))


def build(cell, tmp_path, rows=2, cols=2):
    gds = tmp_path / "array.gds"
    layout = build_array(cell, rows, cols, gds)
    spice = tmp_path / "array.spice"
    array_circuit(cell, rows, cols).write_spice(spice)
    return gds, spice, layout


SIZES = pytest.mark.parametrize("rows,cols", [(2, 2), (2, 1), (2, 3), (4, 5)])


@SIZES
def test_array_is_drc_clean(rows, cols, tmp_path):
    gds, _, layout = build(CELL, tmp_path, rows, cols)
    assert run_drc(gds, layout.name, TECH, tmp_path).violations == []


@SIZES
def test_array_matches_schematic(rows, cols, tmp_path):
    gds, spice, layout = build(CELL, tmp_path, rows, cols)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path)
    print(result.log.read_text()[-4000:])
    assert result.match


def test_array_without_mirroring_fails_lvs(tmp_path):
    gds, spice, layout = build(replace(CELL, mirror_x=False, mirror_y=False), tmp_path)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path).match


def test_array_with_open_rows_fails_lvs(tmp_path):
    """Rows too far apart to touch: supply and bitlines are open although the labels agree."""
    gds, spice, layout = build(replace(CELL, pitch_y=2.2), tmp_path)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path).match


# The top end rows only fit above an even number of rows.
@pytest.mark.parametrize("rows,cols", [(0, 2), (2, -1), (1.5, 2), (3, 2), (True, 2)])
def test_bad_size(rows, cols, tmp_path):
    with pytest.raises(ValueError, match="rows|cols"):
        build_array(CELL, rows, cols, tmp_path / "a.gds")


@pytest.mark.parametrize("pattern", ["0101", "1010", "0110"])
def test_extracted_array_writes_and_reads(pattern, tmp_path):
    gds, _, layout = build(CELL, tmp_path)
    bits = [[int(pattern[0]), int(pattern[1])], [int(pattern[2]), int(pattern[3])]]
    assert write_then_read(CELL, TECH, gds, layout.name, bits, tmp_path) == bits


def test_wrong_row_order_is_visible(tmp_path):
    """LVS cannot see a renumbering made on both sides, so pin down where each pin is."""
    _, spice, layout = build(CELL, tmp_path, 4, 3)
    x = [layout.pins[f"bl0_{col}"][1] for col in range(3)]
    y = [layout.pins[name][2] for name in ("dwl0_0", "wl0_0", "wl0_1", "wl0_2", "wl0_3", "dwl0_1")]
    assert x == sorted(x) and y == sorted(y)
    calls = [line for line in spice.read_text().split(".subckt array_4x3")[1].splitlines() if line.startswith("x")]
    kinds = [line.split()[-1].rsplit("__", 1)[1] for line in calls]
    assert (kinds.count("openram_dp_cell"), kinds.count("openram_dp_cell_dummy"),
            kinds.count("openram_dp_cell_cap_col")) == (12, 6, 6)
