"""Schematic of the array with its column and row circuits."""
from pathlib import Path

from ..assemble import SUPPLIES
from ..netlist import Circuit
from .array import array_circuit
from .column import column_circuit
from .row import row_circuit


def core_circuit(b, t, rows: int, cols: int, workdir) -> Circuit:
    parts = {"array": array_circuit(b, rows, cols), "columns": column_circuit(t, cols // 4, workdir),
             "rows": row_circuit(t, rows, workdir)}
    nets = {name: [SUPPLIES[name].get(port, port) for port in part.ports] for name, part in parts.items()}
    top = Circuit(f"core_{rows}x{cols}", list(dict.fromkeys(net for ports in nets.values() for net in ports)))
    for name, part in parts.items():
        part.write_spice(Path(workdir) / f"{name}.spice")
        top.use(Path(workdir) / f"{name}.spice")
        top.add(f"x{name}", part.name, nets[name])
    return top
