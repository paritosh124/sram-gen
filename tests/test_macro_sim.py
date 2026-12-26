"""The complete memory at work, from pin to pin."""
import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from test_macro import TECH, build

PERIOD = 20  # ns, the 50 MHz of the design
# Largest dip of a supply inside the memory that is allowed, as a part of the supply. All current enters through one strap here, while a chip
# joins all of them, so this is the worst way to connect the memory.
DROP = 0.08


def widen(operations, words) -> list:
    """The same for words of `words` bits: the two bits of each pattern repeat."""
    return [(kind, address, None if data is None else sum(data << i for i in range(0, words, 2))) for kind, address, data in operations]


def program(rows) -> list:
    """The four columns in the first and the last row, and the row next to the first. Between the first two reads every
    address bit changes. Each write beside a stored word, in the same row, must leave that word alone. One word is
    overwritten and read at once. `dout` has to stay through writes and idle cycles."""
    end = 4 * rows
    return [("write", 0, 0b01), ("write", 1, 0b10), ("write", end - 1, 0b10), ("write", end - 2, 0b01), ("write", 4, 0b10),
            ("read", 0, None), ("read", end - 1, None), ("idle", None, None), ("read", 1, None), ("read", end - 2, None),
            ("write", 0, 0b10), ("read", 0, None), ("write", end - 1, 0b01), ("read", end - 1, None), ("read", 4, None)]


def short_program(rows) -> list:
    """For the slow netlist with wire resistance: overwrite a known word, then read opposite words from the two ends of
    the same bitlines, one right after the other."""
    end = 4 * rows
    return [("write", 0, 0b01), ("write", 0, 0b10), ("write", end - 4, 0b01), ("read", end - 4, None), ("read", 0, None)]


def test_what_the_programs_should_show():
    assert expected_reads(program(16)) == [None] * 5 + [0b01, 0b10, 0b10, 0b10, 0b01, 0b01, 0b10, 0b10, 0b01, 0b10]
    assert expected_reads(short_program(16)) == [None] * 3 + [0b01, 0b10]
    assert widen([("write", 3, 0b01), ("write", 2, 0b10), ("read", 3, None)], 8) == [("write", 3, 0x55), ("write", 2, 0xaa), ("read", 3, None)]


POINTS = [(16, 8, "tt", 27, 1.8), (16, 8, "ss", -40, 1.62), (16, 8, "fs", 100, 1.62), (16, 8, "ff", -40, 1.98),
          (16, 8, "sf", 100, 1.98), (64, 8, "tt", 27, 1.8), (64, 8, "ss", -40, 1.62), (64, 8, "fs", 100, 1.62),
          (64, 128, "tt", 27, 1.8), (64, 128, "ss", -40, 1.62), (64, 128, "fs", 100, 1.62),
          (64, 128, "ff", -40, 1.98), (64, 128, "sf", 100, 1.98)]


@pytest.mark.parametrize("wires", ["capacitance", "resistance"])
@pytest.mark.parametrize("point", POINTS, ids=lambda p: f"{p[0]}x{p[1]}-" + "-".join(map(str, p[2:])))
def test_memory_returns_what_was_written(point, wires, tmp_path):
    rows, cols, corner, temp, vdd = point
    gds, _, made = build(tmp_path, rows, cols)
    operations = widen((short_program if wires == "resistance" or cols > 8 else program)(rows), cols // 4)
    m = operate_macro(TECH, gds, made.name, operations, PERIOD, tmp_path / "sim", corner, temp, vdd,
                      resistance=wires == "resistance", limit=2400 if cols == 8 else 20000)
    print(f"macro {made.name} extracted with {wires}, {corner} {temp}C {vdd}V, {PERIOD} ns: clock to output {m['delay']:.2f} ns, "
          f"supply drop {m['drop']}, dout {m['held']}")
    for (kind, *_), bits, word in zip(operations, m["held"], expected_reads(operations)):
        if word is not None:
            assert bits == [word >> i & 1 for i in range(cols // 4)], kind
    assert 0 < m["delay"] < PERIOD / 2
    assert (m["drop"] is not None) == (wires == "resistance") and (m["drop"] or 0) < DROP * vdd
