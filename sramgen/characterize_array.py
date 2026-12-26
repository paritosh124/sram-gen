"""Operate an extracted array.

Netlist: extracted from the layout with parasitic capacitance, without wire resistance.
"""
from .verify import ToolError, run_sim
from .verify.lvs import extract

SLOT = 10.0  # ns per operation: precharge 0-2, write drivers 2.3-7, wordline 3-6
SENSE = 4.1  # ns into the slot, 1 ns after the wordline is up
BITLINE_CAP_F = 50e-15  # estimate, on top of the extracted capacitance
MIN_SPLIT_V = 0.1
SUPPLIES = {"vdd", "gnd", "vpb", "vnb"}


def _pwl(windows, high=1) -> str:
    """A signal that is 0 except inside each (start, stop) window, in ns."""
    points = ["0 0"]
    for start, stop in windows:
        points += [f"{start:g}n 0", f"{start + 0.1:g}n {high}", f"{stop:g}n {high}", f"{stop + 0.1:g}n 0"]
    return f"pwl({' '.join(points)})"


def _ports(netlist, top: str) -> list:
    text = netlist.read_text().replace("\n+", " ")
    for line in text.splitlines():
        words = line.split()
        if len(words) > 2 and words[0].lower() == ".subckt" and words[1] == top:
            return [w.lower() for w in words[2:]]
    raise ToolError(f"{netlist}: no subcircuit {top}")


def _expect(ports: list, names: set) -> None:
    if set(ports) != names:
        raise ToolError(f"array ports differ from the expected ones: {sorted(set(ports) ^ names)}")


def _header(t, netlist, corner, temp, vdd) -> list:
    return ["array", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"', f".temp {temp}",
            f"vdd vdd 0 {vdd}",  # gnd is node 0 for ngspice
            f"vvpb vpb 0 {vdd}", "vvnb vnb 0 0"]  # the wells at their supplies


def bitline_load(t, gds, top: str, workdir, corner, temp, vdd) -> float:
    """Capacitance in farads of bitline 0 at the supply voltage, with every wordline low."""
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = _ports(netlist, top)
    lines = _header(t, netlist, corner, temp, vdd)
    lines += [f"v{port} {port} 0 {vdd if port.startswith('b') else 0}" for port in ports
              if port not in SUPPLIES | {"bl_0"}]
    # a ramp of 0.1 V in 10 ns: current divided by slope is the capacitance
    lines += [f"vbl_0 bl_0 0 pwl(0 {vdd} 5n {vdd} 15n {vdd - 0.1})", f"xarray {' '.join(ports)} {top}", ".tran 20p 15n",
              ".meas tran rest find i(vbl_0) at=4n", ".meas tran ramp find i(vbl_0) at=10n", ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir)
    return abs(m["ramp"] - m["rest"]) / (0.1 / 10e-9)


def operate(t, gds, top: str, rows: int, cols: int, operations: list, workdir, corner, temp, vdd) -> list:
    """Run ("write", row, {col: bit}) and ("read", row) in order. Returns the bits of each read, None if unclear.

    Columns left out of a write are precharged and then float, like unselected columns behind a column mux.
    """
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = _ports(netlist, top)
    _expect(ports, {*SUPPLIES, *(f"wl_{row}" for row in range(rows)),
                    *(f"{side}_{col}" for side in ("bl", "br") for col in range(cols))})
    starts = [i * SLOT + 1 for i in range(len(operations))]
    lines = _header(t, netlist, corner, temp, vdd) + [".model sw sw(vt=0.5 vh=0.1 ron=200 roff=1g)"]
    for row in range(rows):
        pulses = [(s + 3, s + 6) for s, op in zip(starts, operations) if op[1] == row]
        lines.append(f"vwl{row} wl_{row} 0 {_pwl(pulses, vdd)}")
    measures = []
    for col in range(cols):
        for side in ("bl", "br"):
            node = f"{side}_{col}"
            high, low = [], []
            for i, (s, op) in enumerate(zip(starts, operations)):
                high.append((s, s + 2))
                if op[0] == "read":
                    measures.append(f".meas tran {side}_{i}_{col} find v({node}) at={s + SENSE:g}n")
                elif col in op[2]:
                    (high if op[2][col] == (side == "bl") else low).append((s + 2.3, s + 7))
            lines += [
                f"c{node} {node} 0 {BITLINE_CAP_F}",
                f"vh{node} h{node} 0 {_pwl(high)}",
                f"sh{node} vdd {node} h{node} 0 sw",
                f"vl{node} l{node} 0 {_pwl(low)}",
                f"sl{node} {node} 0 l{node} 0 sw",
            ]
    lines.append(f"xarray {' '.join(ports)} {top}")
    lines += [f".tran 20p {len(operations) * SLOT:g}n", *measures, ".end"]
    measured = run_sim("\n".join(lines) + "\n", workdir)

    def read(i, col):
        split = measured[f"bl_{i}_{col}"] - measured[f"br_{i}_{col}"]
        return None if abs(split) < MIN_SPLIT_V else int(split > 0)

    return [[read(i, col) for col in range(cols)] for i, op in enumerate(operations) if op[0] == "read"]


def march(t, gds, top: str, bits: list, workdir, corner, temp, vdd) -> list:
    """Return (what, expected, read) for each step of a test that starts from an unknown state.

    Writing the complement first means the second write has to overturn a stored value. Reading twice shows a
    read that destroys the data. Writing one column shows whether the unselected columns keep theirs.
    """
    rows, cols = len(bits), len(bits[0])
    inverse = [[1 - bit for bit in row] for row in bits]
    changed = [list(row) for row in bits]
    changed[0][0] = 1 - changed[0][0]
    write = lambda data: [("write", row, dict(enumerate(data[row]))) for row in range(rows)]
    read_all = [("read", row) for row in range(rows)]
    steps = [("complement", inverse), ("overwrite", bits), ("second read", bits), ("one column", changed)]
    operations = [*write(inverse), *read_all, *write(bits), *read_all, *read_all,
                  ("write", 0, {0: changed[0][0]}), *read_all]
    reads = operate(t, gds, top, rows, cols, operations, workdir, corner, temp, vdd)
    return [(what, expected, reads[i * rows:(i + 1) * rows]) for i, (what, expected) in enumerate(steps)]
