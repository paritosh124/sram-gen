import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sramgen import __main__ as cli
from sramgen.verify.drc import Violation

REPO = Path(__file__).resolve().parents[1]


def sramgen(out, *extra, bitcell=REPO / "tech/sky130_bitcell.yaml"):
    return subprocess.run([sys.executable, "-m", "sramgen", "--tech", str(REPO / "tech/sky130.yaml"),
                           "--bitcell", str(bitcell), "--out", str(out), *extra],
                          capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})


def test_builds_and_checks_an_array(tmp_path):
    run = sramgen(tmp_path / "out")
    print(run.stdout, run.stderr)
    assert run.returncode == 0
    for name in ("array_2x2.gds", "array_2x2.spice", "array_2x2.png", "drc_pdk/drc.xml", "drc_shuttle/drc.xml", "lvs/lvs.txt",
                 "layers.lyp", "waves.png", "sim/waves.raw"):
        assert (tmp_path / "out" / name).stat().st_size > 0
    header = (tmp_path / "out/sim/waves.raw").read_bytes().split(b"Binary:")[0].decode().lower()
    for net in ("wl_0", "wl_1", "bl_0", "br_0", "bl_1", "br_1"):
        assert f"v({net})" in header or f"\t{net}\t" in header, net


def test_simulation_can_be_skipped(tmp_path):
    run = sramgen(tmp_path / "out", "--no-sim")
    print(run.stdout, run.stderr)
    assert run.returncode == 0 and "simulation: skipped" in run.stdout
    assert not (tmp_path / "out/sim").exists()


def test_a_bad_array_fails(tmp_path):
    (tmp_path / "tech").mkdir()
    text = (REPO / "tech/sky130_bitcell.yaml").read_text()
    text = text.replace("root: ", f"root: {REPO}/").replace("lower: 1.58", "lower: 2.2")
    (tmp_path / "tech/cell.yaml").write_text(text)
    run = sramgen(tmp_path / "out", bitcell=tmp_path / "tech/cell.yaml")
    print(run.stdout, run.stderr)
    assert run.returncode == 1 and "NO MATCH" in run.stdout


def test_bad_size_is_explained(tmp_path):
    run = sramgen(tmp_path / "out", "--rows", "3")
    assert run.returncode == 2 and "rows must be a positive multiple of 2" in run.stderr


BAD = Violation("some rule", (0, 0, 1, 1), "array_2x2")


@pytest.mark.parametrize("pdk,shuttle,match,read,status", [
    ([], [], True, [[0]], 0),
    ([BAD], [], True, [[0]], 1),
    ([], [BAD], True, [[0]], 1),
    ([], [], False, [[0]], 1),
    ([], [], True, [[1]], 1),
    ([], [], True, [[None]], 1),
], ids=["all pass", "PDK deck", "shuttle deck", "LVS", "wrong bit", "unclear bit"])
def test_each_check_decides_the_exit_status(pdk, shuttle, match, read, status, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "render", lambda *args: None)
    monkeypatch.setattr(cli, "plot_waves", lambda *args: None)
    monkeypatch.setattr(cli, "run_drc", lambda gds, top, t, out, deck: SimpleNamespace(violations=shuttle if deck else pdk))
    monkeypatch.setattr(cli, "run_lvs", lambda *args: SimpleNamespace(match=match, log="log"))
    monkeypatch.setattr(cli, "march", lambda *args: [("step", [[0]], read, 0.5)])
    assert cli.main(["--tech", str(REPO / "tech/sky130.yaml"), "--bitcell", str(REPO / "tech/sky130_bitcell.yaml"),
                     "--out", str(tmp_path)]) == status
