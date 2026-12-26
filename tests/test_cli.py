import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def sramgen(out, *extra, bitcell=REPO / "tech/sky130_bitcell.yaml"):
    return subprocess.run([sys.executable, "-m", "sramgen", "--tech", str(REPO / "tech/sky130.yaml"),
                           "--bitcell", str(bitcell), "--out", str(out), *extra],
                          capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REPO)})


def test_builds_and_checks_an_array(tmp_path):
    run = sramgen(tmp_path / "out")
    print(run.stdout, run.stderr)
    assert run.returncode == 0
    for name in ("array_2x2.gds", "array_2x2.spice", "array_2x2.png", "drc_pdk/drc.xml", "drc_shuttle/drc.xml", "lvs/lvs.txt"):
        assert (tmp_path / "out" / name).stat().st_size > 0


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
