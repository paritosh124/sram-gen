"""Write and read bitcells through the column circuits, and the offset of the sense amplifier."""
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .characterize_array import _pwl
from .verify import run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports
from .verify.sim import run_control

SLOT = 10  # ns for one operation: precharge until 4, then access
OPEN, CLOSE = 4, 8
OUT_LOAD_FF = 10


def _columns(operations: list, groups: int, sense_ns: float, vdd: float) -> tuple:
    """Sources for the column circuits and measurements of ("write", column, bits) and ("read", column, None) in turn."""
    starts = [i * SLOT for i in range(len(operations))]
    lines, measures = [], []

    def drive(net, pulses, inverted=False):
        lines.append(f"v{net} {net}_on 0 {_pwl(sorted(pulses), vdd)}")
        lines.append(f"e{net} {net} 0 vdd {net}_on 1" if inverted else f"e{net} {net} 0 {net}_on 0 1")

    for net in ("pre_b", "pre_d_b"):
        drive(net, [(s + 0.5, s + OPEN - 0.5) for s in starts], inverted=True)
    drive("we_b", [(s + OPEN, s + CLOSE) for s, op in zip(starts, operations) if op[0] == "write"], inverted=True)
    drive("se", [(s + OPEN + sense_ns, s + CLOSE + 1) for s, op in zip(starts, operations) if op[0] == "read"])
    for c in range(4):
        used = [(s + OPEN - 0.2, s + CLOSE) for s, op in zip(starts, operations) if op[1] == c]
        drive(f"sel_{c}", used)
        drive(f"sel_{c}_b", used, inverted=True)
    for g in range(groups):
        drive(f"din_{g}", [(s + 1, s + SLOT - 1) for s, op in zip(starts, operations) if op[0] == "write" and op[2][g]])
        lines.append(f"cout{g} dout_{g} 0 {OUT_LOAD_FF}f")
    for c in range(4 * groups):
        lines += [f"c{side}{c} {side}_{c} 0 LOAD" for side in ("bl", "br")]
    for i, (s, op) in enumerate(zip(starts, operations)):
        at = s + (CLOSE - 0.05 if op[0] == "write" else OPEN + sense_ns)
        for g in range(groups):
            measures += [f".meas tran {side}_{i}_{g} find v({side}_{4 * g + op[1]}) at={at:g}n" for side in ("bl", "br")]
            if op[0] == "read":  # the data stays until the amplifier fires for the next read
                later = [z + OPEN + sense_ns for z, other in zip(starts, operations) if other[0] == "read" and z > s]
                until = min(later, default=len(operations) * SLOT) - 0.1
                measures += [f".meas tran {kind}_{i}_{g} {kind} v(dout_{g}) from={at + 1:g}n to={until:g}n"
                             for kind in ("min", "max")]
    return lines, [f".tran 20p {len(operations) * SLOT}n", *measures]


def _results(operations: list, groups: int, m: dict, vdd: float) -> list:
    """For each write the lower bitline at its end in volts, the worst of all groups; for each read a list with
    (bit or None, bitline difference in volts when the amplifier fires) of every group. The bit is None unless `dout`
    keeps one level from 1 ns after the amplifier fires until it fires again."""
    out = []
    for i, op in enumerate(operations):
        if op[0] == "write":
            out.append(max(min(m[f"bl_{i}_{g}"], m[f"br_{i}_{g}"]) for g in range(groups)))
        else:
            out.append([(1 if m[f"min_{i}_{g}"] > 0.9 * vdd else 0 if m[f"max_{i}_{g}"] < 0.1 * vdd else None,
                         m[f"bl_{i}_{g}"] - m[f"br_{i}_{g}"]) for g in range(groups)])
    return out


def operate_columns(b, t, gds, top: str, operations: list, initial: list, sense_ns: float, workdir, corner, temp, vdd):
    """Run operations on one group and a row of four cells that hold `initial`. See `_columns` and `_results`.

    Netlist: column circuits extracted with capacitance, cells from their schematic, and the full load of a bitline
    added to each. The sense amplifier fires `sense_ns` after the wordline rises.
    """
    workdir = make_dir(workdir)
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = subcircuit_ports(netlist, top)
    drives, measures = _columns(operations, 1, sense_ns, vdd)
    lines = ["columns", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"',
             f'.include "{b.sim_netlist(workdir)}"', f".temp {temp}", f"vdd vdd 0 {vdd}",
             f"vwl wl 0 {_pwl([(i * SLOT + OPEN, i * SLOT + CLOSE) for i in range(len(operations))], vdd)}",
             *(line.replace("LOAD", f"{b.bitline_load_ff}f") for line in drives)]
    start_values = []
    for c in range(4):
        nets = {"power": "vdd", "well_power": "vdd", "ground": "0", "well_ground": "0", "wordline": "wl",
                "bitline": f"bl_{c}", "bitline_bar": f"br_{c}"}
        lines.append(f"xcell{c} {' '.join(nets[b.roles[port]] for port in b.ports)} {b.name}")
        for node, value in zip(b.storage, (initial[c], 1 - initial[c])):
            start_values.append(f"v(xcell{c}.{node})={vdd * value}")
    lines += [f"xcolumns {' '.join(ports)} {top}", ".ic " + " ".join(start_values), *measures, ".end"]
    return _results(operations, 1, run_sim("\n".join(lines) + "\n", workdir), vdd)


def sense_offsets(t, circuit, corner, temp, vdd, samples: int, workdir, jobs: int = 4, limit=0.06, step=0.005):
    """Input difference in volts at which each of `samples` sense amplifiers changes its mind, with random mismatch.

    Netlist: `circuit`, a file with the schematic `sense`. One data line stays at the supply, as in a read.
    """
    inputs = np.arange(-limit, limit + step / 2, step)
    period = 4  # ns: the latch follows for 2, decides for 1.5

    def run(job):
        count = len(range(job, samples, jobs))
        lines = ["sense offset", f".option seed={job + 1}", f'.lib "{t.pdk_path(t.model_lib)}" {t.mismatch.format(corner=corner)}',
                 f'.include "{circuit}"', f".temp {temp}", f"vdd vdd 0 {vdd}",
                 f"vse se 0 {_pwl([(i * period + 2, i * period + 3.5) for i in range(len(inputs))], vdd)}"]
        for net, level in (("dbl", np.minimum(inputs, 0)), ("dbr", -np.maximum(inputs, 0))):
            points = [f"{at:g}n {vdd + v:g}" for i, v in enumerate(level) for at in (i * period + 0.01, (i + 1) * period)]
            lines.append(f"v{net} {net} 0 pwl({' '.join(points)})")
        lines += [f"xs{i} vdd se dbl dbr out{i} outb{i} vdd 0 sense" for i in range(count)]
        end = len(inputs) * period * 1e-9
        table = run_control("\n".join(lines), [f"tran 50p {end}", "wrdata out.txt " + " ".join(f"v(out{i})" for i in range(count))],
                            {"out.txt": end}, workdir / str(job))["out.txt"]
        at = (np.arange(len(inputs)) * period + 3.4) * 1e-9
        return [inputs[0] + step * ((np.interp(at, table[:, 0], out) < vdd / 2).sum() - 0.5) for out in table[:, 1:].T]

    with ThreadPoolExecutor(jobs) as pool:
        return np.array([offset for part in pool.map(run, range(jobs)) for offset in part])
