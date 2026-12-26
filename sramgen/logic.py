"""Blocks of inverters and NAND gates: one row of transistors from a list of gates.

The list is the design. The layout gets its transistors from `_devices`, the schematic from sramgen/circuits/logic.py.
"""
from dataclasses import dataclass

import gdstk

from .cell import CellLayout, Device, add_pins, draw, fingers


@dataclass(frozen=True)
class Gate:
    """An inverter with one input, a NAND with more. `strength` multiplies the drive of the smallest one."""
    inputs: tuple
    output: str
    strength: int = 1
    length: float = None  # longer than the shortest gate for a delay


@dataclass(frozen=True)
class Block:
    name: str
    inputs: tuple
    outputs: tuple
    gates: tuple

    def __post_init__(self):
        driven = [*self.inputs, *(g.output for g in self.gates)]
        double = {net for net in driven if driven.count(net) > 1}
        if double:
            raise ValueError(f"{self.name}: {', '.join(sorted(double))} has more than one driver")
        missing = {net for g in self.gates for net in g.inputs} | {*self.outputs}
        if missing - {*driven}:
            raise ValueError(f"{self.name}: nothing drives {', '.join(sorted(missing - {*driven}))}")


def widths(gate: Gate, t) -> tuple:
    """Width of each NFET and PFET. The NFETs of a NAND are in series, so they are wider."""
    n, p = t.sizes["logic_n"][0], t.sizes["logic_p"][0]
    return n * (1 if len(gate.inputs) == 1 else 2), p


def build_logic(block: Block, t, out_gds) -> CellLayout:
    top, bottom = [], []
    for gate in block.gates:
        n, p = widths(gate, t)
        if top:
            top.append(None)
            bottom.append(None)
        if len(gate.inputs) == 1:
            bottom += fingers(gate.inputs[0], "gnd", gate.output, n, gate.strength, gate.length)
            top += fingers(gate.inputs[0], "vdd", gate.output, p, gate.strength, gate.length)
            continue
        if gate.strength != 1:
            raise ValueError(f"{block.name}: {gate.output}: a NAND has strength 1, drive more with an inverter")
        chain = ["gnd", *(f"{gate.output}_x{i}" for i in range(1, len(gate.inputs))), gate.output]
        for i, net in enumerate(gate.inputs):
            bottom.append(Device(net, chain[i], chain[i + 1], n, gate.length))
            top.append(Device(net, *(("vdd", gate.output) if i % 2 == 0 else (gate.output, "vdd")), p, gate.length))
    layout = draw(block.name, top, bottom, t, ports=dict.fromkeys((*block.inputs, *block.outputs)))
    add_pins(layout.cell, layout.pins, t)
    library = gdstk.Library()
    library.add(layout.cell)
    library.write_gds(out_gds)
    return layout


def _buffer(source: str, output: str, *strengths) -> list:
    """A chain of inverters from `source` to `output`."""
    nets = [source, *(f"{output}_{i}" for i in range(1, len(strengths))), output]
    return [Gate((a,), z, s) for a, z, s in zip(nets, nets[1:], strengths)]


def decoder(name: str, address: list, lines: str, enable: str = None) -> Block:
    """`lines`_i is high while the address is i, and `enable`, if there is one, is high. address[0] is the lowest bit."""
    gates = [Gate((bit,), f"{bit}_n", 2) for bit in address] + [Gate((f"{bit}_n",), f"{bit}_p", 2) for bit in address]
    outputs = [f"{lines}_{i}" for i in range(2 ** len(address))]
    for i, out in enumerate(outputs):
        chosen = [f"{bit}_{'p' if i >> k & 1 else 'n'}" for k, bit in enumerate(address)]
        gates.append(Gate((*chosen, *([enable] if enable else [])), f"{out}_n"))
        gates.append(Gate((f"{out}_n",), out, 4))
    return Block(name, (*address, *([enable] if enable else [])), tuple(outputs), tuple(gates))


def column_decoder(address: list) -> Block:
    """sel_i and its complement sel_i_b for the column mux."""
    gates = [Gate((bit,), f"{bit}_n", 1) for bit in address] + [Gate((f"{bit}_n",), f"{bit}_p", 1) for bit in address]
    count = 2 ** len(address)
    for i in range(count):
        chosen = tuple(f"{bit}_{'p' if i >> k & 1 else 'n'}" for k, bit in enumerate(address))
        gates += [Gate(chosen, f"off_{i}"), Gate((f"off_{i}",), f"on_{i}", 3), Gate((f"on_{i}",), f"sel_{i}_b", 8),
                  Gate((f"off_{i}",), f"on2_{i}", 1), Gate((f"on2_{i}",), f"off2_{i}", 3),
                  Gate((f"off2_{i}",), f"sel_{i}", 8)]
    return Block("column_decoder", tuple(address), tuple(f"sel_{i}{s}" for i in range(count) for s in ("", "_b")),
                 tuple(gates))


def control(delay_length: float) -> Block:
    """All enables of one access, which lasts while `clk` is high.

    `csb` (low for an access) and `web` (low for a write) come from flip-flops on the same clock, so the clock first
    passes a delay longer than theirs. Then: precharge off, wordline on, write drivers on or, once the replica bitline
    `rbl` has fallen, sense amplifiers on. When the clock falls the wordline goes off, and only after that the precharge
    comes back. `rwl` follows `wl_en` as late as a wordline does, after a delay that stands for decoder, gate and driver;
    `rwe` writes the replica cells in every write.
    """
    gates = [
        Gate(("csb",), "cs"), Gate(("web",), "we"),
        *(Gate((a,), z, 1, delay_length) for a, z in zip(("clk", "d1", "d2", "d3", "d4", "d5"),
                                                         ("d1", "d2", "d3", "d4", "d5", "clk_d"))),
        Gate(("clk_d", "cs"), "access_n"),
        # precharge off while an access is wanted or the wordline was on a moment ago
        Gate(("access_n", "held_n"), "busy"),
        *_buffer("busy", "pre_b", 4, 16),
        # wordline on once the precharge is really off
        Gate(("access_n",), "access", 1),
        Gate(("access", "pre_b"), "wl_n"),
        *_buffer("wl_n", "wl_en", 4),
        # long enough for the last wordline to fall, through predecoder, gate and driver
        *(Gate((a,), z, 1, delay_length) for a, z in zip(("wl_n", *(f"h{i}" for i in range(1, 8))),
                                                         (*(f"h{i}" for i in range(1, 8)), "held_n"))),
        *(Gate((a,), z, 1, delay_length) for a, z in zip(("wl_en", "r1", "r2", "r3"), ("r1", "r2", "r3", "r4"))),
        *_buffer("r4", "rwl", 1, 1, 2, 4),
        Gate(("wl_en", "we"), "we_1_n"), *_buffer("we_1_n", "we_b", 3, 10), Gate(("we_1_n",), "rwe", 2),
        Gate(("rbl",), "swung", 1),
        Gate(("wl_en", "web", "swung"), "se_n"), *_buffer("se_n", "se", 2, 5, 14),
    ]
    return Block("control", ("clk", "csb", "web", "rbl"), ("pre_b", "wl_en", "we_b", "se", "rwl", "rwe"), tuple(gates))
