from pathlib import Path

import pytest

from sramgen.bitcell import load_bitcell
from sramgen.circuits.replica import replica_circuit
from sramgen.replica import build_replica
from sramgen.tech import load_tech
from sramgen.verify import metal_nets, run_drc, run_lvs

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))


def build(tmp_path, rows, joined, drawn=None):
    layout = build_replica(CELL, TECH, rows, drawn or joined, tmp_path, tmp_path / "replica.gds")
    circuit = replica_circuit(CELL, TECH, rows, joined, tmp_path)
    circuit.name = layout.name
    circuit.write_spice(tmp_path / "replica.spice")
    return tmp_path / "replica.gds", tmp_path / "replica.spice", layout


@pytest.mark.parametrize("deck", ["pdk", "shuttle"])
def test_replica_is_drc_clean(deck, tmp_path):
    gds, _, layout = build(tmp_path, 8, 3)
    violations = run_drc(gds, layout.name, TECH, tmp_path, *([TECH.shuttle_deck] if deck == "shuttle" else [])).violations
    ours = [v for v in violations if not CELL.allows(v)]
    print(deck, len(violations), len(ours), [(v.rule, v.bbox, v.cell) for v in ours[:8]])
    assert not ours


@pytest.mark.parametrize("rows,joined", [(8, 3), (64, 4)])
def test_replica_matches_schematic(rows, joined, tmp_path):
    gds, spice, layout = build(tmp_path, rows, joined)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


def test_another_number_of_joined_wordlines_fails_lvs(tmp_path):
    gds, spice, layout = build(tmp_path, 8, 3, drawn=4)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs").match


def test_the_idle_wordlines_are_on_the_ground_metal(tmp_path):
    gds, _, layout = build(tmp_path, 8, 3)
    left = {net.names: net.box[0] for net in metal_nets(gds, layout.name, TECH) if net.names}
    assert left["gnd_array",] < 0 and left["rwl",] < 0  # both reach the bar beside the array, whose edge is at 0
    assert not left.keys() - {("gnd",), ("gnd_array",), ("gnd_well",), ("vdd_array",), ("vdd_columns",), ("vdd_well",),
                              ("pre_b",), ("rwe",), ("rbl",), ("rwl",)}


@pytest.mark.parametrize("joined", [0, 8])
def test_a_wrong_number_of_joined_wordlines_is_named(joined, tmp_path):
    with pytest.raises(ValueError, match="joined must be from 1 to 7"):
        build_replica(CELL, TECH, 8, joined, tmp_path, tmp_path / "replica.gds")
