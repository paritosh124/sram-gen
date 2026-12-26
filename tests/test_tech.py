import re
from pathlib import Path

import pytest

from sramgen.tech import load_tech


def test_sky130():
    t = load_tech(Path("tech/sky130.yaml"))
    assert t.layers["n_well"] == (64, 20) and t.rules["gate_length"] == 0.15
    assert t.corners == ["tt", "ss", "ff", "sf", "fs"]
    assert t.temps == [-40, 27, 100] and t.voltages == [1.62, 1.8, 1.98]


def test_missing_key_is_named(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\n")
    with pytest.raises(ValueError, match="corners"):
        load_tech(p)


def test_unknown_key_is_named(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text(Path("tech/sky130.yaml").read_text() + "\ntypo: 1\n")
    with pytest.raises(ValueError, match="typo"):
        load_tech(p)


def test_wrong_type_is_named(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text(Path("tech/sky130.yaml").read_text().replace("corners: [tt, ss, ff, sf, fs]", "corners: tt"))
    with pytest.raises(ValueError, match="corners"):
        load_tech(p)


def test_broken_yaml_is_explained(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("name: [x\n")
    with pytest.raises(ValueError, match="bad.yaml"):
        load_tech(p)


def test_missing_pdk_root_is_explained(monkeypatch):
    monkeypatch.delenv("PDK_ROOT", raising=False)
    with pytest.raises(ValueError, match="PDK_ROOT"):
        load_tech(Path("tech/sky130.yaml")).pdk_path("x")


def test_no_process_names_in_code():
    files = list(Path("sramgen").rglob("*.py"))
    assert files
    for f in files:
        assert not re.search(r"sky130|met\d|li1|\bpoly\b", f.read_text()), f


@pytest.mark.parametrize("entry", ["[1.0]", "[1.0, 0]", "[1.003, 1]", "[1.0, 1, 0.151]", "1.0", "[1.0, 1, 0.2, 3]"])
def test_a_faulty_size_is_named(entry, tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text(re.sub(r"precharge: \[.*?\]", f"precharge: {entry}", Path("tech/sky130.yaml").read_text()))
    with pytest.raises(ValueError, match="sizes: precharge"):
        load_tech(p)


def test_a_missing_size_is_named():
    from sramgen.column import size
    with pytest.raises(ValueError, match="no size for mux_x"):
        size(load_tech(Path("tech/sky130.yaml")), "mux_x")
