"""Schematic of the bitcell array, independent of the layout."""
import tempfile

from ..array import array_name, check_size, pin_name, placements
from ..netlist import Circuit


def array_circuit(b, rows: int, cols: int) -> Circuit:
    check_size(rows, cols)
    instances = [(f"x{row + len(b.end_rows)}_{col}", spec.name,
                  [pin_name(p, row, col, rows) for p in spec.ports])
                 for row, spec in placements(b, rows) for col in range(cols)]
    ports = dict.fromkeys(net for _, _, nets in instances for net in nets)
    circuit = Circuit(array_name(rows, cols), list(ports))
    with tempfile.TemporaryDirectory() as work:
        circuit.use(b.lvs_netlist(work))
        for end in b.end_rows:
            circuit.use(b.lvs_netlist(work, end))
    for name, cell, nets in instances:
        circuit.add(name, cell, nets)
    return circuit
