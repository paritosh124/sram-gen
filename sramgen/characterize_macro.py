"""Use the complete memory through its pins alone.

Netlist: the whole macro extracted from its layout with parasitic capacitance, with or without wire resistance. The supply
rises from 0. The transistors have no mismatch, so every cell wakes up in the same state each time.
"""
import numpy as np

from .characterize_array import _pwl
from .characterize_control import _steps
from .verify import run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports, supply_nodes

OUT_LOAD_FF = 30
FEED = 0.001  # ohm, from the chip to a strap
RAMP = 5  # ns for the supply to rise


def ramps(net: str, changes: list, vdd: float) -> str:
    """A source with `changes` (time at which half the supply is crossed, bit, transition time). The first is the state at 0.
    An edge that begins before the one before it has ended takes over where the two lines cross."""
    points, last = [(0, changes[0][1])], changes[0][1]
    before = None  # time and half length of the edge before
    for at, bit, slew in changes[1:]:
        if bit == last:
            continue
        half = slew / 0.6 / 2
        if before and at - half < before[0] + before[1]:
            if at <= before[0]:
                raise ValueError(f"{net}: changes back before {at} ns, when it is not yet half way")
            part = (at - before[0]) / (before[1] + half) / 2  # beyond half the supply, where the lines cross
            points[-1] = before[0] + 2 * before[1] * part, 0.5 + part * (1 if last else -1)
        else:
            points.append((at - half, last))
        points.append((at + half, bit))
        last, before = bit, (at, half)
    return f"v{net} {net} 0 pwl({' '.join(f'{round(at, 5):g}n {vdd * level:.5g}' if at else f'0 {vdd * level:g}' for at, level in points)})"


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


def settling(time, wave, level: float, high: bool) -> float:
    """From when on `wave` stays on its side of `level`: above it if `high`. Between two samples, which can be 50 ps apart, it is
    a straight line. The first time if it is there all the time, and the last one if it is not there at the end."""
    wrong = np.flatnonzero((wave > level) != high)
    if not len(wrong):
        return float(time[0])
    i = wrong[-1]
    if i == len(time) - 1:
        return float(time[-1])
    return float(time[i] + (level - wave[i]) / (wave[i + 1] - wave[i]) * (time[i + 1] - time[i]))


def operate_macro(t, gds, made, operations: list, period: float, workdir, corner, temp, vdd, setup: float = 1.0,
                  hold: float = 0.5, resistance: bool = False, limit: int = 900, high: float = None, slew: float = None) -> dict:
    """`made` is what build_macro returned. Run ("write", address, word), ("read", address, None) and ("idle", None, None), one in each clock cycle.

    Every input has its value only from `setup` before the rising clock edge until `hold` after it, and the opposite one
    at all other times. The clock is high for `high`, or half of the period. Times are in ns. With `slew`, all inputs and the
    clock change in that time from 20 % to 80 % of the supply, and all times count from half the supply; `slew` can also be three
    times, for the clock, for an input that comes and for one that leaves, and `setup` and `hold` two, for the bits 0 and 1. Without `slew` they
    change in 0.1 ns, and times count from the start of the clock edge and to the end of an input's change. Returns
    held: the bits of `dout` in every cycle, None for one that is not at one level for long enough. In the cycle of a read
    it has to be right before the next clock edge, in every other cycle all the time.
    delay: the longest time from the clock edge of a read until every bit of `dout` is right and stays so.
    drop: with `resistance`, the largest dip in volts of one supply in its wires, over the points beside all transistors;
    otherwise None. The contacts and the diffusion of a transistor lie behind that point. They are simulated, but not
    counted. The straps are fed at their upper ends, the farthest from the circuits below the array (see supply_nodes), and
    one of each supply at its pin too. Half of the bitcells' ground terminals are not covered: Magic connects them to the pin
    itself, without the resistance of the array's ground wires.
    """
    workdir, top = make_dir(workdir), made.name
    netlist = extract(gds, top, t, workdir, capacitance=True, resistance=resistance)
    ports = subcircuit_ports(netlist, top)
    words = sum(port.startswith("dout_") for port in ports)
    edges = [RAMP + period * (i + 1) for i in range(len(operations))]
    end = edges[-1] + period
    high = high or period / 2
    if slew is not None:
        slew = slew if isinstance(slew, tuple) else (slew,) * 3
        setup, hold = (limit if isinstance(limit, tuple) else (limit,) * 2 for limit in (setup, hold))
    clock = f"vclk clk 0 {_pwl([(e, e + high) for e in edges], vdd)}" if slew is None else \
        ramps("clk", [(0, 0, 0), *((at, bit, slew[0]) for e in edges for at, bit in ((e, 1), (e + high, 0)))], vdd)
    # The default solver gives the same and takes twice as long, or more than four times with wire resistance
    lines = ["macro", ".options klu", f'.lib "{t.pdk_path(t.model_lib)}" {corner}',
             f'.include "{netlist}"', f".temp {temp}",
             f"vdd vdd 0 pwl(0 0 {RAMP}n {vdd})", clock,
             *(f"cout{i} dout_{i} 0 {OUT_LOAD_FF}f" for i in range(words)), f"xmacro {' '.join(ports)} {top}"]

    def drive(net, bits):
        if slew is not None:
            changes = [change for edge, bit in zip(edges, bits)
                       for change in ((edge - setup[bit], bit, slew[1]), (edge + hold[bit], 1 - bit, slew[2]))]
            lines.append(ramps(net, [(0, 0, 0), *changes], vdd))
            return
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
    waves = [f"v({port})" for port in ports if port not in ("vdd", "gnd")]
    inner = []
    if resistance:
        rules = t.rules
        fed, feet = supply_nodes(netlist, top, made.supplies, rules["via4_size"] / 2 + rules["wire4_via4"],
                                 t.core_device_prefix)
        for supply, source, extreme in (("vdd", "vdd", "min"), ("gnd", "0", "max")):
            lines += [f"r{supply}{i} xmacro.{node} {source} {FEED}" for i, node in enumerate(fed[supply])]
            for i, node in enumerate(feet[supply]):
                inner.append(f"v(xmacro.{node})")
                lines.append(f".meas tran {supply}_{i} {extreme} {inner[-1]} from={edges[0]:g}n to={end:g}n")
    # Without .save, ngspice keeps the waveform of every node
    lines += [f".save {' '.join(waves + inner)}", f".tran 50p {end:g}n uic", ".end"]
    m = run_sim("\n".join(lines) + "\n", workdir, waves, limit)

    def level(i, bit):
        return 1 if m[f"min_{i}_{bit}"] > 0.9 * vdd else 0 if m[f"max_{i}_{bit}"] < 0.1 * vdd else None

    held = [[level(i, bit) for bit in range(words)] for i in range(len(operations))]
    table = np.loadtxt(workdir / "waves.txt")
    time, delay = table[:, 0] * 1e9, 0.0
    for edge, (kind, _, _), word in zip(edges, operations, shown):
        if kind == "read":
            during = (time > edge) & (time < edge + period)
            for bit in range(words):
                wave = table[during, 1 + waves.index(f"v(dout_{bit})")]
                delay = max(delay, settling(time[during], wave, vdd / 2, bool(word >> bit & 1)) - edge)
    drops = [vdd - value if name.startswith("vdd_") else value for name, value in m.items() if name[:4] in ("vdd_", "gnd_")]
    return {"held": held, "delay": delay, "drop": max(drops, default=None)}
