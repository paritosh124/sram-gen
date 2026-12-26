from dataclasses import replace
from pathlib import Path

import pytest

from sramgen.array import bitline_positions
from sramgen.bitcell import load_bitcell
from sramgen.characterize_control import EXPECTED, access_timing
from sramgen.circuits.logic import write_logic
from sramgen.column import build_columns
from sramgen.logic import Block, Gate, build_logic, column_decoder, control, decoder
from sramgen.replica import REPLICA_CELLS, build_replica
from sramgen.tech import load_tech
from sramgen.verify import run_drc, run_lvs, run_magic_drc
from limits import CELL_SPREAD, FLOP_NS, LOADS, SENSE_NEEDS_V, WEAKEST_CELL

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
BLOCKS = {b.name: b for b in (decoder("row_low", ["a0", "a1", "a2"], "low", "wl_en"), decoder("row_high", ["a0", "a1", "a2"], "high"),
                              column_decoder(["a0", "a1"]), control(TECH.sizes["logic_delay"][2]))}
PERIOD = 20  # ns, the 50 MHz of the design
SHORTEST = 8, 13  # ns that the clock has to be high, and with the shortest low phase the period: see the README
SKEW_NS = 0.1  # the clock may reach the flip-flops this much later than the control block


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
    # clk, csb, web, rbl -> pre_b, wl_en, we_b, se, rwl, rwe
    ((0, 0, 1, 0), (0, 0, 1, 0, 0, 0)), ((1, 1, 1, 0), (0, 0, 1, 0, 0, 0)), ((1, 0, 1, 1), (1, 1, 1, 0, 1, 0)),
    ((1, 0, 1, 0), (1, 1, 1, 1, 1, 0)), ((1, 0, 0, 1), (1, 1, 0, 0, 1, 1)), ((1, 0, 0, 0), (1, 1, 0, 0, 1, 1))])
def test_control_enables(inputs, expected):
    got = evaluate(BLOCKS["control"], dict(zip(("clk", "csb", "web", "rbl"), inputs)))
    assert got == dict(zip(("pre_b", "wl_en", "we_b", "se", "rwl", "rwe"), expected))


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


def access(tmp_path, flop_ns, high, *point, period=PERIOD):
    rows = {f"a{i}": f"row_a{i}" for i in range(3)}, {f"a{i}": f"row_a{i + 3}" for i in range(3)}
    parts = [(build(name, tmp_path)[0], name, nets) for name, nets in (
        ("control", {}), ("row_low", rows[0]), ("row_high", rows[1]), ("column_decoder", {f"a{i}": f"col_a{i}" for i in range(2)}))]
    layout = build_columns(TECH, *bitline_positions(CELL, 4), 1, tmp_path / "columns.gds")
    parts.append((tmp_path / "columns.gds", layout.name, {"pre_d_b": "pre_b"}))
    replica = build_replica(CELL, TECH, 64, REPLICA_CELLS, tmp_path, tmp_path / "replica.gds")
    parts.append((tmp_path / "replica.gds", replica.name, {}))
    return access_timing(CELL, TECH, parts, LOADS, period, high, flop_ns, tmp_path / "sim", *point)


def test_a_late_flip_flop_is_noticed(tmp_path):
    assert access(tmp_path, 3, PERIOD / 2, "tt", 27, 1.8)["idle"] > 0.9  # the wordline still rises for the access before


@pytest.mark.parametrize("corner,temp,vdd,high,period", [
    *((*point, 10, PERIOD) for point in FLOP_NS),
    ("ss", -40, 1.62, 12, PERIOD), ("ff", -40, 1.98, 12, PERIOD), ("ff", -40, 1.98, 8, PERIOD),  # the clock is not symmetric
    *((*point, *SHORTEST) for point in (("ss", -40, 1.62), ("ss", 100, 1.62), ("sf", -40, 1.62)))])
def test_accesses_return_the_right_data(corner, temp, vdd, high, period, tmp_path):
    m = access(tmp_path, FLOP_NS[corner, temp, vdd] + SKEW_NS, high, corner, temp, vdd, period=period)
    print(f"control, decoders, replica and columns extracted, cells and wordline drivers from schematics, no wire resistance, "
          f"{corner} {temp}C {vdd}V, clock high {high} of {period} ns: "
          + ", ".join(f"{k} {v:.3f}" if isinstance(v, float) else f"{k} {v}" for k, v in m.items()))
    assert m["stored"] and m["read"] == EXPECTED
    assert -0.1 < m["replica_lag"][0] and m["replica_lag"][1] < 0.2
    assert m["off_before_on"] > 0 and m["on_after_off"] > 0
    # The cell of the test is a mean one. The weakest cell may meet replica cells that are three deviations fast.
    fast_replica = 1 + 3 * CELL_SPREAD / REPLICA_CELLS ** 0.5
    assert m["split"] * WEAKEST_CELL / fast_replica > SENSE_NEEDS_V
    assert m["sense"] < high - 1  # the amplifier needs time before the clock falls
    assert m["write"] > 2
    assert max(m["idle"], m["stray"], m["se_in_write"]) < 0.1 * vdd
