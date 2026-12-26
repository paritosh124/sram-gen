"""Operate the array together with its column and row circuits.

Netlist: everything extracted from one layout with parasitic capacitance, without wire resistance.
"""
from .characterize_array import _pwl
from .characterize_column import CLOSE, OPEN, SLOT, _columns, _results
from .row import predecode_lines
from .verify import run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports


def _deck(t, gds, top: str, workdir, corner, temp, vdd) -> tuple:
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = subcircuit_ports(netlist, top)
    supplies = [port for port in ports if port.startswith(("vdd", "gnd"))]
    lines = ["core", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"', f".temp {temp}",
             "vdd vdd 0 " + str(vdd), *(f"r{net} {net} {net[:3] if net[:3] == 'vdd' else 0} 0.001" for net in supplies),
             f"xcore {' '.join(ports)} {top}"]
    return lines, ports


def _select(rows: int, chosen: list, vdd: float) -> list:
    """Sources for the lines of the predecoder. `chosen` holds (row, start, stop) in ns."""
    low, high = predecode_lines(rows)
    lines = [f"vlow{i} low_{i} 0 {_pwl([(a, z) for row, a, z in chosen if row % low == i], vdd)}" for i in range(low)]
    return lines + [f"vhigh{i} high_{i} 0 {_pwl([(a, z) for row, a, z in chosen if row // low == i], vdd)}"
                    for i in range(high)]


def operate_core(b, t, gds, top: str, rows: int, cols: int, operations: list, sense_ns: float, workdir, corner, temp,
                 vdd) -> list:
    """Run ("write", row, column, bits) and ("read", row, column, None) in turn. Returns what `operate_columns` does.

    Each bitline gets the load of a full column on top of the extracted one, so signals are smaller than in a macro
    with 64 rows.
    """
    workdir = make_dir(workdir)
    lines, _ = _deck(t, gds, top, workdir, corner, temp, vdd)
    drives, measures = _columns([(kind, column, bits) for kind, _, column, bits in operations], cols // 4, sense_ns, vdd)
    lines += [line.replace("LOAD", f"{b.bitline_load_ff}f") for line in drives]
    lines += _select(rows, [(op[1], i * SLOT + OPEN, i * SLOT + CLOSE) for i, op in enumerate(operations)], vdd)
    m = run_sim("\n".join([*lines, *measures, ".end", ""]), workdir)
    return _results(operations, cols // 4, m, vdd)


def wordline_timing(t, gds, top: str, rows: int, cols: int, chosen: list, workdir, corner, temp, vdd) -> list:
    """Select the rows in `chosen` one after the other. For each: (delay from its select line to the wordline, both at half
    the supply, rise time from 10 to 90 %, fall delay), in seconds, and the highest voltage on any other wordline."""
    workdir, period = make_dir(workdir), 4
    lines, _ = _deck(t, gds, top, workdir, corner, temp, vdd)
    lines += ["vpre pre_b 0 0", "vpred pre_d_b 0 0", "vse se 0 0", f"vwe we_b 0 {vdd}"]
    lines += [f"vsel{c} sel_{c} 0 0\nvselb{c} sel_{c}_b 0 {vdd}" for c in range(4)]
    lines += [f"vdin{g} din_{g} 0 0" for g in range(cols // 4)]
    lines += _select(rows, [(row, i * period + 1, i * period + 3) for i, row in enumerate(chosen)], vdd)
    low, _ = predecode_lines(rows)
    for i, row in enumerate(chosen):
        wl, line, start = f"v(wl_{row})", f"v(low_{row % low})", f"td={i * period + 0.5}n"
        half = f"val={vdd / 2}"
        lines += [f".meas tran delay_{i} trig {line} {half} rise=1 {start} targ {wl} {half} rise=1 {start}",
                  f".meas tran rise_{i} trig {wl} val={0.1 * vdd} rise=1 {start} targ {wl} val={0.9 * vdd} rise=1 {start}",
                  f".meas tran fall_{i} trig {line} {half} fall=1 {start} targ {wl} {half} fall=1 {start}"]
        lines += [f".meas tran other_{i}_{r} max v(wl_{r}) from={i * period + 1}n to={i * period + 4}n"
                  for r in range(rows) if r != row]
    m = run_sim("\n".join([*lines, f".tran 10p {len(chosen) * period}n", ".end", ""]), workdir)
    return [(m[f"delay_{i}"], m[f"rise_{i}"], m[f"fall_{i}"], max(m[f"other_{i}_{r}"] for r in range(rows) if r != row))
            for i, row in enumerate(chosen)]
