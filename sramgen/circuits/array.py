"""Schematic of the bitcell array: its bits and the end cells of its columns, not taken from the layout code."""
import tempfile

from ..interface import array_name, net_name
from ..netlist import Circuit


def array_circuit(b, rows: int, cols: int) -> Circuit:
    for label, axis, count in (("rows", b.rows, rows), ("cols", b.columns, cols)):
        axis.sequence(label, count)  # rejects a size the layout cannot have
    instances = [(f"x{row}_{col}", b.bit_cells[row % len(b.bit_cells)], row, col)
                 for row in range(rows) for col in range(cols)]
    instances += [(f"xend{side}_{col}", key, None, col) for side, key in enumerate(b.column_ends) for col in range(cols)]
    calls = [(name, b.cells[key], [net_name(b, port, row, col) for port in b.cells[key].ports])
             for name, key, row, col in instances]
    circuit = Circuit(array_name(rows, cols), list(dict.fromkeys(net for _, _, nets in calls for net in nets)))
    with tempfile.TemporaryDirectory() as work:
        for key in dict.fromkeys([*b.bit_cells, *b.column_ends]):
            circuit.use(b.lvs_netlist(work, b.cells[key]))
    for name, cell, nets in calls:
        circuit.add(name, cell.name, nets)
    return circuit
