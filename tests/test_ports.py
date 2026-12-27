"""The measurements behind the Liberty files."""
import gzip
import re

import numpy as np
import pytest

from sramgen.characterize import input_wires
from sramgen.characterize_macro import expected_reads, operate_macro, ramps, settling
from sramgen.characterize_ports import (LOADS_PF, SLEWS, area, crossing, first_that_holds, measure_access, measure_constraints,
                                        program, setup_room, wire_delays)
from sramgen.flop import build_flops
from sramgen.verify import ToolError
from test_macro import CELL, FLOP, TECH, build


def test_ramps_cross_half_the_supply_on_time():
    assert ramps("x", [(0, 0, 0), (5, 1, 0.6), (6, 1, 0.6), (7, 0, 0.06)], 1.8) == "vx x 0 pwl(0 0 4.5n 0 5.5n 1.8 6.95n 1.8 7.05n 0)"


def test_a_pulse_shorter_than_its_edges_does_not_reach_the_supply():
    """The two edges meet where their lines cross; time never runs backwards."""
    assert ramps("x", [(0, 0, 0), (5, 1, 0.6), (5.4, 0, 0.6), (9, 1, 0.6)], 1.0) == "vx x 0 pwl(0 0 4.5n 0 5.2n 0.7 5.9n 0 8.5n 0 9.5n 1)"
    with pytest.raises(ValueError, match="x: changes back before"):
        ramps("x", [(0, 0, 0), (5, 1, 0.6), (4.9, 0, 0.6)], 1.0)


def test_crossing_is_the_last_one_and_has_to_stay():
    time = np.arange(5.0)
    assert crossing(time, np.array([0, 1, 0, 1, 1.0]), 0.5, True) == 2.5
    assert crossing(time, np.array([1, 1, 0, 0, 0.0]), 0.25, False) == 1.75
    for wave in ([0, 1, 1, 1, 0.0], [1, 1, 1, 1, 1.0]):
        with pytest.raises(ToolError):
            crossing(time, np.array(wave), 0.5, True)
    assert area(time, time, 0.5, 2.5) == pytest.approx(3)


def test_the_limit_is_the_first_offset_without_a_later_failure():
    assert first_that_holds([1, 2, 3, 4, 5], [1.0, None, 1.2, 1.04, 1.0]) == 4
    for delays, problem in (([1.0, None], "longest"), ([1.0, 1.0], "shortest")):
        with pytest.raises(ToolError, match=problem):
            first_that_holds([1, 2], delays)


NET = "R0 clk clk.n1 100\nR1 clk.n1 clk.t1 100\nC0 clk.t1 gnd 10f\nC1 clk.n1 vdd 10f\nX1 a clk.t1 gnd gnd n w=1 l=1\n"


def test_wire_delay_is_that_of_elmore():
    assert wire_delays(NET, ["clk"]) == {"clk": pytest.approx(100 * 30e-15 * 1e9 + 100 * 20e-15 * 1e9)}
    # Magic leaves out the resistance of a short wire, and the gate is then on the pin itself
    assert wire_delays("X1 a clk gnd gnd n w=1 l=1\nC1 clk vdd 10f\n", ["clk"]) == {"clk": 0}
    with pytest.raises(ToolError, match="clk: a gate without a wire"):
        wire_delays("X1 a other gnd gnd n w=1 l=1\n", ["clk"])
    with pytest.raises(ToolError, match="clk: a gate without a wire"):
        wire_delays(NET.replace("R1 clk.n1 clk.t1", "R1 clk.n1 clk.n2"), ["clk"])


def test_every_read_of_the_program_switches_all_outputs():
    shown = expected_reads([op[:3] for op in program(16, 8, SLEWS)])
    assert shown[3:-1] == [0, 255] * 3 + [0] and shown[-1] == 0


def library_tables(corner: str, kind: str) -> dict:
    """Setup or hold of the flip-flop in the foundry's own library."""
    folder = TECH.pdk_path("libs.ref/sky130_fd_sc_hd/lib")
    with gzip.open(folder / f"sky130_fd_sc_hd__{corner}.lib.gz", "rt") as file:
        text = file.read()
    cell = text[text.index(f'cell ("{FLOP.name}")'):]
    pin = cell[cell.index('pin ("D")'):cell.index('pin ("Q")')]
    timing = next(part for part in pin.split("timing () {")[1:] if f'"{kind}_rising"' in part)
    out = {}
    for way in ("rise", "fall"):
        table = timing[timing.index(f"{way}_constraint"):]
        numbers = [[float(v) for v in row.split(",")] for row in re.findall(r'"([-\d., ]+)"', table)[:5]]
        out[way] = numbers[0], numbers[1], np.array(numbers[2:5])
    return out


