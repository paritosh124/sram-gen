from dataclasses import replace
from pathlib import Path

import pytest

from sramgen.bitcell import load_bitcell
from sramgen.characterize_control import access_timing
from sramgen.circuits.logic import write_logic
from sramgen.logic import Block, Gate, build_logic, column_decoder, control, decoder
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
BLOCKS = {b.name: b for b in (decoder("row_low", ["a0", "a1", "a2"], "low", "wl_en"), decoder("row_high", ["a0", "a1", "a2"], "high"),
                              column_decoder(["a0", "a1"]), control(TECH.sizes["logic_delay"][2]))}
PERIOD = 20  # ns, the 50 MHz of the design
REPLICA_CELLS = 4
# fF for 64 x 128, estimated: about 1.7 per um of gate width and 0.2 per um of wire
LOADS = {"pre_b": 900, "we_b": 330, "se": 390, "low_0": 60, "wl": 200}
# Corner points, and the clock to output delay in ns that a flip-flop may have there. tests/test_flop.py checks it.
FLOP_NS = {("tt", 27, 1.8): 0.42, ("ss", 100, 1.62): 0.8, ("ss", -40, 1.62): 0.9, ("fs", 100, 1.62): 0.6,
           ("sf", -40, 1.62): 0.75, ("ff", -40, 1.98): 0.27, ("ff", 100, 1.98): 0.32}


def evaluate(block, values: dict) -> dict:
    """Outputs of the gate list, by repetition until nothing changes."""
    state = dict(values)
    for _ in range(100):
        before = dict(state)
        for gate in block.gates:
            state[gate.output] = int(not all(state.get(net, 0) for net in gate.inputs))
        if state == before:
            return {net: state[net] for net in block.outputs}
    raise AssertionError(f"{block.name} does not settle")


@pytest.mark.parametrize("address", range(8))
def test_every_address_selects_one_line(address):
    bits = {f"a{k}": address >> k & 1 for k in range(3)}
    chosen = {f"_{i}": int(i == address) for i in range(8)}
    assert evaluate(BLOCKS["row_high"], bits) == {f"high{i}": v for i, v in chosen.items()}
    assert evaluate(BLOCKS["row_low"], {**bits, "wl_en": 1}) == {f"low{i}": v for i, v in chosen.items()}
    assert not any(evaluate(BLOCKS["row_low"], {**bits, "wl_en": 0}).values())
    selects = evaluate(BLOCKS["column_decoder"], {k: bits[k] for k in ("a0", "a1")})
    assert selects == {f"sel_{i}{s}": int((i == address % 4) != (s == "_b")) for i in range(4) for s in ("", "_b")}


@pytest.mark.parametrize("inputs,expected", [
    ((0, 1, 0, 0), (0, 0, 1, 0)), ((1, 0, 0, 0), (0, 0, 1, 0)), ((1, 1, 0, 1), (1, 1, 1, 0)), ((1, 1, 0, 0), (1, 1, 1, 1)),
    ((1, 1, 1, 1), (1, 1, 0, 0)), ((1, 1, 1, 0), (1, 1, 0, 0))])
def test_control_enables(inputs, expected):
    got = evaluate(BLOCKS["control"], dict(zip(("clk", "cs", "we", "rbl"), inputs)))
    assert got == dict(zip(("pre_b", "wl_en", "we_b", "se"), expected))


def test_faulty_blocks_are_named():
    with pytest.raises(ValueError, match="nothing drives b"):
        Block("bad", ("a",), ("y",), (Gate(("a", "b"), "y"),))
    with pytest.raises(ValueError, match="y has more than one driver"):
        Block("bad", ("a",), ("y",), (Gate(("a",), "y"), Gate(("a",), "y")))


def build(name, tmp_path, tech=TECH):
    build_logic(BLOCKS[name], tech, tmp_path / f"{name}.gds")
    write_logic(BLOCKS[name], TECH, tmp_path / f"{name}.spice")
    return tmp_path / f"{name}.gds", tmp_path / f"{name}.spice"


@pytest.mark.parametrize("deck", ["pdk", "shuttle", "magic"])
@pytest.mark.parametrize("name", BLOCKS)
def test_logic_is_drc_clean(name, deck, tmp_path):
    gds, _ = build(name, tmp_path)
    check = {"pdk": lambda: run_drc(gds, name, TECH, tmp_path),
             "shuttle": lambda: run_drc(gds, name, TECH, tmp_path, TECH.shuttle_deck),
             "magic": lambda: run_magic_drc(gds, name, TECH, tmp_path)}[deck]
    violations = check().violations
    print(deck, len(violations), sorted({v.rule for v in violations}), [(v.rule, v.bbox, v.cell) for v in violations[:8]])
    assert not violations


@pytest.mark.parametrize("name", BLOCKS)
def test_logic_matches_schematic(name, tmp_path):
    gds, spice = build(name, tmp_path)
    result = run_lvs(gds, name, spice, TECH, tmp_path / "lvs")
    print(result.log.read_text()[-5000:])
    assert result.match


def test_a_wider_gate_fails_lvs(tmp_path):
    gds, spice = build("control", tmp_path, replace(TECH, sizes={**TECH.sizes, "logic_p": [1.5, 1]}))
    assert not run_lvs(gds, "control", spice, TECH, tmp_path / "lvs").match


def access(tmp_path, flop_ns, *point):
    parts = [(build(name, tmp_path)[0], name) for name in ("control", "row_low")]
    return access_timing(CELL, TECH, *parts, ("a0", "a1", "a2"), "low_0", LOADS, REPLICA_CELLS, PERIOD, flop_ns,
                         tmp_path / "sim", *point)


def test_a_late_flip_flop_is_noticed(tmp_path):
    assert access(tmp_path, 3, "tt", 27, 1.8)["idle"] > 0.9  # the wordline still rises for the access before


@pytest.mark.parametrize("corner,temp,vdd", FLOP_NS)
def test_an_access_keeps_its_order(corner, temp, vdd, tmp_path):
    m = access(tmp_path, FLOP_NS[corner, temp, vdd], corner, temp, vdd)
    print(f"control and predecoder extracted, rest schematic, {corner} {temp}C {vdd}V: "
          + ", ".join(f"{k} {v:.3f}" for k, v in m.items()))
    assert m["off_before_on"] > 0 and m["on_after_off"] > 0
    assert m["split"] > 0.1  # twice what the sense amplifier needs, see test_column
    assert m["sense"] < PERIOD / 2 - 1  # the amplifier needs time before the clock falls
    assert m["write"] > 2
    assert m["idle"] < 0.1 * vdd and m["se_in_write"] < 0.1 * vdd
