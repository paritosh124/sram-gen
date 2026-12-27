"""The schematics are drawn for xschem. xschem writes a netlist from them, and Netgen compares it with the one they were drawn from."""
import re
import shutil
from pathlib import Path

import pytest

from sramgen.deliver import deliver
from sramgen.schematic import Sheet, bus, draw, gates_of, load_drawings, main, netlist_of, picture, read_netlist, vector
from sramgen.verify import ToolError
from sramgen.verify.lvs import compare
from test_macro import CELL, FLOP, TECH


def test_nets_with_numbers_become_a_bus():
    assert bus(["wl_0", "wl_1", "wl_2"]) == "wl_[0..2]"
    assert bus(["a[2]", "a[3]"]) == "a[2:3]"
    assert bus(["held_a5", "held_a6"]) == "held_a[5..6]"
    assert bus(["bl_0", "bl_4", "bl_8"]) == "bl_[0..8..4]"
    assert bus(["rwl", "rwl", "gnd"]) == "2*rwl,gnd"
    assert bus(["sel_0_b", "sel_1_b"]) == "sel_[0..1]_b"
    assert bus(["clk"]) == "clk"


def test_equal_instances_become_one():
    items = [(f"x3_{i}", [f"bl_{i}", "wl_3", "vdd"], "cell", {}) for i in range(4)]
    assert vector(items) == ("x3_[0..3]", ["bl_[0..3]", "wl_3", "vdd"])


def test_a_gate_is_found_in_its_transistors(tmp_path):
    text = """.subckt two a b y vdd gnd
X0 n_s0 a gnd gnd nfet w=2 l=0.15
X1 n a vdd vdd pfet w=1 l=0.15
X2 n b n_s0 gnd nfet w=2 l=0.15
X3 n b vdd vdd pfet w=1 l=0.15
X4_0 y n gnd gnd nfet w=1 l=0.15
X4_1 y n gnd gnd nfet w=1 l=0.15
X5_0 y n vdd vdd pfet w=1 l=0.15
X5_1 y n vdd vdd pfet w=1 l=0.15
.ends
"""
    (tmp_path / "two.spice").write_text(text)
    found = gates_of(read_netlist(tmp_path / "two.spice")["two"])
    assert [(g.inputs, g.output, g.number) for g in found] == [(("a", "b"), "n", 1), (("n",), "y", 2)]
    (tmp_path / "two.spice").write_text(text.replace("X2 n b n_s0", "X2 n a n_s0"))
    with pytest.raises(ValueError, match="two: n is not a NAND"):
        gates_of(read_netlist(tmp_path / "two.spice")["two"])


def test_a_net_with_one_pin_is_an_error():
    sheet = Sheet("open")
    sheet.pin("a", (0, 0), (1, 0))
    with pytest.raises(ValueError, match="open: nothing to join a to"):
        sheet.join()


@pytest.fixture(scope="module", params=[(16, 8), (64, 128)], ids=["16x8", "64x128"])
def drawn(request, tmp_path_factory):
    folder = tmp_path_factory.mktemp("drawn")
    names = deliver(TECH, CELL, FLOP, *request.param, None, folder)
    spice = folder / next(name for name in names if name.endswith(".spice"))
    return spice, draw(spice, spice.stem, folder / "xschem", load_drawings(Path("tech/sky130_schematic.yaml")))


def test_xschem_writes_the_netlist_that_was_drawn(drawn, tmp_path):
    spice, sheet = drawn
    found = netlist_of(sheet, tmp_path)
    assert compare(found, spice, spice.stem, TECH, tmp_path / "same").match
    # The same for every circuit alone. In the whole memory Netgen could take two equal parts for each other
    for name in read_netlist(spice):
        if name != spice.stem and name in found.read_text():
            assert compare(found, spice, name, TECH, tmp_path / name).match, name


def test_netgen_notices_one_wrong_wire(drawn, tmp_path):
    spice, sheet = drawn
    text = netlist_of(sheet, tmp_path).read_text()
    wrong = tmp_path / "wrong.spice"
    changed = re.sub(r"(?m)^(xcontrol \S+ )(\S+) (\S+)", r"\1\3 \2", text)
    assert changed != text
    wrong.write_text(changed)
    assert not compare(wrong, spice, spice.stem, TECH, tmp_path / "lvs").match


def test_every_circuit_of_the_netlist_has_a_sheet(drawn):
    spice, sheet = drawn
    circuits = {name for name in read_netlist(spice) if "_core_" not in name}  # the core is drawn opened
    assert circuits <= {path.stem for path in sheet.parent.glob("*.sch")}
    for path in sheet.parent.glob("*.sch"):
        for symbol in re.findall(r"(?m)^C \{(.*?)\}", path.read_text()):
            assert symbol.startswith("devices/") or (sheet.parent / symbol).exists(), (path.name, symbol)


def test_every_sheet_has_a_picture(drawn, tmp_path):
    _, sheet = drawn
    for path in (sheet, *sheet.parent.glob("*_[chm]*.sch")):  # some blocks and cells
        assert picture(path, tmp_path).stat().st_size > 5000


def test_a_missing_symbol_is_an_error(drawn, tmp_path):
    _, sheet = drawn
    copy = tmp_path / "copy"
    shutil.copytree(sheet.parent, copy)
    (copy / f"{sheet.stem}_control.sym").unlink()
    with pytest.raises(ToolError):
        netlist_of(copy / sheet.name, tmp_path / "out")


def test_the_command_reports_a_netlist_it_cannot_draw(tmp_path, capsys):
    (tmp_path / "a.spice").write_text(".subckt a b\nR0 b 0 1k\n.ends\n")
    assert main([str(tmp_path / "a.spice"), "--cells", "tech/sky130_schematic.yaml", "--out", str(tmp_path / "out")]) == 2
    assert "cannot draw R0 b 0 1k" in capsys.readouterr().err
