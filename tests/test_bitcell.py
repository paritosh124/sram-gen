import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from sramgen.bitcell import Axis, load_bitcell
from sramgen.interface import net_name
from sramgen.netlist import Circuit
from sramgen.verify.drc import Violation
from tools.fetch import verify

MANIFEST = Path("third_party/bitcells.sha256")
FILES = Path("third_party/bitcells")


def test_bitcell():
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    assert b.ports == ["BL", "BR", "VGND", "VPWR", "VPB", "VNB", "WL"]
    assert (b.columns.sizes["even"], b.rows.sizes["lower"]) == (1.2, 1.58)


def test_no_cell_is_refused_by_the_shuttle_precheck():
    """ChipFoundry's precheck rejects a sky130 layout holding any cell named like an OpenRAM cell."""
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    assert not [c.name for c in b.cells.values() if "openram" in c.name.lower() or c.name.startswith("sky130_sram_")]


def test_unaltered_files_pass():
    verify(FILES, MANIFEST)


def test_hash_mismatch_fails(tmp_path):
    copy = tmp_path / "bitcells"
    shutil.copytree(FILES, copy, ignore=shutil.ignore_patterns(".git"))
    name = MANIFEST.read_text().split()[1]
    (copy / name).write_bytes(b"altered")
    with pytest.raises(ValueError, match=Path(name).name):
        verify(copy, MANIFEST)


@pytest.fixture
def two_pin(tmp_path):
    p = tmp_path / "bit.spice"
    p.write_text(".subckt bit p q\nR0 p q 1\n.ends\n")
    return p


def test_circuit_rejects_wrong_pin_count(two_pin):
    c = Circuit("t", ["a"])
    c.use(two_pin)
    with pytest.raises(ValueError, match="2"):
        c.add("x0", cell="bit", nets=["a"])


def test_circuit_rejects_unknown_cell():
    with pytest.raises(ValueError, match="bit"):
        Circuit("t", ["a"]).add("x0", cell="bit", nets=["a"])


def test_circuit_writes_self_contained_netlist(two_pin, tmp_path):
    c = Circuit("top", ["a", "b"])
    c.use(two_pin)
    c.add("x0", cell="bit", nets=["a", "b"])
    c.write_spice(tmp_path / "top.spice")
    text = (tmp_path / "top.spice").read_text()
    assert ".subckt bit p q" in text and ".subckt top a b" in text
    assert "x0 a b bit" in text


def test_netlists_replace_broken_model_alias(tmp_path):
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    for path in (b.sim_netlist(tmp_path), b.lvs_netlist(tmp_path, b.cells["opt1"])):
        devices = [line for line in path.read_text().splitlines() if not line.startswith("*")]
        assert not any("special_pfet_pass" in line for line in devices)
        assert any("sky130_fd_pr__special_pfet_latch" in line for line in devices)


def test_lvs_netlist_uses_the_extractor_units(tmp_path):
    """Magic writes widths and lengths as plain micrometres; a `u` suffix would scale them again."""
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    for cell in (c for c in b.cells.values() if c.netlist):
        text = b.lvs_netlist(tmp_path, cell).read_text()
        assert not re.search(r"\b[wl]=[\d.]+u\b", text, re.I), cell.name


def test_unused_lvs_correction_raises(tmp_path):
    b = replace(load_bitcell(Path("tech/sky130_bitcell.yaml")), lvs_corrections={"no such text": "x"})
    with pytest.raises(ValueError, match="no such text"):
        b.lvs_netlist(tmp_path, b.cells["opt1"])


def test_circuit_keeps_nested_cells_and_continued_headers(tmp_path):
    source = tmp_path / "lib.spice"
    source.write_text(".subckt leaf a\n+ b c\nr0 a b 1\n.ends\n"
                      ".subckt mid p q\nx0 p q p leaf\n.ends\n.subckt unused z\n.ends\n")
    c = Circuit("top", ["a", "b"])
    c.use(source)
    c.add("x0", cell="mid", nets=["a", "b"])
    c.add("x1", cell="leaf", nets=["a", "b", "a"])
    c.write_spice(tmp_path / "top.spice")
    text = (tmp_path / "top.spice").read_text()
    assert text.count(".subckt leaf") == 1 and ".subckt mid" in text and "unused" not in text


