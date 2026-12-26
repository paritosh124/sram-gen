"""Schematic of the bitcell array. Its rows are listed here, not taken from the layout code."""
import tempfile

from ..interface import array_name, check_size, net_name
from ..netlist import Circuit


def array_circuit(b, rows: int, cols: int) -> Circuit:
    check_size(b, rows, cols)
    below = len(b.end_rows)
    stack = [*reversed(b.end_rows), *[b] * rows, *b.end_rows]  # bottom to top
    instances = [(f"x{level}_{col}", cell.name, [net_name(b, p, level - below, col, rows) for p in cell.ports])
                 for level, cell in enumerate(stack) for col in range(cols)]
    circuit = Circuit(array_name(rows, cols), list(dict.fromkeys(net for _, _, nets in instances for net in nets)))
    with tempfile.TemporaryDirectory() as work:
        circuit.use(b.lvs_netlist(work))
        for end in b.end_rows:
            circuit.use(b.lvs_netlist(work, end))
    for name, cell, nets in instances:
        circuit.add(name, cell, nets)
    return circuit
