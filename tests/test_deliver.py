"""The files in macros/ are what the generator writes, and timing tools read them."""
import json
from pathlib import Path

import pytest

from sramgen.deliver import deliver, main
from sramgen.verify.common import run_tool
from test_macro import CELL, FLOP, TECH

MACRO = Path(__file__).parent.parent / "macros/sram_256x32"
POINTS = sorted(path.stem for path in (MACRO / "measured").glob("*C_*.json"))


def test_the_committed_files_are_up_to_date(tmp_path):
    names = deliver(TECH, CELL, FLOP, 64, 128, MACRO / "measured", tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(names) and len(names) == 9
    kept = {name for name in names if not name.endswith((".gds", ".spice"))}  # these two hold cells of the foundry
    assert {path.name for path in MACRO.iterdir() if path.is_file()} == kept
    for name in kept:
        assert (tmp_path / name).read_text() == (MACRO / name).read_text(), name


def test_there_are_five_corners():
    assert len(POINTS) == 5


def timing(point, period: float, folder: Path) -> str:
    """What OpenROAD says about a chip that has only the memory: the slack, then everything that is violated."""
    folder.mkdir()
    path = MACRO / f"sram_256x32_{point}.lib"
    ports = "clk, csb, web, a, din, dout"
    (folder / "chip.v").write_text(f"module chip({ports}); input clk, csb, web; input [7:0] a; input [31:0] din; output [31:0] dout;\n"
                                     f"sram_256x32 memory ({', '.join(f'.{p}({p})' for p in ports.split(', '))});\nendmodule\n")
    techlef = TECH.pdk_path("libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef")
    (folder / "run.tcl").write_text(f"""read_lef {{{techlef}}}
read_lef {{{MACRO / 'sram_256x32.lef'}}}
read_liberty {{{path}}}
read_verilog chip.v
link_design chip
create_clock -name clk -period {period} [get_ports clk]
set_input_delay {period / 4} -clock clk [all_inputs -no_clocks]
set_output_delay {period / 4} -clock clk [all_outputs]
set_input_transition 0.25 [all_inputs]
set_load 0.03 [all_outputs]
puts "slack [format %.3f [worst_slack -max]]"
report_check_types -violators
puts "end"
exit
""")
    out = run_tool(["openroad", "-exit", "run.tcl"], folder)
    assert "ERROR" not in out and "LEF master sram_256x32 has no liberty cell" not in out, out
    assert "WARNING STA" not in out and "WARNING ORD" not in out, out
    return out.split("slack ")[1].split("end")[0]


@pytest.mark.parametrize("point", POINTS)
def test_tools_read_the_files_together(point, tmp_path):
    """A netlist with the memory links, every pin of the LEF is one of the Liberty file, and all limits hold at 50 MHz. With a
    clock that is too fast the same tool finds paths, both clock phases and the period violated."""
    good, bad = (timing(point, period, tmp_path / str(period)) for period in (20, 2))
    assert float(good.split()[0]) > 5 and "No paths found." in good and "VIOLATED" not in good, good
    assert float(bad.split()[0]) < 0 and "No paths found." not in bad and bad.count("VIOLATED") >= 3, bad


def test_a_folder_of_the_user_stays(tmp_path):
    kept = tmp_path / "work" / "notes.txt"
    kept.parent.mkdir()
    kept.write_text("mine")
    names = deliver(TECH, CELL, FLOP, 16, 8, None, tmp_path)
    assert len(names) == 4 and sorted(path.name for path in tmp_path.iterdir()) == sorted([*names, "work"])
    assert kept.read_text() == "mine"


def test_measurements_of_another_memory_are_refused(tmp_path, capsys):
    folder = tmp_path / "measured"
    folder.mkdir()
    (folder / "wires.json").write_text((MACRO / "measured/wires.json").read_text())
    point = "tt_027C_1v80.json"
    m = json.loads((MACRO / "measured" / point).read_text())
    (folder / point).write_text(json.dumps({**m, "macro": "sram_64x2"}))
    files = [f"--{name}={Path(__file__).parent.parent / 'tech' / file}" for name, file in
             (("tech", "sky130.yaml"), ("bitcell", "sky130_bitcell.yaml"), ("flop", "sky130_flop.yaml"))]
    # As sram_64x2 the memory is right and the name of the file too, so only the size can tell
    assert main([*files, "--rows=16", "--cols=16", f"--measured={folder}", f"--out={tmp_path / 'out'}"]) == 2
    assert "is about sram_64x2 at tt_027C_1v80" in capsys.readouterr().err
