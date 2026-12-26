"""A row of foundry flip-flops with one clock. D enters from below, Q leaves at the top."""
from dataclasses import dataclass
from pathlib import Path

import gdstk

from .assemble import _box
from .cell import add_pins, snap
from .column import StackLayout
from .data import load
from .netlist import Circuit


@dataclass(frozen=True)
class Flop:
    gds: str
    spice: str
    name: str
    ports: dict  # port of the cell -> clk, d, q, vdd or gnd
    width: float
    tap: str
    tap_width: float
    pins: dict  # clk, d, q -> [x, y]
    rails: dict  # supply -> y
    rail_width: float
    well: list


def load_flop(path: Path) -> Flop:
    return Flop(**load(Path(path).resolve(), Flop))


def build_flops(f: Flop, t, count: int, pitch: float, out_gds) -> StackLayout:
    """Each flip-flop has a tap cell on its right; rails and well run through to the next."""
    r = t.rules
    if pitch < f.width + f.tap_width:
        raise ValueError(f"a flip-flop and its tap need {f.width + f.tap_width:g}, the pitch is {pitch:g}")
    library = gdstk.read_gds(t.pdk_path(f.gds))
    cells = {c.name: c for c in library.cells if c.name in (f.name, f.tap)}
    for cell in cells.values():
        cell.flatten()
        cell.remove(*cell.labels)
    top = gdstk.Cell(f"flops_{count}")
    right, pins = snap(count * pitch), {}
    via, wide1, wide2 = r["via1_size"] / 2, r["via1_size"] / 2 + r["wire1_via1"], r["via1_size"] / 2 + r["wire2_via1"]
    end1, end2 = r["via1_size"] / 2 + r["wire1_via1_end"], r["via1_size"] / 2 + r["wire2_via1_end"]
    bus = snap(-f.rail_width / 2 - r["wire1_space"] - wide1)
    bottom, ceiling = snap(bus - wide1 - r["wire1_space"]), snap(f.rails["vdd"] + f.rail_width / 2 + r["wire1_space"])

    def contact(x, y, local):
        """Vias from the pin, or from the first metal if not `local`, up to the second metal."""
        if local:
            half = r["local_via_size"] / 2
            _box(top, t, "local_via", x - half, y - half, x + half, y + half)
        _box(top, t, "wire1", x - wide1, y - end1, x + wide1, y + end1) if local else None
        _box(top, t, "via1", x - via, y - via, x + via, y + via)
        _box(top, t, "wire2", x - wide2, y - end2, x + wide2, y + end2)

    for i in range(count):
        x0 = snap(i * pitch)
        top.add(gdstk.Reference(cells[f.name], (x0, 0)), gdstk.Reference(cells[f.tap], (snap(x0 + f.width), 0)))
        at = {net: (snap(x0 + x), y) for net, (x, y) in f.pins.items()}
        half = r["wire2_width"] / 2
        for net, (x, y) in at.items():
            contact(x, y, True)
            _box(top, t, "wire2", x - half, y, x + half, {"clk": bus, "d": bottom, "q": ceiling}[net])
            if net != "clk":
                pins[f"{net}_{i}"] = (x, y)
        contact(at["clk"][0], bus, False)
    _box(top, t, "wire1", 0, bus - wide1, right, bus + wide1)
    for y in f.rails.values():
        _box(top, t, "wire1", 0, y - f.rail_width / 2, right, y + f.rail_width / 2)
    _box(top, t, "n_well", 0, f.well[0], right, f.well[1])
    pins |= {"clk": (snap(right / 2), bus)} | {net: (snap(right / 2), y) for net, y in f.rails.items()}
    add_pins(top, pins, t)
    out = gdstk.Library()
    out.add(top, *cells.values())
    out.write_gds(out_gds)
    return StackLayout(top.name, bottom, pins)


def flop_circuit(f: Flop, t, count: int) -> Circuit:
    circuit = Circuit(f"flops_{count}", ["clk", *(f"{net}_{i}" for i in range(count) for net in ("d", "q")), "vdd", "gnd"])
    path = t.pdk_path(f.spice)
    circuit.use(path)
    order = next(line.split()[2:] for line in path.read_text().splitlines()
                 if line.lower().startswith(".subckt") and line.split()[1] == f.name)
    for i in range(count):
        nets = {"d": f"d_{i}", "q": f"q_{i}"}
        circuit.add(f"xflop_{i}", f.name, [nets.get(f.ports[port], f.ports[port]) for port in order])
    return circuit


def clock_to_output(t, gds, top: str, workdir, corner, temp, vdd, setup_ns: float, load_ff: float) -> tuple:
    """Longest delay from the clock to q_0 for a rising and a falling input that arrives `setup_ns` before the edge, in
    seconds, and the bit held after the input has changed `setup_ns` after the edge, for both. Netlist: extracted with
    capacitance."""
    from .characterize_array import _pwl
    from .verify import run_sim
    from .verify.lvs import extract, subcircuit_ports

    netlist = extract(gds, top, t, workdir, capacitance=True)
    edges = [5, 15, 25]  # the first only gives q a known value
    data = [(edges[1] - setup_ns, edges[1] + setup_ns), (edges[2] + setup_ns, edges[2] + 4)]
    lines = ["flop", f'.lib "{t.pdk_path(t.model_lib)}" {corner}', f'.include "{netlist}"', f".temp {temp}",
             f"vdd vdd 0 {vdd}", f"vclk clk 0 {_pwl([(e, e + 5) for e in edges], vdd)}", f"vd d_0 0 {_pwl(data, vdd)}",
             f"cq q_0 0 {load_ff}f", f"xflops {' '.join(subcircuit_ports(netlist, top))} {top}",
             *(f"vd{i} {port} 0 0" for i, port in enumerate(p for p in subcircuit_ports(netlist, top)
                                                           if p.startswith("d_") and p != "d_0"))]
    for name, edge, direction in (("up", edges[1], "rise"), ("down", edges[2], "fall")):
        lines += [f".meas tran {name} trig v(clk) val={vdd / 2} rise=1 td={edge - 1}n targ v(q_0) val={vdd / 2} "
                  f"{direction}=1 td={edge - 1}n", f".meas tran held_{name} find v(q_0) at={edge + 4.5}n"]
    m = run_sim("\n".join([*lines, ".tran 10p 32n", ".end", ""]), workdir)
    return max(m["up"], m["down"]), [round(m[f"held_{name}"] / vdd, 1) for name in ("up", "down")]
