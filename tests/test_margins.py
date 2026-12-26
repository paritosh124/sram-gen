from pathlib import Path

import numpy as np
import pytest

from sramgen.bitcell import load_bitcell
from sramgen.margins import FLOOR_V, KINDS, flip_level, required_sigma, simulate, spread, static_noise_margin, worst_margins
from sramgen.tech import load_tech
from sramgen.verify import ToolError
from sramgen.verify.sim import run_control
from limits import CELL_SPREAD, WEAKEST_CELL

TECH = load_tech(Path("tech/sky130.yaml"))
CELL = load_bitcell(Path("tech/sky130_bitcell.yaml"))
ROWS, CELLS = 64, 8192
# Share of memories without a cell that fails, where the owner accepted less than 99 %: see gate 6 of the design
ACCEPTED = {("sf", 100, 1.98): 0.97}
SAMPLES = {"snm": 4000, "write": 200, "read": 200, "leak": 200}


def test_noise_margin_of_ideal_inverters_is_half_the_supply():
    v = np.linspace(0, 1.8, 1801)
    ideal = np.where(v < 0.9, 1.8, 0)
    assert static_noise_margin(v, ideal, ideal) == pytest.approx((0.9, 0.9), abs=0.002)


def test_noise_margin_of_a_lopsided_cell_differs_by_side():
    v = np.linspace(0, 1.8, 1801)
    one, other = static_noise_margin(v, np.where(v < 0.5, 1.8, 0), np.where(v < 0.9, 1.8, 0))
    assert sorted((one, other)) == pytest.approx([0.5, 0.9], abs=0.002)


def test_a_cell_that_cannot_hold_both_values_has_no_margin():
    v = np.linspace(0, 1.8, 1801)
    assert min(static_noise_margin(v, 0 * v, np.where(v < 0.9, 1.8, 0))) < 0.002


def test_required_sigma():
    assert required_sigma(CELLS, 1, 0.99) == pytest.approx(4.71, abs=0.01)
    assert required_sigma(CELLS, 2, 0.99) > required_sigma(CELLS, 1, 0.99)


def test_flip_is_found_between_time_steps():
    level = np.array([1.0, 0.8, 0.6])
    assert flip_level(level, np.array([1.0, 0.5, -0.5])) == pytest.approx(0.7)
    assert flip_level(level, np.array([1.0, 0.9, 0.8])) == -FLOOR_V
    with pytest.raises(ToolError, match="did not hold"):
        flip_level(level, np.array([-1.0, -1.0, -1.0]))


def test_samples_without_spread_raise():
    with pytest.raises(ToolError, match="alike"):
        spread([0.2, 0.2, 0.2])


def test_a_sweep_that_stops_early_raises(tmp_path):
    with pytest.raises(ToolError, match="stops at"):
        run_control("divider\nv1 a 0 0\nr1 a 0 1k", ["dc v1 0 1 0.1", "wrdata out.txt v(a)"], {"out.txt": 2}, tmp_path)


def test_mismatch_and_conditions_reach_the_cell(tmp_path):
    points = [(27, 1.8), (100, 1.8), (27, 1.62)]
    plain = simulate(CELL, TECH, "tt", points, list(KINDS), 2, False, tmp_path / "plain")
    print(plain)
    assert plain[0]["read"][0] > 1e-5 > 1e-9 > plain[0]["leak"][0] > 0
    for kind in KINDS:
        assert np.ptp(plain[0][kind]) < 1e-3 * abs(plain[0][kind].mean()), kind
        # The write margin comes from the same run and hardly depends on temperature
        assert kind == "write" or abs(plain[1][kind][0] / plain[0][kind][0] - 1) > 0.005, f"{kind} ignores the temperature"
        assert abs(plain[2][kind][0] / plain[0][kind][0] - 1) > 0.005, f"{kind} ignores the supply"
    random = simulate(CELL, TECH, "tt", points[:1], list(KINDS), 4, True, tmp_path / "random")[0]
    again = simulate(CELL, TECH, "tt", points[:1], list(KINDS), 4, True, tmp_path / "again")[0]
    for kind in KINDS:
        assert spread(random[kind])[1] > 0
        assert len(set(random[kind])) == len(random[kind]), "samples must differ"
        assert np.array_equal(random[kind], again[kind]), "the samples must be repeatable"


def margins(tmp_path, *kinds) -> dict:
    """At the three corner points where a cell without mismatch is worst: another one may have the wider spread."""
    m = worst_margins(CELL, TECH, {kind: SAMPLES[kind] for kind in kinds}, 3, tmp_path)
    for kind, results in m.items():
        for r in results:
            print(f"bitcell schematic, {SAMPLES[kind]} samples, {kind} at {r.point}: nominal {r.nominal:.4g}, mean "
                  f"{r.mean:.4g}, sigma {r.sigma:.3g}, mean/sigma {r.mean / r.sigma:.2f}")
    return m


def test_noise_margin_holds_for_a_whole_memory(tmp_path):
    results = margins(tmp_path, "snm")["snm"]
    assert ACCEPTED.keys() <= {r.point for r in results}, "an exception that is not tested"
    for r in results:
        assert r.mean > required_sigma(CELLS, 2, ACCEPTED.get(r.point, 0.99)) * r.sigma


def test_writes_and_reads_hold_for_a_whole_memory(tmp_path):
    m = margins(tmp_path, "write", "read", "leak")
    for r in m["write"]:
        assert r.mean > required_sigma(CELLS, 2, 0.99) * r.sigma
    for read, leak in zip(m["read"], m["leak"]):
        weakest = read.mean - required_sigma(CELLS, 1, 0.99) * read.sigma
        # The 63 other cells of a column may all hold the opposite value and pull the other bitline low.
        others = (ROWS - 1) * leak.mean
        print(f"weakest read current at {read.point} {weakest * 1e6:.1f} uA, {weakest / read.mean:.2f} of the mean, "
              f"leakage of {ROWS - 1} cells {others * 1e6:.3f} uA")
        assert weakest > 10 * others
        assert weakest > WEAKEST_CELL * read.mean and read.sigma < CELL_SPREAD * read.mean
