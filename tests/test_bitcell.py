import re
import shutil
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
