from pathlib import Path

import pytest

from sramgen.bitcell import load_bitcell
from sramgen.characterize_cell import check_cell
from sramgen.tech import load_tech

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))


@pytest.mark.parametrize("vdd", TECH.voltages)
@pytest.mark.parametrize("temp", TECH.temps)
@pytest.mark.parametrize("corner", TECH.corners)
def test_cell_reads_and_writes(corner, temp, vdd, tmp_path):
    r = check_cell(CELL, TECH, corner, temp, vdd, tmp_path)
    print(f"cell schematic {corner} {temp}C {vdd}V split={r.split_ns:.3f}ns bump={r.read_bump_mv:.0f}mV "
          f"diff={r.bitline_diff_mv:.0f}mV")
    assert r.write_ok and r.read_stable
    assert r.split_ns < 1  # a tenth of the half period at the 50 MHz target
    assert r.read_bump_mv < 250 * vdd


def test_corner_and_temperature_reach_the_models(tmp_path):
    split = lambda corner, temp: check_cell(CELL, TECH, corner, temp, 1.8, tmp_path).split_ns
    slow, typical, fast = (split(corner, 27) for corner in ("ss", "tt", "ff"))
    assert slow > 1.05 * typical and typical > 1.05 * fast
    assert abs(split("tt", 100) / typical - 1) > 0.02


def test_wordline_low_does_not_write(tmp_path):
    r = check_cell(CELL, TECH, "tt", 27, 1.8, tmp_path, wordline=False)
    assert not r.write_ok
    assert r.bitline_diff_mv < 10
