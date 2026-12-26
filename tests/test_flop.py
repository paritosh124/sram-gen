from dataclasses import replace
from pathlib import Path

import pytest

from sramgen.flop import build_flops, clock_to_output, flop_circuit, load_flop
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc
from test_logic import FLOP_NS

TECH = load_tech(Path("tech/sky130.yaml"))
FLOP = load_flop(Path("tech/sky130_flop.yaml"))
PITCH = 10


def build(tmp_path, flop=FLOP):
    layout = build_flops(flop, TECH, 3, PITCH, tmp_path / "flops.gds")
    flop_circuit(FLOP, TECH, 3).write_spice(tmp_path / "flops.spice")
    return tmp_path / "flops.gds", tmp_path / "flops.spice", layout


def test_a_narrow_pitch_is_named():
    with pytest.raises(ValueError, match="need 8.28, the pitch is 8"):
        build_flops(FLOP, TECH, 3, 8, "unused.gds")


@pytest.mark.parametrize("deck", ["pdk", "shuttle", "magic"])
def test_flops_are_drc_clean(deck, tmp_path):
    gds, _, layout = build(tmp_path)
    check = {"pdk": lambda: run_drc(gds, layout.name, TECH, tmp_path),
             "shuttle": lambda: run_drc(gds, layout.name, TECH, tmp_path, TECH.shuttle_deck),
             "magic": lambda: run_magic_drc(gds, layout.name, TECH, tmp_path)}[deck]
    violations = check().violations
    print(deck, len(violations), sorted({v.rule for v in violations}), [(v.rule, v.bbox, v.cell) for v in violations[:8]])
    assert not violations


def test_flops_match_schematic(tmp_path):
    gds, spice, layout = build(tmp_path)
    result = run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


def test_a_pin_in_the_wrong_place_fails_lvs(tmp_path):
    moved = replace(FLOP, pins={**FLOP.pins, "d": [1.1, 1.0]})  # a node inside the cell
    gds, spice, layout = build(tmp_path, moved)
    assert not run_lvs(gds, layout.name, spice, TECH, tmp_path / "lvs").match


@pytest.mark.parametrize("corner,temp,vdd", FLOP_NS)
def test_flops_are_as_fast_as_the_control_block_expects(corner, temp, vdd, tmp_path):
    gds, _, layout = build(tmp_path)
    delay, held = clock_to_output(TECH, gds, layout.name, tmp_path / "sim", corner, temp, vdd, 0.4, 30)
    print(f"flip-flops extracted, {corner} {temp}C {vdd}V, 0.4 ns setup, 30 fF: clock to output {delay * 1e12:.0f} ps")
    assert held == [1, 0]
    assert delay < FLOP_NS[corner, temp, vdd] * 1e-9
