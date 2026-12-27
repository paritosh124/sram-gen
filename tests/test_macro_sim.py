"""The complete memory at work, from pin to pin."""
import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from sramgen.verify import ToolError
from sramgen.verify.lvs import extract, supply_nodes
from test_macro import TECH, build

PERIOD = 20  # ns, the 50 MHz of the design
# Largest dip that is allowed in the wires of vdd, and in those of gnd, as a part of the supply. As the README asks, the chip feeds all straps.
DROP = 0.05


def widen(operations, words) -> list:
    """The same for words of `words` bits: the two bits of each pattern repeat. Bits that are two apart are then always
    equal, which `full_program` makes up for."""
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
    the same bitlines, one right after the other, so that all outputs rise together."""
    end = 4 * rows
    return [("write", 0, 0b01), ("write", 0, 0b00), ("write", end - 4, 0b11), ("read", 0, None), ("read", end - 4, None)]


def full_program(rows, words) -> list:
    """Every address bit and every bit of the word at least once. Address 0 and those with a single 1 get a word each. An
    address bit without effect makes two of them one, and any two bits of the word differ in one of the words. The first two
    reads switch all outputs together. `dout` has to stay through the write at the end."""
    addresses = [0, *(1 << i for i in range((4 * rows).bit_length() - 1))]
    ones = (1 << words) - 1
    count = [sum((i >> k & 1) << i for i in range(words)) for k in range((words - 1).bit_length())]
    data = [0, ones, *count, *(ones ^ word for word in count)][:len(addresses)]
    return [*(("write", a, word) for a, word in zip(addresses, data)), *(("read", a, None) for a in addresses), ("write", 0, ones)]


def test_what_the_programs_should_show():
    assert expected_reads(program(16)) == [None] * 5 + [0b01, 0b10, 0b10, 0b10, 0b01, 0b01, 0b10, 0b10, 0b01, 0b10]
    assert expected_reads(short_program(16)) == [None] * 3 + [0b00, 0b11]
    assert widen([("write", 3, 0b01), ("write", 2, 0b10), ("read", 3, None)], 8) == [("write", 3, 0x55), ("write", 2, 0xaa), ("read", 3, None)]


def test_the_full_program_notices_every_dead_address_bit_and_every_two_joined_data_bits():
    operations = full_program(64, 32)
    right = expected_reads(operations)
    assert right[9:11] == [0, 0xffffffff]
    for bit in range(8):
        for change in (lambda a: a | 1 << bit, lambda a: a & ~(1 << bit)):
            assert expected_reads([(kind, change(a), word) for kind, a, word in operations]) != right, bit
    reads = right[9:18]
    for a in range(32):
        assert all(any((word >> a ^ word >> b) & 1 for word in reads) for b in range(a))


CORNERS = [("tt", 27, 1.8), ("ss", -40, 1.62), ("fs", 100, 1.62), ("ff", -40, 1.98), ("sf", 100, 1.98)]
SMALL = [(16, 8, *corner) for corner in CORNERS] + [(64, 8, *corner) for corner in CORNERS[:4]]
FULL = [(64, 128, *corner) for corner in CORNERS]
# With wire resistance the full size does not finish in six hours. The memories of 128 columns here have its full width, and those of
# 64 rows in SMALL its full height. The ones with 128 columns take about five hours each and are in no job on GitHub.
WIDE = [(16, 32, *CORNERS[3])] + [(16, 128, *CORNERS[i]) for i in (0, 1, 3)]
CASES = [(point, "capacitance") for point in SMALL + FULL] + [(point, "resistance") for point in SMALL + WIDE]


def test_the_straps_are_fed_and_the_dip_is_measured_beside_every_transistor(tmp_path):
    gds, _, made = build(tmp_path, 16, 8)
    netlist = extract(gds, made.name, TECH, tmp_path / "x", capacitance=True, resistance=True)
    fed, feet = supply_nodes(netlist, made.name, made.supplies, 0.6, TECH.core_device_prefix)
    text = netlist.read_text()
    for net, straps in made.supplies.items():
        assert 0.75 * len(straps) <= len(set(fed[net])) == len(fed[net]) <= len(straps)
        assert all(f" {node} " in text for node in (*fed[net], *feet[net]))
        assert len(feet[net]) > 500


PLACES = """scale 1000 1 500000
rnode "vdd" 0 0 0 900 0
rnode "vdd.t1" 0 0 0 4000 0
rnode "vdd.n1" 0 0 20 200 0
rnode "vdd.n2" 0 0 0 1000 0
rnode "vdd.n3" 0 0 800 2000 0
rnode "vdd.n4" 0 0 1600 -2000 0
rnode "gnd.n1" 0 0 0 3000 0
"""
WIRES = """X0 vdd.t1 in out vdd.t2 pfet w=1
+ l=0.15
X1 a.t1 in vdd vdd core_latch w=1
R0 vdd.t1 vdd.n1 500
R1 vdd.n1 vdd.n2 1
R2 vdd.n2 vdd.n3 1
R3 a.t1 a.n1 5
R4 vdd.n3 vdd.n4 1
"""


def nodes_of(folder, straps, wires=WIRES, places=PLACES):
    (folder / "layout.spice").write_text(wires)
    (folder / "top.res.ext").write_text(places)
    return supply_nodes(folder / "layout.spice", "top", {"vdd": straps}, 0.6, "core_")


def test_a_strap_is_fed_at_its_highest_wire_node_beside_the_array(tmp_path):
    assert nodes_of(tmp_path, [4.0, 0.0]) == ({"vdd": ["vdd.n3", "vdd.n2"]}, {"vdd": ["vdd.n1"]})
    # The strap at 8 has a node below the array only, where no via of the chip can land. It is not fed.
    assert nodes_of(tmp_path, [4.0, 0.0, 0.1, 0.2, 8.0])[0] == {"vdd": ["vdd.n3", "vdd.n2", "vdd.n2", "vdd.n2"]}


@pytest.mark.parametrize("straps,wires,places,problem", [
    ([0.0, 8.0], WIRES, PLACES, "only 1 of 2 straps of vdd"),
    ([4.0], WIRES, PLACES, "pin of vdd is not on a strap"),  # so the coordinates are not what they seem
    ([0.0], WIRES, PLACES.replace("scale", "size"), "no scale"),
    ([0.0], WIRES.replace("X0 vdd.t1", "X0 vdd"), PLACES, "without the resistance of its wire"),
    ([0.0], WIRES.replace("R0 vdd.t1", "R0 b"), PLACES, "vdd.t1"),
])
def test_a_supply_that_cannot_be_measured_is_an_error(straps, wires, places, problem, tmp_path):
    with pytest.raises(ToolError, match=problem):
        nodes_of(tmp_path, straps, wires, places)


@pytest.mark.parametrize("point,wires", CASES, ids=["{}x{}-{}-{}-{}-".format(*point) + wires for point, wires in CASES])
def test_memory_returns_what_was_written(point, wires, tmp_path):
    rows, cols, corner, temp, vdd = point
    gds, _, made = build(tmp_path, rows, cols)
    words = cols // 4
    operations = full_program(rows, words) if (rows, cols) == (64, 128) else widen((short_program if wires == "resistance" else program)(rows), words)
    m = operate_macro(TECH, gds, made, operations, PERIOD, tmp_path / "sim", corner, temp, vdd,
                      resistance=wires == "resistance", limit=5000 if cols == 8 else 21000)
    print(f"macro {made.name} extracted with {wires}, {corner} {temp}C {vdd}V, {PERIOD} ns: clock to output {m['delay']:.2f} ns, "
          f"supply drop {m['drop']}, dout {m['held']}")
    for (kind, *_), bits, word in zip(operations, m["held"], expected_reads(operations)):
        if word is not None:
            assert bits == [word >> i & 1 for i in range(words)], kind
    assert 0 < m["delay"] < PERIOD / 2
    assert (m["drop"] is not None) == (wires == "resistance") and (m["drop"] or 0) < DROP * vdd
