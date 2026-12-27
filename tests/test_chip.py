"""The files for a chip, used as a chip would: OpenROAD places and routes a flip-flop at every pin and a power grid, and
the result with the real layouts passes the rule decks."""
import os
from pathlib import Path

import pytest

from sramgen.lef import write_lef
from sramgen.verify import run_antenna, run_drc
from sramgen.verify.common import run_tool
from sramgen.verify.lvs import extract
from test_export import exported
from test_macro import CELL, TECH

LIBRARY = "libs.ref/sky130_fd_sc_hd"
FLOP = "sky130_fd_sc_hd__dfxtp_2"
MERGE = """
import pya
options = pya.LoadLayoutOptions()
c = options.lefdef_config
c.lef_files = ["{library}/techlef/sky130_fd_sc_hd__nom.tlef", "{library}/lef/sky130_fd_sc_hd.lef", "memory.lef"]
c.map_file = "{map}"
c.macro_layout_files = ["{library}/gds/sky130_fd_sc_hd.gds", "chip.gds"]
c.macro_resolution_mode = 2  # the layouts, never the outlines in the LEF
c.read_lef_with_def = False
c.dbu = 0.001
layout = pya.Layout()
layout.read("routed.def", options)
for top in layout.top_cells():
    if top.name != "chip":
        top.prune_cell()
assert layout.cell("{memory}").called_cells()
layout.write("merged.gds")
"""


def netlist(macro) -> str:
    """A shift register feeds the inputs, and each output ends in a flip-flop."""
    bits, words = (4 * macro.rows).bit_length() - 1, macro.words
    bus = lambda name, width: [f"{name}[{i}]" for i in range(width)]
    inputs = ["csb", "web", *bus("a", bits), *bus("din", words)]
    net = lambda pin: f"s[{inputs.index(pin) + 1}]"
    joined = lambda name, width: "{" + ", ".join(net(pin) for pin in reversed(bus(name, width))) + "}"
    return "\n".join([
        "module chip(clk, si, so); input clk, si; output so;", f"wire [{len(inputs)}:0] s; wire [{words - 1}:0] dout, q;",
        *(f"{FLOP} in{i} (.CLK(clk), .D({f's[{i}]' if i else 'si'}), .Q(s[{i + 1}]));" for i in range(len(inputs))),
        *(f"{FLOP} out{i} (.CLK(clk), .D(dout[{i}]), .Q({f'q[{i}]' if i else 'so'}));" for i in range(words)),
        f"{macro.name} memory (.clk(clk), .csb({net('csb')}), .web({net('web')}), .a({joined('a', bits)}), .din({joined('din', words)}), .dout(dout));",
        "endmodule", ""])


@pytest.mark.parametrize("rows,cols", [(16, 8), (64, 128)], ids=["16x8", "64x128"])
def test_a_chip_around_the_memory_is_clean(rows, cols, tmp_path):
    macro, layout, *_ = exported(tmp_path, rows, cols)
    write_lef(TECH, macro, extract(layout, macro.name, TECH, tmp_path / "x").read_text(), tmp_path / "memory.lef")
    (tmp_path / "chip.v").write_text(netlist(macro))
    width, height = macro.size
    script = Path(__file__).with_name("chip.tcl").read_text()
    for key, value in {"LEF": "memory.lef", "MACRO": macro.name, "DIE": f"0 0 {width + 80:.0f} {height + 140:.0f}", "AT": "40.02 100.3"}.items():
        script = script.replace(f"$::env({key})", f"{{{value}}}")
    (tmp_path / "chip.tcl").write_text(script)
    out = run_tool(["openroad", "-exit", "chip.tcl"], tmp_path, timeout=3000)
    assert out.count("are connected.") == 2  # both supplies, down to the straps of the memory
    antennas = (tmp_path / "antenna.rpt").read_text()
    assert "Found 0 net violations" in out and "Found 0 pin violations" in out, antennas[-3000:]
    assert not (tmp_path / "drc.rpt").read_text().strip()

    (tmp_path / "merge.py").write_text(MERGE.format(library=TECH.pdk_path(LIBRARY), map=TECH.pdk_path("libs.tech/klayout/tech/sky130A.map"),
                                                    memory=macro.name))
    run_tool(["klayout", "-b", "-r", "merge.py"], tmp_path)
    for number, deck in enumerate(([], [TECH.shuttle_deck])):
        found = run_drc(tmp_path / "merged.gds", "chip", TECH, tmp_path / f"drc{number}", *deck).violations
        ours = [v for v in found if not CELL.allows(v)]
        print(number, len(found), sorted({(v.rule, v.cell) for v in ours}))
        assert not ours, ours[:5]
    assert run_antenna(tmp_path / "merged.gds", "chip", TECH, tmp_path / "antenna") == []
