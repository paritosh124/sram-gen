"""Schematic of the bitcell array, independent of the layout."""
import tempfile

from ..array import array_name, check_size, pin_name
from ..netlist import Circuit


def array_circuit(b, rows: int, cols: int) -> Circuit:
    check_size(rows, cols)
    ports = [pin_name(p, r, c) for r in range(rows) for c in range(cols) for p in b.ports]
    circuit = Circuit(array_name(rows, cols), list(dict.fromkeys(ports)))
    with tempfile.TemporaryDirectory() as work:
        circuit.use(b.lvs_netlist(work))
    for row in range(rows):
        for col in range(cols):
            circuit.add(f"x{row}_{col}", b.name, [pin_name(p, row, col) for p in b.ports])
    return circuit
