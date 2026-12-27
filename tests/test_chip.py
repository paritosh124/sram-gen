"""The files for a chip, used as a chip would: OpenROAD places and routes a flip-flop at every pin and a power grid, and
the result with the real layouts passes the rule decks."""
import re
from pathlib import Path

import gdstk
import pytest

from sramgen.lef import write_lef
from sramgen.verify import run_antenna, run_drc, run_lvs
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


PORTS = ["clk", "si", "so", "VDD", "VSS"]
VIA4 = dict(layer=71, datatype=44)


def schematic(connections: str, library: str) -> str:
    """What was routed, as a netlist with the circuits in `library`. Cells without a transistor or diode are left out."""
    circuits = {name: (ports.split(), body) for name, ports, body in
                re.findall(r"^\.subckt (\S+) (.*?)\n(.*?)^\.ends", re.sub(r"\n\+", " ", library), re.M | re.S | re.I)}
    cells, nets = {}, {port: port for port in PORTS}
    for line in connections.replace("\\", "").splitlines():
        inst, master, pin, net = line.split()
        cells.setdefault((inst, master), {})[pin] = f"open{len(cells)}{pin}" if net == "-" else nets.setdefault(net, f"n{len(nets)}")
    lines = [f".subckt chip {' '.join(PORTS)}"]
    for i, ((_, master), pins) in enumerate(cells.items()):
        ports, body = circuits[master]
        if re.search(r"^[xmd]", body, re.M | re.I):
            lines.append(f"X{i} {' '.join(pins[port] for port in ports)} {master}")
    return "\n".join([library, *lines, ".ends", ""])


@pytest.mark.parametrize("rows,cols", [(16, 8), (64, 128)], ids=["16x8", "64x128"])
def test_a_chip_around_the_memory_is_clean(rows, cols, tmp_path):
    macro, layout, spice, *_ = exported(tmp_path, rows, cols)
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

    # Every strap of the memory has a via to the grid of the chip: they are one pin in the LEF, but each has to carry its part
    (chip,) = [cell for cell in gdstk.read_gds(tmp_path / "merged.gds").cells if cell.name == "chip"]
    vias = [via.bounding_box() for via in chip.get_polygons(**VIA4)]
    for net in ("vdd", "gnd"):
        for x0, y0, x1, y1 in macro.pins[net]:
            assert any(x0 + 40.02 < a[0] and b[0] < x1 + 40.02 and y0 + 100.3 < a[1] and b[1] < y1 + 100.3 for a, b in vias), (net, x0, y0)

    # The layout, with the wires that the router drew over and beside the memory, is the netlist
    library = TECH.pdk_path(f"{LIBRARY}/spice/sky130_fd_sc_hd.spice").read_text() + "\n" + spice.read_text()
    (tmp_path / "chip.spice").write_text(schematic((tmp_path / "connections.txt").read_text(), library))
    result = run_lvs(tmp_path / "merged.gds", "chip", tmp_path / "chip.spice", TECH, tmp_path / "lvs")
    assert result.match, result.log.read_text()[-3000:]
