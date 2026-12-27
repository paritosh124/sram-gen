from sramgen.view import main


def test_every_circuit_gets_a_layout_and_a_picture(tmp_path):
    assert main(["--tech", "tech/sky130.yaml", "--bitcell", "tech/sky130_bitcell.yaml", "--flop", "tech/sky130_flop.yaml",
                 "--out", str(tmp_path)]) == 0
    for name in ("columns", "rows", "flops", "row_low", "row_high", "column_decoder", "control", "core"):
        assert (tmp_path / f"layout/{name}.gds").stat().st_size > 0 and (tmp_path / f"layout/{name}.png").stat().st_size > 0
        assert (tmp_path / f"circuit/{name}.spice").stat().st_size > 0
    assert (tmp_path / "layout/layers.lyp").stat().st_size > 0
