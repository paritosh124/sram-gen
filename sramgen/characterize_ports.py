"""What a chip has to know about the pins of the memory at one corner point: delays, setup and hold, capacitance, energy.

The memory is extracted with capacitance and without wire resistance, because with it the full size takes days. What the
resistance adds is measured on smaller memories: see liberty.py. Times are in ns, and a transition time goes from 20 % to
80 % of the supply, as in the foundry's libraries.
"""
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .characterize_macro import OUT_LOAD_FF, RAMP, ramps
from .verify import ToolError, run_sim
from .verify.common import make_dir
from .verify.lvs import extract, subcircuit_ports

SLEWS = [0.05, 0.25, 0.75]  # of clock and inputs
LOADS_PF = [0.005, 0.03, 0.1, 0.3]  # at an output
QUIET = 30  # ns without a clock at the end, for the leakage
BEFORE = 1.5  # ns before a clock edge at which its cycle begins, so that it contains the change of the inputs
SLOWER = 1.05  # a flip-flop may be this much slower than with the best input


def crossing(time, wave, level: float, rising: bool) -> float:
    """When `wave` crosses `level` for the last time. It has to end on the far side."""
    before = wave < level if rising else wave > level
    if before[-1] or not before.any():
        raise ToolError(f"no {'rise' if rising else 'fall'} through {level:g} V")
    i = np.flatnonzero(before)[-1]
    return float(time[i] + (level - wave[i]) / (wave[i + 1] - wave[i]) * (time[i + 1] - time[i]))


def area(time, wave, start: float, end: float) -> float:
    """Integral of `wave` from `start` to `end`."""
    inside = (time > start) & (time < end)
    x = np.concatenate([[start], time[inside], [end]])
    return float(np.trapezoid(np.interp(x, time, wave), x))


def program(rows: int, words: int, slews: list) -> list:
    """(kind, address, word, transition of the clock). Every read after the first one switches all outputs."""
    end, ones, first = 4 * rows - 1, (1 << words) - 1, slews[0]
    return [("write", 0, ones, first), ("write", 0, 0, first), ("write", end, ones, first), ("read", 0, None, first),
            *(("read", address, None, slew) for slew in slews for address in (end, 0)), ("idle", None, None, first)]


def measure_access(t, gds, made, workdir, corner, temp, vdd, slews=SLEWS, loads=LOADS_PF, period: float = 20, limit: int = 21000) -> dict:
    """Delays, transitions, capacitance of the inputs, energy and leakage.

    The outputs have the loads in turn, so that every load is at both ends and in the middle of the word. A delay or
    transition is the longest of all outputs with that load, and a capacitance the largest of all transitions."""
    workdir, top = make_dir(workdir), made.name
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = subcircuit_ports(netlist, top)
    words = sum(port.startswith("dout_") for port in ports)
    if words < len(loads):
        raise ValueError(f"{words} outputs are too few for {len(loads)} loads")
    rows = 2 ** (sum(port.startswith("a_") for port in ports) - 2)
    operations = program(rows, words, slews)
    edges = [RAMP + period * (i + 1) for i in range(len(operations))]
    end = edges[-1] + period / 2 + QUIET
    changes = {"clk": [(0, 0, 0)]}
    for edge, (*_, slew) in zip(edges, operations):
        changes["clk"] += [(edge, 1, slew), (edge + period / 2, 0, slew)]
    values = {"csb": [int(kind == "idle") for kind, *_ in operations], "web": [int(kind != "write") for kind, *_ in operations]}
    for port in ports:
        bus, _, bit = port.partition("_")
        if bus in ("a", "din") and bit:
            values[port] = [(op[1 if bus == "a" else 2] or 0) >> int(bit) & 1 for op in operations]
    for net, bits in values.items():
        changes[net] = [(0, 0, 0)]
        for edge, bit in zip(edges, bits):
            changes[net] += [(edge - 1, bit, slews[0]), (edge + 0.5, 1 - bit, slews[0])]
    lines = ["ports", ".options klu", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"', f".temp {temp}",
             f"vdd vdd 0 pwl(0 0 {RAMP}n {vdd})", *(ramps(net, steps, vdd) for net, steps in changes.items()),
             *(f"cout{i} dout_{i} 0 {loads[i % len(loads)]}p" for i in range(words)), f"xmacro {' '.join(ports)} {top}"]
    outputs = [f"v(dout_{i})" for i in range(words)]
    waves = ["v(clk)", *outputs, "i(vdd)", *(f"i(v{net})" for net in changes)]
    lines += [f".save {' '.join(waves)}", f".meas tran last find v(clk) at={end - 1:g}n", f".tran 50p {end:g}n uic", ".end"]
    run_sim("\n".join(lines) + "\n", workdir, waves, limit)
    table = np.loadtxt(workdir / "waves.txt")
    time, wave = table[:, 0] * 1e9, dict(zip(waves, table[:, 1:].T))

    out = {f"{what}_{way}": [[0.0] * len(loads) for _ in slews] for what in ("delay", "transition") for way in ("rise", "fall")}
    for edge, (kind, address, _, slew) in list(zip(edges, operations))[4:]:
        if kind != "read":
            continue
        during, rising = (time > edge - 1) & (time < edge + period - 1), address != 0
        way, k = "rise" if rising else "fall", slews.index(slew)
        for i, name in enumerate(outputs):
            at = [crossing(time[during], wave[name][during], part * vdd, rising) for part in (0.2, 0.5, 0.8)]
            for what, value in (("delay", at[1] - edge), ("transition", abs(at[2] - at[0]))):
                row = out[f"{what}_{way}"][k]
                row[i % len(loads)] = max(row[i % len(loads)], value)

    out["capacitance"] = {}
    for net, steps in changes.items():
        state, largest = steps[0][1], 0.0
        for at, bit, slew in steps[1:]:
            if bit != state:
                half = slew / 0.6 / 2
                largest = max(largest, abs(area(time, wave[f"i(v{net})"], at - half, at + half + 0.05)) / vdd)
                state = bit
        bus = net.partition("_")[0]
        out["capacitance"][bus] = max(out["capacitance"].get(bus, 0), largest * 1e3)  # ns A / V = nF

    power = lambda start, stop: -vdd * area(time, wave["i(vdd)"], start, stop) * 1e3  # V A ns = nJ, here in pJ
    leakage = power(end - 11, end - 1) / 10  # mW
    energy = {}
    for i, (edge, (kind, address, *_)) in enumerate(zip(edges, operations)):
        if i in (0, 3):  # the state before the first write and the first read is not known
            continue
        used = power(edge - BEFORE, edge - BEFORE + period) - leakage * period
        if kind == "read" and address:
            used -= sum(loads[k % len(loads)] for k in range(words)) * vdd ** 2  # the charge of the loads is not ours
        energy.setdefault(kind, []).append(used)
    out["energy"] = {kind: float(np.mean(values)) for kind, values in energy.items()}
    out["leakage"] = leakage * 1e6  # nW
    return out


