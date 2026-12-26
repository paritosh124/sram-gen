"""Use the complete memory through its pins alone.

Netlist: the whole macro extracted from its layout with parasitic capacitance, with or without wire
resistance. The supply rises
from 0, so the cells wake up in any state.
"""
from .characterize_array import _pwl
from .characterize_control import _steps
from .verify import run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports

OUT_LOAD_FF = 30
RAMP = 5  # ns for the supply to rise


def expected_reads(operations: list) -> list:
    """What `dout` shows at the end of each cycle: None until the first read."""
    memory, shown, out = {}, None, []
    for kind, address, data in operations:
        if kind == "write":
            memory[address] = data
        elif kind == "read":
            shown = memory[address]
        out.append(shown)
    return out


def operate_macro(t, gds, top: str, operations: list, period: float, workdir, corner, temp, vdd, setup: float = 1.0,
                  hold: float = 0.5, resistance: bool = False,
                  limit: int = 900, threads: int = 1) -> tuple:
    """Run ("write", address, word), ("read", address, None) and ("idle", None, None), one in each clock cycle.

    Every input has its value only from `setup` before the rising clock edge until `hold` after it, and the opposite one
    at all other times. Returns what `dout` holds in every cycle, None for a bit that is not at one level for long enough,
    and the longest time from a clock edge to a change of `dout`, all times in ns. In the cycle of a read `dout` has to be
    right before the next clock edge, in every other cycle all the time. With `resistance`, the netlist has the resistance
    of every wire, and each supply enters at one strap.
    """
    workdir = make_dir(workdir)
    netlist = extract(gds, top, t, workdir, capacitance=True, resistance=resistance)
    ports = subcircuit_ports(netlist, top)
    words = sum(port.startswith("dout_") for port in ports)
    edges = [RAMP + period * (i + 1) for i in range(len(operations))]
    end = edges[-1] + period
    # The default solver takes more than four times as long with wire resistance
    lines = ["macro", *([".options klu"] if resistance else []), f'.lib "{t.pdk_path(t.model_lib)}" {corner}',
             f'.include "{netlist}"', f".temp {temp}",
             f"vdd vdd 0 pwl(0 0 {RAMP}n {vdd})", f"vclk clk 0 {_pwl([(e, e + period / 2) for e in edges], vdd)}",
             *(f"cout{i} dout_{i} 0 {OUT_LOAD_FF}f" for i in range(words)), f"xmacro {' '.join(ports)} {top}"]

    def drive(net, bits):
        changes = [(0, 0)]
        for edge, bit in zip(edges, bits):
            changes += [(edge - setup - 0.1, bit), (edge + hold, 1 - bit)]
        lines.append(_steps(net, changes, vdd))

    drive("csb", [int(kind == "idle") for kind, _, _ in operations])
    drive("web", [int(kind != "write") for kind, _, _ in operations])
    for port in ports:
        if port.startswith("a_"):
            drive(port, [(address or 0) >> int(port[2:]) & 1 for _, address, _ in operations])
        elif port.startswith("din_"):
            drive(port, [(data or 0) >> int(port[4:]) & 1 for _, _, data in operations])

    shown = expected_reads(operations)
    for i, (edge, (kind, _, _)) in enumerate(zip(edges, operations)):
        for bit in range(words):
            start = edge + period - 1 if kind == "read" else edge
            lines += [f".meas tran {which}_{i}_{bit} {which} v(dout_{bit}) from={start:g}n to={edge + period:g}n"
                      for which in ("min", "max")]
            before = shown[i - 1] if i else None
            if kind == "read" and before is not None and (before ^ shown[i]) >> bit & 1:
                lines.append(f".meas tran delay_{i}_{bit} when v(dout_{bit})={vdd / 2:g} cross=1 td={edge:g}n")
    waves = [f"v({port})" for port in ports if port not in ("vdd", "gnd")]
    # Without .save, ngspice keeps the waveform of every node
    lines += [f".save {' '.join(waves)}", f".tran 50p {end:g}n uic", ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir, waves, limit, threads)

    def level(i, bit):
        return 1 if m[f"min_{i}_{bit}"] > 0.9 * vdd else 0 if m[f"max_{i}_{bit}"] < 0.1 * vdd else None

    held = [[level(i, bit) for bit in range(words)] for i in range(len(operations))]
    delays = [value * 1e9 - edges[int(name.split("_")[1])] for name, value in m.items() if name.startswith("delay_")]
    return held, max(delays)