@pytest.mark.parametrize("point,corner", [(("tt", 25, 1.8), "tt_025C_1v80"), (("ss", -40, 1.6), "ss_n40C_1v60"), (("ff", -40, 1.95), "ff_n40C_1v95")],
                         ids=["tt", "ss", "ff"])
def test_setup_and_hold_agree_with_the_library_of_the_foundry(point, corner, tmp_path):
    """Ours are measured on the flip-flop with its wires, for a smaller loss of speed, and rounded up to the next 20 ps. The
    library has each limit alone, with all the time on the other side. Our setup is longer by `setup_room`, so none is shorter
    than the library's. Our hold belongs to an input that has come just that long before, and that may have come fast and leave
    slowly. The library knows no such pairs, so only an input that leaves fast can be compared from above. At the slow corner
    all that makes ours up to 0.42 ns longer."""
    longer = 0.42 if point[0] == "ss" else 0.12
    row = build_flops(FLOP, TECH, 1, FLOP.width + FLOP.tap_width, tmp_path / "flop.gds")
    m = measure_constraints(TECH, tmp_path / "flop.gds", row.name, tmp_path / "sim", *point)
    wrong = []
    for kind in ("setup", "hold"):
        for way, (clocks, inputs, values) in library_tables(corner, kind).items():
            for clock, found in zip(SLEWS, m[f"{kind}_{way}"]):
                theirs = [np.interp(slew, inputs, [np.interp(clock, clocks, column) for column in values.T]) for slew in SLEWS]
                print(corner, kind, way, clock, "ours", found, "library", np.round(theirs, 3))
                room = [setup_room(slew) if kind == "setup" else 0 for slew in SLEWS]
                for i, (a, b, c) in enumerate(zip(found, theirs, room)):
                    fits = b - 0.08 < a - c < b + longer and a > b if kind == "setup" else b - 0.06 < a and (i or a < b + longer)
                    if not fits:
                        wrong.append((kind, way, clock, i, a, b))
    assert not wrong


def test_an_output_is_right_from_its_last_crossing_on():
    time = np.array([1.0, 2.0, 2.05, 3.0])
    assert settling(time, np.array([0.0, 0.8, 1.8, 1.8]), 0.9, True) == pytest.approx(2.005)
    assert settling(time, np.array([1.8, 1.0, 0.5, 0.0]), 0.9, False) == pytest.approx(2.01)
    assert settling(time, np.array([1.8, 1.8, 1.8, 1.8]), 0.9, True) == 1.0  # right all the time
    assert settling(time, np.array([1.8, 1.8, 1.8, 0.0]), 0.9, True) == 3.0  # never right for good


def test_pins_of_a_small_memory(tmp_path):
    gds, _, made = build(tmp_path, 16, 32)
    m = measure_access(TECH, gds, made, tmp_path / "ports", "tt", 27, 1.8)
    print(m)
    ones = 255
    operations = [("write", 0, ones), ("write", 0, 0), ("write", 63, ones), ("read", 0, None), ("read", 63, None), ("read", 0, None)]
    other = operate_macro(TECH, gds, made, operations, 20, tmp_path / "other", "tt", 27, 1.8, slew=SLEWS[0])
    assert max(m[f"delay_{way}"][0][LOADS_PF.index(0.03)] for way in ("rise", "fall")) == pytest.approx(other["delay"], abs=0.03)
    for way in ("rise", "fall"):
        for what in ("delay", "transition"):
            rows = np.array(m[f"{what}_{way}"])
            assert (np.diff(rows, axis=1) > 0).all()  # with the load
        assert (np.diff(np.array(m[f"delay_{way}"]), axis=0) > 0).all()  # with the transition of the clock
    pin = m["capacitance"]
    assert pin.keys() == {"clk", "csb", "web", "a", "din"}
    assert all(0.0017 < pin[net] < 0.03 for net in ("csb", "web", "a", "din")) and 18 * 0.0017 < pin["clk"] < 0.3
    assert 0 < m["energy"]["idle"] < m["energy"]["read"] and m["energy"]["idle"] < m["energy"]["write"]
    # An idle cycle charges at least the clock pins. A read or write charges one of the two bitlines of each column, of some
    # 25 fF at 16 rows, by no more than the supply, and what is around them takes a few times that.
    assert pin["clk"] * 1.8 ** 2 < m["energy"]["idle"] < 10 * pin["clk"] * 1.8 ** 2
    assert 32 * 0.025 * 1.8 ** 2 < min(m["energy"]["read"], m["energy"]["write"]) < max(m["energy"]["read"], m["energy"]["write"]) < 10 * 32 * 0.025 * 1.8 ** 2
    assert m["leakage"] < 2000  # nW


def test_wires_of_the_inputs_are_fast(tmp_path):
    found = input_wires(TECH, CELL, FLOP, 16, 8, tmp_path)
    assert 0 <= found["input"] < 0.05 and 0 <= found["clock"] < 0.05
