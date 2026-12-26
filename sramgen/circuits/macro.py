"""Schematic of the complete memory, from the function of its pins. Not taken from the layout code."""
from pathlib import Path

from ..flop import flop_circuit
from ..logic import column_decoder, control, decoder
from ..netlist import Circuit
from ..row import predecode_lines
from .core import core_circuit
from .logic import write_logic
from .replica import replica_circuit


def macro_circuit(b, t, f, rows: int, cols: int, joined: int, workdir) -> Circuit:
    """Pins: clk, csb and web (both active low), a_0 and a_1 for the column, the other address bits for the row, din_i,
    dout_i, vdd and gnd."""
    workdir, words = Path(workdir), cols // 4
    low, high = (n.bit_length() - 1 for n in predecode_lines(rows))
    top = Circuit(f"sram_{4 * rows}x{words}", ["clk", "csb", "web", *(f"a_{i}" for i in range(2 + low + high)),
                                               *(f"{pin}_{i}" for i in range(words) for pin in ("din", "dout")), "vdd", "gnd"])

    def supply(net):
        return net[:3] if net[:4] in ("vdd_", "gnd_") else net

    def add(name, cell, ports, nets):
        top.add(name, cell, [nets.get(port, supply(port)) for port in ports])

    def use(circuit, file):
        circuit.write_spice(workdir / file)
        top.use(workdir / file)
        return circuit

    core = use(core_circuit(b, t, rows, cols, workdir), "core.spice")
    add("xcore", core.name, core.ports, {"pre_d_b": "pre_b", **{f"din_{i}": f"write_{i}" for i in range(words)}})
    replica = use(replica_circuit(b, t, rows, joined, workdir), "replica.spice")
    add("xreplica", replica.name, replica.ports, {})

    bits = lambda count: [f"a{i}" for i in range(count)]
    for block, nets in (
            (decoder("row_low", bits(low), "low", "wl_en"), {f"a{i}": f"held_a{i + 2}" for i in range(low)}),
            (decoder("row_high", bits(high), "high"), {f"a{i}": f"held_a{i + 2 + low}" for i in range(high)}),
            (column_decoder(bits(2)), {f"a{i}": f"held_a{i}" for i in range(2)}),
            (control(t.sizes["logic_delay"][2]), {"csb": "held_csb", "web": "held_web"})):
        write_logic(block, t, workdir / f"{block.name}.spice")
        top.use(workdir / f"{block.name}.spice")
        add(f"x{block.name}", block.name, [*block.inputs, *block.outputs, "vdd", "gnd"], nets)

    inputs = [("csb", "held_csb"), ("web", "held_web"), *((f"a_{i}", f"held_a{i}") for i in range(2 + low + high)),
              *((f"din_{i}", f"write_{i}") for i in range(words))]
    flops = use(flop_circuit(f, t, len(inputs)), "flops.spice")
    add("xflops", flops.name, flops.ports, {f"{side}_{i}": pair[k] for i, pair in enumerate(inputs) for k, side in enumerate("dq")})
    return top
