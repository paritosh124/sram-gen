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


def test_array_is_drc_clean(tmp_path):
    gds, _, layout = build(CELL, tmp_path)
    assert run_drc(gds, layout.name, TECH, tmp_path).violations == []


def test_array_matches_schematic(tmp_path):
    gds, spice, layout = build(CELL, tmp_path)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path)
    print(result.log.read_text()[-4000:])
    assert result.match


def test_array_without_mirroring_fails_lvs(tmp_path):
    gds, spice, layout = build(replace(CELL, mirror_x=False, mirror_y=False), tmp_path)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path).match


@pytest.mark.parametrize("rows,cols", [(0, 2), (2, -1), (1.5, 2)])
def test_bad_size(rows, cols, tmp_path):
    with pytest.raises(ValueError, match="rows|cols"):
        build_array(CELL, rows, cols, tmp_path / "a.gds")


@pytest.mark.parametrize("pattern", ["0101", "1010", "0110"])
def test_extracted_array_writes_and_reads(pattern, tmp_path):
    gds, _, layout = build(CELL, tmp_path)
    bits = [[int(pattern[0]), int(pattern[1])], [int(pattern[2]), int(pattern[3])]]
    assert write_then_read(CELL, TECH, gds, layout.name, bits, tmp_path) == bits
