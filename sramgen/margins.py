"""Margins of the bitcell, with random differences between its transistors.

Netlist: the foundry cell schematic. Bitlines are ideal sources, so these are properties of the cell alone.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import product
from statistics import NormalDist

import numpy as np

from .verify.common import ToolError, make_dir
from .verify.sim import run_control

KINDS = {"snm": "read noise margin", "write": "write margin", "read": "read current", "leak": "bitline leakage"}
FLOOR_V = 0.3  # the bitline goes this far below ground, so that a failed write still has a number
SETTLE, RAMP = 20e-9, 1e-6  # seconds; the ramp is slow, so that the cell follows it


def static_noise_margin(v, right, left) -> tuple:
    """Side of the largest square in each opening of the butterfly curve, in volts.

    `right` is the complement node while the true node is forced to `v`, `left` the reverse.
    """
    def turned(x, y):  # along the diagonal between the two stable points, and across it
        order = np.argsort(x - y)
        return (x - y)[order], (x + y)[order]

    (u1, w1), (u2, w2) = turned(v, right), turned(left, v)
    u = np.linspace(max(u1[0], u2[0]), min(u1[-1], u2[-1]), 2001)
    gap = np.interp(u, u1, w1) - np.interp(u, u2, w2)
    return gap.max() / 2, -gap.min() / 2


def flip_level(level, ahead) -> float:
    """`level` where `ahead` first falls through zero, between the time steps; the floor if it never does."""
    below = np.flatnonzero(ahead < 0)
    if not len(below):
        return -FLOOR_V
    i = below[0]
    if i == 0:
        raise ToolError("the cell did not hold its value before the write")
    return float(level[i - 1] + (level[i] - level[i - 1]) * ahead[i - 1] / (ahead[i - 1] - ahead[i]))


def required_sigma(cells: int, ways: int, good: float) -> float:
    """How many standard deviations each of `ways` margins of a cell needs so that a share `good` of all memories with
    this many cells has no failing one, if the margins are Gaussian."""
    return NormalDist().inv_cdf(1 - (1 - good) / (cells * ways))


def simulate(b, t, corner: str, points: list, kinds: list, samples: int, mismatch: bool, workdir, seed: int = 1) -> list:
    """For each (temperature, supply) in `points`, a dict with an array for each of `kinds`.

    snm: noise margin of a read, two per cell, V. write: highest bitline voltage that still writes, V.
    read: current into a cell that holds 0, A. leak: the same with the wordline low, A.
    """
    workdir = make_dir(workdir)
    true, complement = b.storage
    section = t.mismatch.format(corner=corner) if mismatch else corner
    lines = ["bitcell margins", f".option seed={seed}", f'.lib "{t.pdk_path(t.model_lib)}" {section}',
             f'.include "{b.sim_netlist(workdir)}"',
             "vdd vdd 0 1", "vs s 0 0", f"vramp ramp 0 pwl(0 0 {SETTLE} 0 {SETTLE + RAMP} 1)",
             f"bfall fall 0 v=v(vdd)-v(ramp)*(v(vdd)+{FLOOR_V})"]
    high, forced, stored = max(v for _, v in points), [], []

    def cell(name, bitline="vdd", wordline="vdd"):
        nets = {"power": "vdd", "well_power": "vdd", "ground": "0", "well_ground": "0",
                "wordline": wordline, "bitline": bitline, "bitline_bar": "vdd"}
        lines.append(f"x{name} {' '.join(nets[b.roles[port]] for port in b.ports)} {b.name}")

    for i in range(samples):
        if "snm" in kinds:
            # Each half of a cell has transistors of its own, so two cells with one node forced make one butterfly.
            for side, node, other in (("a", true, complement), ("b", complement, true)):
                cell(f"{side}{i}")
                lines.append(f"e{side}{i} x{side}{i}.{node} 0 s 0 1")
                forced.append(f"v(x{side}{i}.{other})")
        if "leak" in kinds:
            lines += [f"vleak{i} vdd leak{i} 0", f"vq{i} xleak{i}.{true} 0 0", f"vqb{i} xleak{i}.{complement} vdd 0"]
            cell(f"leak{i}", f"leak{i}", "0")
            forced.append(f"i(vleak{i})")
        for kind in ("write", "read"):
            if kind in kinds:
                name = f"{kind}{i}"
                bit = kind == "write"
                lines.append(f"v{name} {'fall' if bit else 'vdd'} {name} 0")  # its current is what the cell draws
                cell(name, name)
                lines.append(f".ic v(x{name}.{true})={high * bit} v(x{name}.{complement})={high * (not bit)}")
                stored += [f"v(x{name}.{true})", f"v(x{name}.{complement})"] if bit else [f"i(v{name})"]
    commands, files = [], {}
    for k, (temp, vdd) in enumerate(points):
        commands += [f"option temp={temp}", f"alter vdd={vdd}"]
        if forced:
            commands += [f"dc vs 0 {vdd} {vdd / 120:.6g}", f"wrdata dc{k}.txt {' '.join(forced)}"]
            files[f"dc{k}.txt"] = vdd * 0.99
        if stored:
            commands += [f"tran 2n {SETTLE + RAMP} uic", f"wrdata tran{k}.txt v(fall) {' '.join(stored)}"]
            files[f"tran{k}.txt"] = SETTLE + RAMP
    tables = run_control("\n".join(lines), commands, files, workdir)

    results = []
    for k in range(len(points)):
        result = {}
        if forced:
            table = tables[f"dc{k}.txt"]
            sweep, columns = table[:, 0], iter(table[:, 1:].T)
            values = {kind: [] for kind in ("snm", "leak") if kind in kinds}
            for _ in range(samples):
                if "snm" in values:
                    values["snm"] += static_noise_margin(sweep, next(columns), next(columns))
                if "leak" in values:
                    values["leak"].append(next(columns)[0])
            result |= {kind: np.array(value) for kind, value in values.items()}
        if stored:
            table = tables[f"tran{k}.txt"]
            time, fall, columns = table[:, 0], table[:, 1], iter(table[:, 2:].T)
            values = {kind: [] for kind in ("write", "read") if kind in kinds}
            for _ in range(samples):
                for kind in values:
                    if kind == "write":
                        ahead = next(columns) - next(columns)
                        values[kind].append(flip_level(fall, ahead))
                    else:
                        values[kind].append(np.interp(0.9 * SETTLE, time, next(columns)))
            result |= {kind: np.array(value) for kind, value in values.items()}
        results.append(result)
    return results


@dataclass(frozen=True)
class Margin:
    point: tuple  # corner, temperature, supply
    nominal: float
    mean: float
    sigma: float


def spread(values) -> tuple:
    """Mean and standard deviation. Samples that are all alike mean that no mismatch was simulated."""
    mean, sigma = float(np.mean(values)), float(np.std(values, ddof=1))
    if not sigma > 1e-6 * abs(mean):
        raise ToolError("the samples are all alike: the models have no mismatch in this section")
    return mean, sigma


def worst_margins(b, t, samples: dict, count: int, workdir, jobs: int = 4) -> dict:
    """For each kind in `samples`, the spread of `samples[kind]` cells at each of the `count` corner points where a cell
    without mismatch is worst, the worst first. For `leak`, those are the points where the read current is lowest."""
    points = list(product(t.temps, t.voltages))
    batch = 1000  # cells in one simulation
    with ThreadPoolExecutor(jobs) as pool:
        sweep = dict(zip(t.corners, pool.map(
            lambda corner: simulate(b, t, corner, points, list(KINDS), 1, False, workdir / corner), t.corners)))
        value = {(corner, *point): {kind: v.max() if kind == "leak" else v.min() for kind, v in result.items()}
                 for corner in t.corners for point, result in zip(points, sweep[corner])}
        # What matters about leakage is how it compares with a slow cell at the same point
        worst = {kind: sorted(value, key=lambda p: value[p]["read" if kind == "leak" else kind])[:count] for kind in samples}

        def sample(run):
            kind, (corner, temp, vdd), start = run
            return simulate(b, t, corner, [(temp, vdd)], [kind], min(batch, samples[kind] - start), True,
                            workdir / f"mc_{kind}_{corner}_{temp}_{vdd}_{start}", seed=start + 1)[0][kind]

        runs = [(kind, point, start) for kind in samples for point in worst[kind] for start in range(0, samples[kind], batch)]
        drawn = {}
        for (kind, point, _), values in zip(runs, pool.map(sample, runs)):
            drawn.setdefault((kind, point), []).extend(values)
    return {kind: [Margin(point, float(value[point][kind]), *spread(drawn[kind, point])) for point in worst[kind]]
            for kind in samples}
