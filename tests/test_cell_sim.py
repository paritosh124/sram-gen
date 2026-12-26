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
    print(f"{corner} {temp}C {vdd}V bitline_diff={r.bitline_diff_mv:.0f}mV")
    assert r.write_ok and r.read_stable
    assert r.bitline_diff_mv > 100


def test_wordline_low_does_not_write(tmp_path):
    r = check_cell(CELL, TECH, "tt", 27, 1.8, tmp_path, wordline=False)
    assert not r.write_ok
    assert r.bitline_diff_mv < 10
