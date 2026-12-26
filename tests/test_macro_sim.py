"""The complete memory at work, from pin to pin."""
import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from test_macro import TECH, build

PERIOD = 20  # ns, the 50 MHz of the design


def program(rows) -> list:
    """Two words in the first and the last row, and a neighbour of the first. Every address bit changes, each word is
    overwritten once, and `dout` has to stay through writes and idle cycles."""
    first, last, neighbour = 0, 4 * rows - 1, 4
    return [("write", first, 0b01), ("write", last, 0b10), ("write", neighbour, 0b10), ("read", first, None),
            ("read", last, None), ("idle", None, None), ("write", first, 0b11), ("read", neighbour, None),
            ("write", last, 0b01), ("read", last, None), ("read", first, None), ("read", neighbour, None)]


def short_program(rows) -> list:
    """For the slow netlist with wire resistance: opposite words at both ends of the array, every address bit changes."""
    first, last = 0, 4 * rows - 1
    return [("write", first, 0b01), ("write", last, 0b10), ("read", first, None), ("read", last, None)]


def test_what_the_program_should_show():
    assert expected_reads(program(16)) == [None, None, None, 0b01, 0b10, 0b10, 0b10, 0b10, 0b10, 0b01, 0b11, 0b10]


POINTS = [(16, "tt", 27, 1.8), (16, "ss", -40, 1.62), (16, "fs", 100, 1.62), (16, "ff", -40, 1.98), (16, "sf", 100, 1.98),
          (64, "tt", 27, 1.8), (64, "ss", -40, 1.62), (64, "fs", 100, 1.62)]


@pytest.mark.parametrize("wires", ["capacitance", "resistance"])
@pytest.mark.parametrize("rows,corner,temp,vdd", POINTS)
def test_memory_returns_what_was_written(rows, corner, temp, vdd, wires, tmp_path):
    gds, _, made = build(tmp_path, rows)
    operations = (short_program if wires == "resistance" else program)(rows)
    held, delay = operate_macro(TECH, gds, made.name, operations, PERIOD, tmp_path / "sim", corner, temp, vdd,
                                resistance=wires == "resistance")
    print(f"macro {made.name} extracted with {wires}, {corner} {temp}C {vdd}V, {PERIOD} ns: clock to output {delay:.2f} ns, dout {held}")
    for (kind, *_), bits, word in zip(operations, held, expected_reads(operations)):
        if word is not None:
            assert bits == [word >> i & 1 for i in range(2)], kind
    assert delay < PERIOD / 2
