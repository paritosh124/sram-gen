import re
from pathlib import Path

import pytest

from sramgen.tech import load_tech


def test_sky130():
    t = load_tech(Path("tech/sky130.yaml"))
    assert t.layers["diff"] == (65, 20) and t.layers["poly"] == (66, 20)
    assert t.layers["li1"] == (67, 20) and t.layers["met1"] == (68, 20)
    assert t.layers["met2"] == (69, 20) and t.layers["nwell"] == (64, 20)
    assert t.rules["poly.width"] == 0.15 and t.rules["li1.width"] == 0.17
    assert t.rules["met1.width"] == 0.14 and t.rules["met1.space"] == 0.14
    assert t.corners == ["tt", "ss", "ff", "sf", "fs"]
    assert t.temps == [-40, 27, 100] and t.voltages == [1.62, 1.8, 1.98]


def test_missing_key_is_named(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("name: x\n")
    with pytest.raises(ValueError, match="layers"):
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


def test_no_process_names_in_code():
    files = list(Path("sramgen").rglob("*.py"))
    assert files
    for f in files:
        assert not re.search(r"sky130|met\d|li1|\bpoly\b", f.read_text()), f
