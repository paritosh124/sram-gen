"""Schematic of the circuits beside the rows. Written from the function, not from the layout."""
from pathlib import Path

from ..netlist import Circuit, write_transistors


def row_circuit(t, rows: int, workdir: Path) -> Circuit:
    """Wordline r is high while low_(r mod n) and high_(r div n) are, with n the smaller of `rows` and 8."""
    def device(name, kind, gate, drain, source):
        width, number, *length = t.sizes[name]
        return kind, gate, drain, source, {"n": "gnd", "p": "vdd"}[kind], width, number, length[0] if length else None

    cells = {
        "row_nand": (["a", "b", "y", "vdd", "gnd"],
                     [device("row_nand_p", "p", "a", "y", "vdd"), device("row_nand_p", "p", "b", "y", "vdd"),
                      device("row_nand_n", "n", "a", "x", "gnd"), device("row_nand_n", "n", "b", "y", "x")]),
        "row_drive": (["a", "y", "vdd", "gnd"],
                      [device("row_drive_p", "p", "a", "y", "vdd"), device("row_drive_n", "n", "a", "y", "gnd")]),
    }
    low = min(rows, 8)
    top = Circuit(f"rows_{rows}", [*(f"wl_{r}" for r in range(rows)), *(f"low_{i}" for i in range(low)),
                                   *(f"high_{i}" for i in range(rows // low)), "vdd", "gnd"])
    for name, (ports, devices) in cells.items():
        write_transistors(Path(workdir) / f"{name}.spice", name, ports, devices, t)
        top.use(Path(workdir) / f"{name}.spice")
    for r in range(rows):
        top.add(f"xnand_{r}", "row_nand", [f"low_{r % low}", f"high_{r // low}", f"wlb_{r}", "vdd", "gnd"])
        top.add(f"xdrive_{r}", "row_drive", [f"wlb_{r}", f"wl_{r}", "vdd", "gnd"])
    return top
