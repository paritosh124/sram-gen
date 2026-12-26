"""Schematic of a block of gates."""
from pathlib import Path

from ..logic import widths
from ..netlist import write_transistors


def write_logic(block, t, path: Path) -> None:
    devices = []
    for gate in block.gates:
        n, p = widths(gate, t)
        below = "gnd"
        for i, net in enumerate(gate.inputs):
            above = gate.output if i == len(gate.inputs) - 1 else f"{gate.output}_s{i}"
            devices += [("n", net, above, below, "gnd", n, gate.strength, gate.length),
                        ("p", net, gate.output, "vdd", "vdd", p, gate.strength, gate.length)]
            below = above
    write_transistors(path, block.name, [*block.inputs, *block.outputs, "vdd", "gnd"], devices, t)
