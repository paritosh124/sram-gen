import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from sramgen.bitcell import load_bitcell
from sramgen.netlist import Circuit
from tools.fetch_bitcells import verify

MANIFEST = Path("third_party/bitcells.sha256")
FILES = Path("third_party/bitcells")


def test_bitcell():
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    assert (b.pitch_x, b.pitch_y) == (3.12, 1.975)
    assert b.ports == ["BL0", "BR0", "BL1", "BR1", "WL0", "WL1", "VDD", "GND"]
    assert b.gds.is_file() and b.spice.is_file() and b.lvs_spice.is_file()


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
    for path in (b.sim_netlist(tmp_path), b.lvs_netlist(tmp_path)):
        devices = [line for line in path.read_text().splitlines() if not line.startswith("*")]
        assert not any("special_pfet_pass" in line for line in devices)
        assert any("sky130_fd_pr__special_pfet_latch" in line for line in devices)


def test_lvs_netlist_uses_the_extractor_units(tmp_path):
    """Magic writes widths and lengths as plain micrometres; a `u` suffix would scale them again."""
    b = load_bitcell(Path("tech/sky130_bitcell.yaml"))
    for cell in [b, *b.end_rows]:
        text = b.lvs_netlist(tmp_path, cell).read_text()
        assert not re.search(r"\b[wl]=[\d.]+u\b", text, re.I), cell.name


def test_unused_lvs_correction_raises(tmp_path):
    b = replace(load_bitcell(Path("tech/sky130_bitcell.yaml")), lvs_corrections={"no such text": "x"})
    with pytest.raises(ValueError, match="no such text"):
        b.lvs_netlist(tmp_path)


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
    used = {b.gds, b.spice, b.lvs_spice, *(f for e in b.end_rows for f in (e.gds, e.lvs_spice))}
    pinned = {(FILES / line.split()[1]).resolve() for line in MANIFEST.read_text().splitlines()}
    assert {f.resolve() for f in used} <= pinned


def test_empty_manifest_fails(tmp_path):
    (tmp_path / "none").write_text("")
    with pytest.raises(ValueError, match="empty"):
        verify(FILES, tmp_path / "none")


def test_port_without_a_role_is_named(tmp_path):
    (tmp_path / "tech").mkdir()
    path = tmp_path / "tech/cell.yaml"
    path.write_text(Path("tech/sky130_bitcell.yaml").read_text().replace("power: [VDD]", "power: []"))
    with pytest.raises(ValueError, match="VDD"):
        load_bitcell(path)
