"""The drawings are read back: their lines and dots alone have to give the nets of the netlist."""
from collections import Counter
from pathlib import Path

import pytest

from sramgen.bitcell import load_bitcell
from sramgen.circuits.column import column_circuit
from sramgen.circuits.core import core_circuit
from sramgen.circuits.macro import macro_circuit
from sramgen.circuits.row import row_circuit
from sramgen.flop import load_flop
from sramgen.logic import Block, Gate, column_decoder, control, decoder
from sramgen.render import transistors
from sramgen.replica import REPLICA_CELLS
from sramgen.schematic import CELLS, SUPPLIES, Sheet, block_sheet, cell_sheet, memory_sheet
from sramgen.tech import load_tech

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
FLOP = load_flop(Path("tech/sky130_flop.yaml"))
BLOCKS = [decoder("row_low", ["a0", "a1", "a2"], "low", "wl_en"), decoder("row_high", ["a0", "a1", "a2"], "high"),
          column_decoder(["a0", "a1"]), control(0.35)]


def on(line, point) -> bool:
    (x0, y0), (x1, y1) = line
    return x0 <= point[0] <= x1 and y0 <= point[1] <= y1


def groups(sheet) -> set:
    """Sets of pins that the drawn lines join. Lines that only cross are apart, unless there is a dot."""
    lines = [line for some in sheet.wires.values() for line in some]
    parent = list(range(len(lines)))

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for i, a in enumerate(lines):
        for j, b in enumerate(lines[:i]):
            touching = [p for p in (*a, *b, *sheet.dots) if on(a, p) and on(b, p)]
            if touching:
                parent[root(i)] = root(j)
    found = {}
    for k, (_, place, _) in enumerate(sheet.pins):
        ends = {root(i) for i, line in enumerate(lines) if on(line, place)}
        assert len(ends) < 2, place
        found.setdefault(ends.pop() if ends else ("alone", k), set()).add(k)
    return {frozenset(pins) for pins in found.values()}


def check(sheet):
    wanted = {}
    for k, (net, _, _) in enumerate(sheet.pins):
        wanted.setdefault((net, k) if net in SUPPLIES else net, set()).add(k)
    assert groups(sheet) == {frozenset(pins) for pins in wanted.values()}
    for lines in sheet.wires.values():  # no wire runs through a symbol
        for (x0, y0), (x1, y1) in lines:
            assert not sheet.closed & {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


@pytest.mark.parametrize("name", CELLS)
def test_cell_is_drawn_as_in_the_netlist(name, tmp_path):
    column_circuit(TECH, 1, tmp_path)
    row_circuit(TECH, 4, tmp_path)
    sheet = cell_sheet(tmp_path / f"{name}.spice", name)
    check(sheet)
    devices = transistors(tmp_path / f"{name}.spice", name)
    ports = [w for w in (tmp_path / f"{name}.spice").read_text().splitlines()[0].split()[2:] if w not in SUPPLIES]
    assert Counter(net for net, _, _ in sheet.pins) == Counter([*(net for d in devices for net in d[1:4]), *ports])
    sheet.save(tmp_path / "a.png")
    assert (tmp_path / "a.png").stat().st_size > 0


@pytest.mark.parametrize("block", BLOCKS, ids=lambda block: block.name)
def test_block_is_drawn_as_in_the_list_of_gates(block):
    sheet = block_sheet(block)
    check(sheet)
    pins = [*block.inputs, *block.outputs, *(net for g in block.gates for net in (*g.inputs, g.output))]
    assert Counter(net for net, _, _ in sheet.pins) == Counter(pins)


def test_memory_is_drawn_as_in_the_netlist(tmp_path):
    memory = macro_circuit(CELL, TECH, FLOP, 16, 8, REPLICA_CELLS, tmp_path)
    core = core_circuit(CELL, TECH, 16, 8, tmp_path)
    sheet = memory_sheet(memory, core)
    check(sheet)
    assert {"clk", "wl", "bl", "br", "sel", "sel_b", "held_a", "dout"} <= {net for net, _, _ in sheet.pins}
    memory.ports.append("scan")
    with pytest.raises(ValueError, match="pins of the memory: scan"):
        memory_sheet(memory, core)


def test_reading_back_finds_a_missing_wire_and_a_wrong_dot():
    sheet = block_sheet(Block("two", ("a", "b"), ("y", "z"), (Gate(("a", "b"), "y"), Gate(("b", "a"), "z"))))
    check(sheet)
    crossing = next((x, y) for (x, y0), (x1, y1) in sheet.wires["a"] if x == x1 for y in range(y0 + 1, y1)
                    if any(on(line, (x, y)) for line in sheet.wires["b"]) and (x, y) not in sheet.dots)
    sheet.dots.add(crossing)
    with pytest.raises(AssertionError):
        check(sheet)
    sheet.dots.remove(crossing)
    sheet.wires["y"].pop()
    with pytest.raises(AssertionError):
        check(sheet)


def test_a_net_with_one_pin_is_an_error():
    sheet = Sheet("open")
    sheet.pin("a", (0, 0), (1, 0))
    with pytest.raises(ValueError, match="nothing to join a to"):
        sheet.join()
