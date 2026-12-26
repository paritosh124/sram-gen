"""Write and read one bitcell through port 0, with port 1 idle."""
from dataclasses import dataclass

from .verify import run_sim

# Estimated load of one bitline with 64 cells. Replace with an extracted value.
BITLINE_CAP_F = 50e-15


@dataclass(frozen=True)
class CellResult:
    write_ok: bool
    read_stable: bool
    bitline_diff_mv: float


def check_cell(b, t, corner: str, temp: int, vdd: float, workdir, wordline: bool = True) -> CellResult:
    """Four copies of the cell in one run: write 0, write 1, read 0, read 1."""
    lines = [
        "bitcell read and write",
        f'.lib "{t.pdk_path(t.model_lib)}" {corner}',
        f'.include "{b.sim_netlist(workdir)}"',
        f".temp {temp}",
        f"vdd vdd 0 {vdd}",
        f"vwl wl 0 pulse(0 {vdd if wordline else 0} 1n 0.1n 0.1n 4n)",
    ]
    measures, initial = [], []
    idle = {"GND": "0", "VDD": "vdd", "WL0": "wl", "WL1": "0", "BL1": "vdd", "BR1": "vdd"}
    for bit in (0, 1):
        for op in ("w", "r"):
            tag = f"{op}{bit}"
            nets = {**idle, "BL0": f"bl_{tag}", "BR0": f"br_{tag}"}
            lines.append(f"x{tag} {' '.join(nets[p] for p in b.ports)} {b.name}")
            # a write starts from the opposite value, a read from the value itself
            stored = 1 - bit if op == "w" else bit
            initial += [f"v(x{tag}.q)={vdd * stored}", f"v(x{tag}.q_bar)={vdd * (1 - stored)}"]
            for side, level in (("bl", bit), ("br", 1 - bit)):
                node = f"{side}_{tag}"
                if op == "w":
                    lines.append(f"v{node} {node}_src 0 {vdd * level}")
                    lines.append(f"r{node} {node}_src {node} 100")
                    initial.append(f"v({node})={vdd * level}")
                else:
                    lines.append(f"c{node} {node} 0 {BITLINE_CAP_F}")
                    initial.append(f"v({node})={vdd}")
                    measures.append(f".meas tran {node} find v({node}) at=5n")
            for q in ("q", "q_bar"):
                measures.append(f".meas tran {q}_{tag} find v(x{tag}.{q}) at=9n")
    lines += [".ic " + " ".join(initial), ".tran 10p 10n uic", *measures, ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir)

    def holds(tag, bit):
        high, low = (m[f"q_{tag}"], m[f"q_bar_{tag}"]) if bit else (m[f"q_bar_{tag}"], m[f"q_{tag}"])
        return high > 0.9 * vdd and low < 0.1 * vdd

    diff = min(m["br_r0"] - m["bl_r0"], m["bl_r1"] - m["br_r1"])
    return CellResult(
        write_ok=holds("w0", 0) and holds("w1", 1),
        read_stable=holds("r0", 0) and holds("r1", 1),
        bitline_diff_mv=diff * 1000,
    )
