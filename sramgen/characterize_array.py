"""Write and read every bit of an extracted array through port 0."""
from .verify import ToolError, run_sim
from .verify.lvs import extract

SLOT = 10.0  # ns per operation
BITLINE_CAP_F = 50e-15  # estimate, on top of the extracted capacitance
MIN_SPLIT_V = 0.2


def _pwl(windows, high=1) -> str:
    """A signal that is 0 except inside each (start, stop) window, in ns."""
    points = ["0 0"]
    for start, stop in windows:
        points += [f"{start}n 0", f"{start + 0.1}n {high}", f"{stop}n {high}", f"{stop + 0.1}n 0"]
    return f"pwl({' '.join(points)})"


def _ports(netlist, top: str) -> list:
    text = netlist.read_text().replace("\n+", " ")
    for line in text.splitlines():
        words = line.split()
        if len(words) > 2 and words[0].lower() == ".subckt" and words[1] == top:
            return [w.lower() for w in words[2:]]
    raise ToolError(f"{netlist}: no subcircuit {top}")


def write_then_read(b, t, gds, top: str, bits: list, workdir, corner="tt", temp=27, vdd=1.8) -> list:
    """Write `bits[row][col]`, read it back, and return what was read."""
    rows, cols = len(bits), len(bits[0])
    netlist = extract(gds, top, t, workdir, capacitance=True)
    start = lambda op, row: (op * rows + row) * SLOT + 1  # op 0 writes, op 1 reads
    lines = [
        "array write then read",
        f'.lib "{t.pdk_path(t.model_lib)}" {corner}',
        f'.include "{netlist}"',
        f".temp {temp}",
        f"vdd vdd 0 {vdd}",
        ".model sw sw(vt=0.5 vh=0.1 ron=200 roff=1g)",
    ]
    nets = {"gnd": "0", **{f"vdd_{col}": "vdd" for col in range(cols)}}
    nets.update({f"dwl{port}_{side}": "0" for port in (0, 1) for side in (0, 1)})  # dummy rows stay off
    for row in range(rows):
        pulses = [(start(op, row) + 3, start(op, row) + 6) for op in (0, 1)]
        lines.append(f"vwl{row} wl0_{row} 0 {_pwl(pulses, vdd)}")
        nets[f"wl1_{row}"] = "0"
    measures = []
    for col in range(cols):
        nets[f"bl1_{col}"] = nets[f"br1_{col}"] = "vdd"
        for side in ("bl", "br"):
            node = f"{side}0_{col}"
            high, low = [], []
            for row in range(rows):
                level = bits[row][col] if side == "bl" else 1 - bits[row][col]
                write = start(0, row)
                (high if level else low).append((write, write + 7))
                high.append((start(1, row), start(1, row) + 2))  # precharge before the read
                measures.append(f".meas tran {side}_{row}_{col} find v({node}) at={start(1, row) + 6}n")
            lines += [
                f"c{node} {node} 0 {BITLINE_CAP_F}",
                f"vh{node} h{node} 0 {_pwl(sorted(high))}",
                f"sh{node} vdd {node} h{node} 0 sw",
                f"vl{node} l{node} 0 {_pwl(sorted(low))}",
                f"sl{node} {node} 0 l{node} 0 sw",
            ]
    ports = _ports(netlist, top)
    unknown = [p for p in ports if p not in nets and not p.startswith(("wl0_", "bl0_", "br0_"))]
    if unknown:
        raise ToolError(f"unexpected array ports: {unknown}")
    lines.append(f"xarray {' '.join(nets.get(p, p) for p in ports)} {top}")
    lines += [f".tran 20p {2 * rows * SLOT}n", *measures, ".end"]
    measured = run_sim("\n".join(lines) + "\n", workdir)

    def read(row, col):
        split = measured[f"bl_{row}_{col}"] - measured[f"br_{row}_{col}"]
        return None if abs(split) < MIN_SPLIT_V else int(split > 0)

    return [[read(row, col) for col in range(cols)] for row in range(rows)]
