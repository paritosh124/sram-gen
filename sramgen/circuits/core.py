"""Schematic of the array with its column and row circuits."""
from pathlib import Path

from ..netlist import Circuit
from .array import array_circuit
from .column import column_circuit
from .row import row_circuit

# Supplies of the parts and what they are called outside. Kept apart from the same list for the layout on purpose: LVS
# compares the two. The names become one when the power grid joins them.
OUTSIDE = {"array": {"vdd": "vdd_array", "gnd": "gnd_array", "vpb": "vdd_well", "vnb": "gnd_well"},
           "columns": {"vdd": "vdd_columns", "gnd": "gnd"}, "rows": {"vdd": "vdd_rows", "gnd": "gnd"}}


def core_circuit(b, t, rows: int, cols: int, workdir) -> Circuit:
    parts = {"array": array_circuit(b, rows, cols), "columns": column_circuit(t, cols // 4, workdir),
             "rows": row_circuit(t, rows, workdir)}
    nets = {name: [OUTSIDE[name].get(port, port) for port in part.ports] for name, part in parts.items()}
    top = Circuit(f"core_{rows}x{cols}", list(dict.fromkeys(net for ports in nets.values() for net in ports)))
    for name, part in parts.items():
        part.write_spice(Path(workdir) / f"{name}.spice")
        top.use(Path(workdir) / f"{name}.spice")
        top.add(f"x{name}", part.name, nets[name])
    return top