OFFSETS = [round(-0.6 + 0.02 * i, 3) for i in range(81)]  # ns before the clock edge for setup and after it for hold: more is safer


def first_that_holds(offsets: list, delays: list) -> float:
    """The smallest offset from which on every flip-flop works and is at most SLOWER times as slow as at the largest one.
    `delays` has None where the flip-flop took the wrong bit."""
    if delays[-1] is None:
        raise ToolError("the flip-flop fails even with the longest time")
    good = [d is not None and d <= SLOWER * delays[-1] for d in delays]
    first = max((i + 1 for i, ok in enumerate(good) if not ok), default=0)
    if first == 0:
        raise ToolError("the flip-flop works even with the shortest time that was tried")
    return offsets[first]


def setup_room(slew: float) -> float:
    """What the setup time in the files is longer than the shortest one, for an input with this transition time. An input
    that comes as late as it can and also leaves as early as it can has to stay long enough for the flip-flop: half of its
    edge and a little more. A longer setup time costs a chip less than a longer hold time."""
    return 0.1 + slew / 2


def measure_constraints(t, gds, top: str, workdir, corner, temp, vdd, slews=SLEWS, offsets=OFFSETS) -> dict:
    """Setup and hold of the input flip-flop in `gds`, a row of one, extracted with capacitance. Returns
    {setup or hold}_{rise or fall}: [transition of the clock][transition of the input]. Rise means that the input is high at
    the clock edge for setup, and that it rises after the edge for hold.

    Setup is measured with an input that stays, and then gets `setup_room`. Hold is measured with an input that comes just
    that setup time before the clock edge, and is the longest for all transition times with which it can come. So both limits
    hold together, also for an input that comes fast and leaves slowly."""
    workdir = make_dir(workdir)
    netlist = extract(gds, top, t, workdir, capacitance=True)
    ports = subcircuit_ports(netlist, top)
    first, edge, end = 4, 12, 17

    def delays(name, clock_slew, bit, steps) -> list:
        """One flip-flop for each of the inputs `steps`: its delay, or None if it does not take `bit` at the second clock
        edge. The first edge takes the opposite one."""
        lines = ["constraints", ".options klu", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"', f".temp {temp}",
                 f"vdd vdd 0 {vdd}", ramps("clk", [(0, 0, 0), (first, 1, clock_slew), (first + 3, 0, clock_slew), (edge, 1, clock_slew)], vdd)]
        for n, changes in enumerate(steps):
            nets = {"clk": "clk", "d_0": f"d{n}", "q_0": f"q{n}", "vdd": "vdd", "gnd": "0"}
            lines += [ramps(f"d{n}", [(0, 1 - bit, 0), *changes], vdd), f"cq{n} q{n} 0 {OUT_LOAD_FF}f",
                      f"xf{n} {' '.join(nets[port] for port in ports)} {top}"]
        waves = [f"v(q{n})" for n in range(len(steps))]
        lines += [f".save {' '.join(waves)}", f".meas tran last find v(q0) at={end - 0.5:g}n", f".tran 10p {end}n {edge - 1}n", ".end"]
        run_sim("\n".join(lines) + "\n", workdir / name, waves, 3000)
        table = np.loadtxt(workdir / name / "waves.txt")
        time, out = table[:, 0] * 1e9, []
        for wave in table[:, 1:].T:
            if not (wave[0] < 0.1 * vdd if bit else wave[0] > 0.9 * vdd):
                raise ToolError("the flip-flop does not take the first bit")
            taken = wave[-1] > 0.9 * vdd if bit else wave[-1] < 0.1 * vdd
            out.append(crossing(time, wave, vdd / 2, bool(bit)) - edge if taken else None)
        return out

    def setup_time(case) -> float:
        k, j, bit = case
        found = delays(f"setup{k}{j}{bit}", slews[k], bit, [[(edge - offset, bit, slews[j])] for offset in offsets])
        return round(first_that_holds(offsets, found) + setup_room(slews[j]), 3)

    def hold_time(case) -> float:
        k, j, i, bit, setup = case
        # An input that would leave before it has come does not come at all
        found = delays(f"hold{k}{j}{i}{bit}", slews[k], bit,
                       [[(edge - setup, bit, slews[j]), (edge + offset, 1 - bit, slews[i])] if offset > -setup else [] for offset in offsets])
        return first_that_holds(offsets, found)

    out = {f"{kind}_{way}": [[-9.0] * len(slews) for _ in slews] for kind in ("setup", "hold") for way in ("rise", "fall")}
    each = range(len(slews))
    with ThreadPoolExecutor(4) as pool:
        cases = [(k, j, bit) for k in each for j in each for bit in (0, 1)]
        for (k, j, bit), setup in zip(cases, pool.map(setup_time, cases)):
            out[f"setup_{'rise' if bit else 'fall'}"][k][j] = setup
        cases = [(k, j, i, bit, out[f"setup_{'rise' if bit else 'fall'}"][k][j]) for k in each for j in each for i in each for bit in (0, 1)]
        for (k, _, i, bit, _), hold in zip(cases, pool.map(hold_time, cases)):
            row = out[f"hold_{'fall' if bit else 'rise'}"][k]
            row[i] = max(row[i], hold)
    return out


