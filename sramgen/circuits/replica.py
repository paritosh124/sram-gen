"""Schematic of the replica column: an array whose lower wordlines are joined, and the end of its bitlines."""
from pathlib import Path

from ..netlist import Circuit, write_transistors
from .array import array_circuit
from .column import device, equalize


def replica_circuit(b, t, rows: int, joined: int, workdir) -> Circuit:
    cols = len(b.columns.bits)
    array = array_circuit(b, rows, cols)
    lines = [f"{side}_{c}" for c in range(cols) for side in ("bl", "br")]
    ports = ["pre_b", "rwe", *lines, "vdd", "gnd"]
    write_transistors(Path(workdir) / "replica_end.spice", "replica_end", ports,
                      [*(d for c in range(cols) for d in equalize(t, "pre_b", f"bl_{c}", f"br_{c}")),
                       device(t, "replica_pull", "n", "rwe", "bl_0", "gnd")], t)
    array.write_spice(Path(workdir) / "replica_array.spice")

    top = Circuit(f"replica_{rows}x{joined}", ["rwl", "rbl", "pre_b", "rwe", "vdd_columns", "gnd", "vdd_array", "gnd_array",
                                               "vdd_well", "gnd_well"])
    nets = {"vdd": "vdd_array", "gnd": "gnd_array", "vpb": "vdd_well", "vnb": "gnd_well", "bl_0": "rbl"}
    nets |= {f"wl_{row}": "rwl" if row < joined else "gnd_array" for row in range(rows)}
    for name in ("replica_end", "replica_array"):
        top.use(Path(workdir) / f"{name}.spice")
    top.add("xarray", array.name, [nets.get(port, port) for port in array.ports])
    top.add("xend", "replica_end", [{"vdd": "vdd_columns", "bl_0": "rbl"}.get(port, port) for port in ports])
    return top
