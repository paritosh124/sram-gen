"""Write and read one bitcell through access port 0, with any other access port idle.

Netlist: the foundry cell schematic, without layout parasitics.
"""
from dataclasses import dataclass

from .verify import run_sim

# Estimated load of one bitline with 64 cells. Replace with an extracted value.
BITLINE_CAP_F = 50e-15
SPLIT_V = 0.1  # bitline difference that counts as readable


@dataclass(frozen=True)
class CellResult:
    write_ok: bool
    read_stable: bool  # also with both bitlines held at the supply, the harder case
    bitline_diff_mv: float  # after a 4 ns wordline pulse, close to saturation
    split_ns: float  # wordline rise to SPLIT_V, or None with the wordline off
    read_bump_mv: float  # highest voltage of the low storage node with the bitlines held at the supply


def check_cell(b, t, corner: str, temp: int, vdd: float, workdir, wordline: bool = True) -> CellResult:
    """One run with a copy of the cell for each data value and each of: write, read, clamped read."""
    lines = [
        "bitcell read and write",
        f'.lib "{t.pdk_path(t.model_lib)}" {corner}',
        f'.include "{b.sim_netlist(workdir)}"',
        f".temp {temp}",
        f"vdd vdd 0 {vdd}",
        f"vwl wl 0 pulse(0 {vdd if wordline else 0} 1n 0.1n 0.1n 4n)",
    ]
    true, complement = b.storage
    measures, initial = [], []
    for bit in (0, 1):
        for op in ("write", "read", "clamped"):
            tag = f"{op}{bit}"
            nets = {"power": "vdd", "ground": "0", "wordline": "wl", "bitline": f"bl_{tag}", "bitline_bar": f"br_{tag}"}
            idle = {"wordline": "0", "bitline": "vdd", "bitline_bar": "vdd"}
            connections = [idle[role] if access and role in idle else nets[role] for role, access in map(b.role, b.ports)]
            lines.append(f"x{tag} {' '.join(connections)} {b.name}")
            # a write starts from the opposite value, a read from the value itself
            stored = 1 - bit if op == "write" else bit
            initial += [f"v(x{tag}.{true})={vdd * stored}", f"v(x{tag}.{complement})={vdd * (1 - stored)}"]
            for side, level in (("bl", bit), ("br", 1 - bit)):
                node = f"{side}_{tag}"
                if op == "write":
                    lines += [f"v{node} {node}_src 0 {vdd * level}", f"r{node} {node}_src {node} 100"]
                    initial.append(f"v({node})={vdd * level}")
                elif op == "read":
                    lines.append(f"c{node} {node} 0 {BITLINE_CAP_F}")
                    initial.append(f"v({node})={vdd}")
                    measures.append(f".meas tran {node} find v({node}) at=5n")
                else:
                    lines.append(f"v{node} {node} 0 {vdd}")
            if op == "read" and wordline:
                high, low = ("bl", "br") if bit else ("br", "bl")
                lines.append(f"bsplit{bit} split{bit} 0 v=v({high}_{tag})-v({low}_{tag})")
                measures.append(f".meas tran split_{bit} trig v(wl) val={vdd / 2} rise=1 "
                                f"targ v(split{bit}) val={SPLIT_V} rise=1")
            if op == "clamped":
                measures.append(f".meas tran bump_{bit} max v(x{tag}.{complement if bit else true}) from=1n to=5n")
            for name, node in (("q", true), ("qb", complement)):
                measures.append(f".meas tran {name}_{tag} find v(x{tag}.{node}) at=9n")
    lines += [".ic " + " ".join(initial), ".tran 10p 10n uic", *measures, ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir)

    def holds(op):
        values = [(m[f"q_{op}1"], m[f"qb_{op}1"]), (m[f"qb_{op}0"], m[f"q_{op}0"])]
        return all(high > 0.9 * vdd and low < 0.1 * vdd for high, low in values)

    return CellResult(
        write_ok=holds("write"),
        read_stable=holds("read") and holds("clamped"),
        bitline_diff_mv=1000 * min(m["br_read0"] - m["bl_read0"], m["bl_read1"] - m["br_read1"]),
        split_ns=1e9 * max(m["split_0"], m["split_1"]) if wordline else None,
        read_bump_mv=1000 * max(m["bump_0"], m["bump_1"]),
    )
