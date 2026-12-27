"""The complete memory at work, from pin to pin."""
import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from sramgen.verify import ToolError
from sramgen.verify.lvs import extract, supply_nodes
from test_macro import TECH, build

PERIOD = 20  # ns, the 50 MHz of the design
# Largest dip that is allowed in the supply wires inside the memory, as a part of the supply. As the README asks, the chip feeds every strap.
DROP = 0.05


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


CORNERS = [("tt", 27, 1.8), ("ss", -40, 1.62), ("fs", 100, 1.62), ("ff", -40, 1.98), ("sf", 100, 1.98)]
SMALL = [(16, 8, *corner) for corner in CORNERS] + [(64, 8, *corner) for corner in CORNERS[:3]]
FULL = [(64, 128, *corner) for corner in CORNERS]
# With wire resistance the full size does not finish in six hours. These have its full width, and SMALL has its full height.
# The ones with 128 columns take about five hours each and are in no job on GitHub.
WIDE = [(16, 32, *CORNERS[3])] + [(16, 128, *CORNERS[i]) for i in (0, 1, 3)]
CASES = [(point, "capacitance") for point in SMALL + FULL] + [(point, "resistance") for point in SMALL + WIDE]


def test_every_strap_is_fed_at_its_upper_end(tmp_path):
    gds, _, made = build(tmp_path, 16, 8)
    netlist = extract(gds, made.name, TECH, tmp_path / "x", capacitance=True, resistance=True)
    fed, feet = supply_nodes(netlist, made.name, made.supplies, 0.6)
    assert {net: len(nodes) for net, nodes in fed.items()} == {net: len(straps) for net, straps in made.supplies.items()}
    assert all(len(set(nodes)) == len(nodes) for nodes in fed.values())
    text = netlist.read_text()
    assert all(f" {node} " in text for nodes in fed.values() for node in nodes)
    # Every transistor on a supply is next to a point where the dip is measured, not only a sample of them
    assert all(len(feet[net]) > 500 for net in ("vdd", "gnd"))


PLACES = """scale 1000 1 500000
rnode "vdd.t1" 0 0 0 0 0
rnode "vdd.n1" 0 0 20 200 0
rnode "vdd.n2" 0 0 0 1000 0
rnode "vdd.n3" 0 0 800 2000 0
rnode "gnd.n1" 0 0 0 3000 0
"""


@pytest.mark.parametrize("straps,fed", [([0.0], ["vdd.n2"]), ([4.0, 0.0], ["vdd.n3", "vdd.n2"]), ([2.0], None)])
def test_the_highest_point_on_a_strap_is_fed(straps, fed, tmp_path):
    netlist = tmp_path / "layout.spice"
    netlist.write_text("R0 vdd.t1 vdd.n1 500\nR1 vdd.n1 vdd.n2 1\nR2 vdd.n2 vdd.n3 1\nR3 a.t1 a.n1 5\n")
    (tmp_path / "top.res.ext").write_text(PLACES)
    if fed is None:
        with pytest.raises(ToolError, match="strap of vdd at 2"):
            supply_nodes(netlist, "top", {"vdd": straps}, 0.6)
    else:
        assert supply_nodes(netlist, "top", {"vdd": straps}, 0.6) == ({"vdd": fed}, {"vdd": ["vdd.n1"]})


@pytest.mark.parametrize("point,wires", CASES, ids=["{}x{}-{}-{}-{}-".format(*point) + wires for point, wires in CASES])
def test_memory_returns_what_was_written(point, wires, tmp_path):
    rows, cols, corner, temp, vdd = point
    gds, _, made = build(tmp_path, rows, cols)
    operations = widen((short_program if wires == "resistance" or cols > 8 else program)(rows), cols // 4)
    m = operate_macro(TECH, gds, made, operations, PERIOD, tmp_path / "sim", corner, temp, vdd,
                      resistance=wires == "resistance", limit=2400 if cols == 8 else 20000)
    print(f"macro {made.name} extracted with {wires}, {corner} {temp}C {vdd}V, {PERIOD} ns: clock to output {m['delay']:.2f} ns, "
          f"supply drop {m['drop']}, dout {m['held']}")
    for (kind, *_), bits, word in zip(operations, m["held"], expected_reads(operations)):
        if word is not None:
            assert bits == [word >> i & 1 for i in range(cols // 4)], kind
    assert 0 < m["delay"] < PERIOD / 2
    assert (m["drop"] is not None) == (wires == "resistance") and (m["drop"] or 0) < DROP * vdd