GATE_FF = 10  # fF per square micrometre of gate, more than the 8.3 of the oxide: with its edges


def wire_delays(netlist: str, pins: list) -> dict:
    """The longest Elmore delay in ns from each of `pins` to a gate on its net, in a netlist with wire resistance."""
    wanted = {pin.lower() for pin in pins}
    edges, load, gates = {pin: [] for pin in wanted}, {}, {pin: set() for pin in wanted}
    for line in netlist.lower().replace("\n+", " ").splitlines():
        words = line.split()
        if len(words) < 4:
            continue
        net = lambda node: node.partition(".")[0]
        if words[0][0] == "r" and net(words[1]) in wanted and net(words[1]) == net(words[2]):
            edges[net(words[1])].append((words[1], words[2], max(float(words[3]), 1e-3)))
        elif words[0][0] == "c":
            for node in words[1:3]:
                if net(node) in wanted:
                    load[node] = load.get(node, 0) + farad(words[3])
        elif words[0][0] == "x" and len(words) > 6 and net(words[2]) in wanted:
            size = dict(word.split("=") for word in words[6:] if "=" in word)
            gates[net(words[2])].add(words[2])
            load[words[2]] = load.get(words[2], 0) + float(size["w"]) * float(size["l"]) * GATE_FF * 1e-15
    out = {}
    for pin in wanted:
        nodes = sorted({node for edge in edges[pin] for node in edge[:2]} - {pin})
        index = {node: i for i, node in enumerate(nodes)}
        if not gates[pin] or not gates[pin] <= {pin, *nodes}:
            raise ToolError(f"{pin}: a gate without a wire to the pin")
        if gates[pin] == {pin}:  # Magic leaves out the resistance of short wires
            out[pin] = 0.0
            continue
        g = np.zeros((len(nodes), len(nodes)))
        for a, b, ohm in edges[pin]:
            for one, other in ((a, b), (b, a)):
                if one in index:
                    g[index[one], index[one]] += 1 / ohm
                    if other in index:
                        g[index[one], index[other]] -= 1 / ohm
        delay = np.linalg.solve(g, np.array([load.get(node, 0) for node in nodes]))
        out[pin] = max(float(delay[index[node]]) for node in gates[pin] - {pin}) * 1e9
    return out


UNITS = {"a": 1e-18, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6}


def farad(text: str) -> float:
    return float(text[:-1]) * UNITS[text[-1]] if text[-1] in UNITS else float(text)