def test_every_cell_file_has_a_pinned_hash():
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    used = {b.spice, *(f for c in b.cells.values() for f in (c.gds, c.netlist) if f)}
    pinned = {(FILES / line.split()[1]).resolve() for line in MANIFEST.read_text().splitlines()}
    assert {f.resolve() for f in used} <= pinned


def test_empty_manifest_fails(tmp_path):
    (tmp_path / "none").write_text("")
    with pytest.raises(ValueError, match="empty"):
        verify(FILES, tmp_path / "none")


def test_port_without_a_role_is_named(tmp_path):
    (tmp_path / "tech").mkdir()
    path = tmp_path / "tech/cell.yaml"
    path.write_text(Path("tech/sky130_bitcell.yaml").read_text().replace("  VPB: well_power\n", ""))
    with pytest.raises(ValueError, match="VPB"):
        load_bitcell(path)


@pytest.mark.parametrize("old,new,message", [
    ("wlstrapa R0", "nosuch R0", "nosuch"),
    ("wlstrapa R0", "wlstrapa R45", "R45"),
    ("  bottom: [", "  nowhere: [", "nowhere|bottom"),
    ("bit_cells: [opt1a, opt1]", "bit_cells: []", "bit_cells"),
    ("    gds: sram_sp_wlstrap/sky130_fd_bd_sram__sram_sp_wlstrap.gds\n", "", "wlstrap.*gds"),
    ("bitline_load_ff: 50", "bitline_load_ff: much", "bitline_load_ff"),
])
def test_bad_data_is_named(old, new, message, tmp_path):
    (tmp_path / "tech").mkdir()
    path = tmp_path / "tech/cell.yaml"
    text = Path("tech/sky130_bitcell.yaml").read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    with pytest.raises(ValueError, match=message):
        load_bitcell(path)


def test_a_bit_name_used_twice_is_named(tmp_path):
    """Asking for 2 columns would otherwise place 4."""
    (tmp_path / "tech").mkdir()
    path = tmp_path / "tech/cell.yaml"
    data = yaml.safe_load(Path("tech/sky130_bitcell.yaml").read_text())
    data["columns"].update(repeat=["even", "p_tap", "even"], bits=["even"])
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="columns.*only once"):
        load_bitcell(path)


def test_a_wordline_outside_the_bit_rows_is_an_error():
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    with pytest.raises(ValueError, match="WL"):
        net_name(b, "WL", None, 0)


def test_exceptions_hold_only_inside_the_foundry_cells():
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    rule, cell = next(iter(b.drc_exceptions)), b.cells["opt1"].name
    assert b.allows(Violation(rule, (0, 0, 1, 1), cell))
    assert not b.allows(Violation(rule, (0, 0, 1, 1), "array_2x2"))
    assert not b.allows(Violation("other", (0, 0, 1, 1), cell))


def test_axis_places_edges_repeats_and_gaps():
    axis = Axis(sizes={"l": 1.0, "a": 2.0, "s": 0.5, "b": 2.0, "g": 0.25, "r": 1.0}, first=["l"],
                repeat=["a", "s", "b"], between=["g"], last=["r"], bits=["a", "b"])
    assert axis.sequence("cols", 4) == [("l", 0, None), ("a", 1, 0), ("s", 3, None), ("b", 3.5, 1), ("g", 5.5, None),
                                        ("a", 5.75, 2), ("s", 7.75, None), ("b", 8.25, 3), ("r", 10.25, None)]
    assert axis.length("cols", 4) == 11.25
    with pytest.raises(ValueError, match="cols"):
        axis.sequence("cols", 3)
