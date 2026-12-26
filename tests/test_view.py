from pathlib import Path

import pytest

from sramgen.render import transistors
from sramgen.view import main


def test_transistors_are_read_with_their_number(tmp_path):
    (tmp_path / "a.spice").write_text(".subckt other a\nX0 q q q q some_nfet w=1 l=2\n.ends\n.subckt inv a y vdd gnd\n"
                                      "X0_0 y a gnd gnd some_nfet w=0.65 l=0.15\nX0_1 y a gnd gnd some_nfet w=0.65 l=0.15\n"
                                      "X1_0 y a vdd vdd some_pfet w=1 l=0.15\n.ends\n")
    assert transistors(tmp_path / "a.spice", "inv") == [("n", "y", "a", "gnd", 0.65, 0.15, 2), ("p", "y", "a", "vdd", 1, 0.15, 1)]
    with pytest.raises(ValueError, match="no transistors in nor"):
        transistors(tmp_path / "a.spice", "nor")


def test_every_circuit_gets_a_layout_and_a_picture(tmp_path):
    assert main(["--tech", "tech/sky130.yaml", "--bitcell", "tech/sky130_bitcell.yaml", "--flop", "tech/sky130_flop.yaml",
                 "--out", str(tmp_path)]) == 0
    for name in ("columns", "rows", "flops", "row_low", "row_high", "column_decoder", "control", "core"):
        assert (tmp_path / f"layout/{name}.gds").stat().st_size > 0 and (tmp_path / f"layout/{name}.png").stat().st_size > 0
        assert (tmp_path / f"circuit/{name}.spice").stat().st_size > 0
    for name in ("precharge", "mux", "sense", "hold", "write", "row_nand", "row_drive", "row_low", "column_decoder", "control", "memory"):
        assert (tmp_path / f"circuit/{name}.png").stat().st_size > 0
    assert (tmp_path / "layout/layers.lyp").stat().st_size > 0
