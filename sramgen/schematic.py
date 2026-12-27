"""Schematics for xschem, drawn from a SPICE netlist: python -m sramgen.schematic --help

Every circuit becomes a sheet (.sch) and a symbol (.sym), from the whole memory down to the transistors. What is connected
comes from the netlist alone. Only the places on the sheets are chosen here, and the router of the layout (sramgen/route.py)
draws the wires: two nets may cross, but never share a point. Coordinates are steps of a grid with y upwards.
"""
import argparse
import re
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .data import check
from .route import route
from .verify.common import ToolError, make_dir, require_file

STEP = 20  # xschem units
MARGIN = 5  # free grid steps around the symbols
LEFT, RIGHT, UP, DOWN = (-1, 0), (1, 0), (0, 1), (0, -1)
HEAD = "v {{xschem version=3.4.5 file_version=1.2}}\nG {{}}\nK {{{}}}\nV {{}}\nS {{}}\nE {{}}\n"


# The netlist

@dataclass
class Subcircuit:
    name: str
    ports: list
    items: list = field(default_factory=list)  # (name, nets, cell or model, {parameter: text})


def read_netlist(spice: Path) -> dict:
    found, inside = {}, None
    for line in Path(spice).read_text().replace("\n+", " ").splitlines():
        words = line.split()
        if not words or words[0][0] == "*":
            continue
        if words[0].lower() == ".subckt":
            inside = found[words[1]] = Subcircuit(words[1], [w for w in words[2:] if "=" not in w])
        elif words[0].lower() == ".ends":
            inside = None
        elif inside and words[0][0] in "xX":
            plain = [w for w in words[1:] if "=" not in w]
            inside.items.append((words[0], plain[:-1], plain[-1], dict(w.split("=") for w in words[1:] if "=" in w)))
        elif words[0].lower() != ".end":
            raise ValueError(f"{spice}: cannot draw {line[:60]}")
    return found


def is_supply(net: str) -> bool:
    return net.lower().startswith(("vdd", "gnd", "vpwr", "vgnd", "vpb", "vnb"))


@dataclass(frozen=True)
class Transistor:
    kind: str  # n or p
    drain: str
    gate: str
    source: str
    body: str
    model: str
    width: str
    length: str
    number: int  # in parallel


def transistors_of(circuit: Subcircuit) -> list:
    count = Counter()
    for _, nets, model, size in circuit.items:
        if "fet" not in model:
            raise ValueError(f"{circuit.name}: {model} is no transistor")
        count["p" if "pfet" in model else "n", *nets, model, size["w"], size["l"]] += 1
    return [Transistor(*device, number) for device, number in count.items()]


@dataclass(frozen=True)
class Gate:
    """An inverter with one input, a NAND with more."""
    inputs: tuple
    output: str
    n: Transistor  # one of each kind, for the sizes
    p: Transistor

    @property
    def number(self) -> int:
        return self.p.number


def gates_of(circuit: Subcircuit) -> list:
    """The inverters and NANDs that all transistors of the circuit form."""
    devices, out = transistors_of(circuit), []
    pull_up = defaultdict(list)
    for device in devices:
        if device.kind == "p":
            pull_up[device.drain].append(device)
    above = defaultdict(list)
    for device in devices:
        if device.kind == "n":
            above[device.source, device.gate].append(device)

    def chains(below, gates, output):
        """Every way of NFETs with these gates from `below` up to `output`."""
        if not gates:
            return [[]] if below == output else []
        return [[d, *rest] for d in above[below, gates[0]] for rest in chains(d.drain, gates[1:], output)]

    used = 0
    for output, ps in pull_up.items():
        found = chains("gnd", [p.gate for p in ps], output)
        if len(found) != 1 or any(p.source != "vdd" or p.number != n.number for p, n in zip(ps, found[0])):
            raise ValueError(f"{circuit.name}: {output} is not a NAND")
        chain = found[0]
        same = [{(d.body, d.model, d.width, d.length, d.number) for d in group} for group in (chain, ps)]
        if any(len(kinds) > 1 for kinds in same):
            raise ValueError(f"{circuit.name}: {output} has transistors of several sizes")
        out.append(Gate(tuple(p.gate for p in ps), output, chain[0], ps[0]))
        used += 2 * len(ps)
    if used != len(devices):
        raise ValueError(f"{circuit.name}: some transistors belong to no gate")
    return out


def _split(net: str) -> tuple:
    """What stands before the last number of the net, the number, and what stands after it."""
    match = re.fullmatch(r"(.*?)(\d+)(\D*)", net)
    return (match[1], int(match[2]), match[3]) if match else (net, None, "")


def bus(nets: list) -> str:
    """What xschem calls these nets together. With .. it writes the numbers without brackets."""
    parts, i = [], 0
    while i < len(nets):
        same = next((k for k in range(i, len(nets)) if nets[k] != nets[i]), len(nets)) - i
        if same > 1:
            parts.append(f"{same}*{nets[i]}")
            i += same
            continue
        stem, first, end = _split(nets[i])
        following = _split(nets[i + 1]) if i + 1 < len(nets) else ("", None, "")
        step = following[1] - first if first is not None and following[::2] == (stem, end) else 0
        k = i
        while step > 0 and k + 1 < len(nets) and _split(nets[k + 1]) == (stem, first + (k + 1 - i) * step, end):
            k += 1
        last = first + (k - i) * step if step else first
        if k == i:
            parts.append(nets[i])
        elif end == "]":
            parts.append(f"{stem}{first}:{last}]" if step == 1 else ",".join(nets[i:k + 1]))
        else:
            parts.append(f"{stem}[{first}..{last}{f'..{step}' if step > 1 else ''}]{end}")
        i = k + 1
    return ",".join(parts)


def vector(items: list) -> tuple:
    """Name and nets of one instance that stands for `items`, which differ only in their number."""
    if len({(cell, *sorted(size.items())) for _, _, cell, size in items}) != 1:
        raise ValueError(f"{items[0][0]}: not all of one kind")
    return bus([name for name, *_ in items]), [nets[0] if len({*nets}) == 1 else bus(list(nets)) for nets in zip(*(nets for _, nets, *_ in items))]


# Symbols and sheets

@dataclass
class Symbol:
    name: str
    head: str  # what xschem has to know: type, format and template
    pins: list  # (name, place, direction towards the symbol, in, out or inout)
    lines: list
    circles: list = field(default_factory=list)
    texts: list = field(default_factory=list)  # (x, y, text, -1 at its right end, 0 in the middle or 1 at its left end, size)
    closed: tuple = (0, 0, 0, 0)  # no wire runs in x0, y0, x1, y1
    groups: dict = field(default_factory=dict)  # pin -> the ports it stands for, if it is a bus

    def write(self, folder: Path) -> None:
        out = [HEAD.format(self.head)]
        for line in self.lines:
            out += [f"L 4 {_at(*a)} {_at(*b)} {{}}\n" for a, b in zip(line, line[1:])]
        for x, y, radius in self.circles:
            out.append(f"A 4 {_at(x, y)} {STEP * radius:g} 0 360 {{}}\n")
        for name, (x, y), _, way in self.pins:
            px, py = STEP * x, -STEP * y
            out.append(f"B 5 {px - 2.5:g} {py - 2.5:g} {px + 2.5:g} {py + 2.5:g} {{name={name} dir={way}}}\n")
        out += [_text(*text) for text in self.texts]
        (folder / f"{self.name}.sym").write_text("".join(out), encoding="utf-8", newline="\n")


def _at(x, y) -> str:
    return f"{STEP * x:g} {-STEP * y:g}"


def _text(x, y, text, side, size, layer=None) -> str:
    where = {-1: "vcenter=true", 0: "hcenter=true vcenter=true", 1: "vcenter=true"}[side]
    return f"T {{{text}}} {_at(x, y)} 0 {1 if side < 0 else 0} {size:g} {size:g} {{{where}{f' layer={layer}' if layer else ''}}}\n"


# Quarter turns clockwise and mirroring before them, as xschem counts them: gate on the left, on the right, up or down. A
# capital letter also exchanges the upper and the lower end.
TURNS = {"l": (0, 0), "r": (0, 1), "u": (1, 0), "d": (1, 1), "L": (2, 1), "R": (2, 0), "U": (3, 1), "D": (3, 0)}


def _turned(turn: str, x, y) -> tuple:
    quarters, mirrored = TURNS[turn]
    x = -x if mirrored else x
    for _ in range(quarters):
        x, y = y, -x
    return x, y


class Sheet:
    """Symbols on a grid. After `join`, `wires` maps each net to straight lines ((x, y), (x, y)). A net name can be a bus."""

    def __init__(self, name: str, note: str = ""):
        self.name, self.note = name, note
        self.pins = []  # (net, place, direction towards the symbol)
        self.instances, self.ports, self.alone, self.texts, self.closed = [], {}, set(), [], set()
        self.wires = {}

    def pin(self, net: str, place: tuple, towards: tuple) -> None:
        self.pins.append((net, place, towards))

    def place(self, symbol: Symbol, name: str, nets: dict, x: int, y: int, turn: str = "l", **values) -> None:
        self.instances.append((f"{symbol.name}.sym", x, y, turn, {"name": name, **values}))
        for pin, at, towards, _ in symbol.pins:
            (dx, dy), towards = _turned(turn, *at), _turned(turn, *towards)
            at, net = (x + dx, y + dy), nets[pin]
            if "*" in net:
                self.label(net, at, towards)
            elif is_supply(net):
                self.supply(net, at, towards)
            else:
                self.pin(net, at, towards)
        x0, y0, x1, y1 = symbol.closed
        (ax, ay), (bx, by) = _turned(turn, x0, y0), _turned(turn, x1, y1)
        self.closed |= {(x + i, y + j) for i in range(min(ax, bx), max(ax, bx) + 1) for j in range(min(ay, by), max(ay, by) + 1)}

    def supply(self, net: str, place: tuple, towards: tuple) -> None:
        """A supply gets a symbol at every pin and no wires. It points away from the pin."""
        high = net.lower().startswith(("vdd", "vp"))
        turn = "l" if towards in (DOWN, UP) else "u"
        if (towards in (DOWN, LEFT)) != high:
            turn = turn.upper()
        self.instances.append(("supply_high.sym" if high else "supply_low.sym", *place, turn, {"lab": net}))
        (x, y), (dx, dy) = place, towards
        self.closed |= {(x, y), (x - dx, y - dy)}

    def label(self, net: str, place: tuple, towards: tuple) -> None:
        """Join by name instead of by a wire, for a bus of several nets."""
        self.instances.append(("devices/lab_pin.sym", *place, {RIGHT: "l", LEFT: "r", UP: "d", DOWN: "u"}[towards], {"lab": net}))
        self.closed |= {place, (place[0] - towards[0], place[1] - towards[1])}

    def port(self, net: str, place: tuple, towards: tuple, alone: bool = False) -> None:
        """A pin of the whole circuit. `towards` points away from the circuit."""
        self.pin(net, place, towards)
        self.ports[net] = place, towards
        self.closed.add((place[0] + towards[0], place[1] + towards[1]))
        if alone:
            self.alone.add(net)

    def join(self) -> "Sheet":
        spots = [place for _, place, _ in self.pins] + [*self.closed]
        low = [min(p[k] for p in spots) - MARGIN for k in (0, 1)]
        size = tuple(max(p[k] for p in spots) + MARGIN - low[k] + 1 for k in (0, 1))
        terminals = defaultdict(list)
        for net, (x, y), _ in self.pins:
            terminals[net].append([(layer, x - low[0], y - low[1]) for layer in (0, 1)])
        single = sorted(net for net, places in terminals.items() if len(places) < 2 and net not in self.alone)
        if single:
            raise ValueError(f"{self.name}: nothing to join {', '.join(single)} to")
        blocked = {(layer, x - low[0], y - low[1]) for x, y in self.closed for layer in (0, 1)}
        blocked -= {node for places in terminals.values() for place in places for node in place}
        for net, path in route({net: p for net, p in terminals.items() if len(p) > 1}, blocked, size).items():
            nodes = path | {node for group in terminals[net] for node in group}
            steps = {((x + low[0], y + low[1]), (x + (layer == 0) + low[0], y + (layer == 1) + low[1])) for layer, x, y in nodes
                     if (layer, x + (layer == 0), y + (layer == 1)) in nodes}
            self.wires[net] = _straight(steps)
        return self

    def write(self, folder: Path, supplies=(), symbol: Symbol = None) -> None:
        """With `supplies`, they become pins of the sheet. The sheet of another circuit gets them from its symbol. xschem wants
        the pins of `symbol` with the same names on the sheet. Where the symbol has a bus and the sheet its nets, or the other
        way round, the pins of the symbol stand alone and the names do the connecting."""
        out, number = [HEAD.format("")], 0
        for net, lines in self.wires.items():
            out += [f"N {_at(*a)} {_at(*b)} {{lab={net}}}\n" for a, b in lines]
        for file, x, y, turn, values in self.instances:
            if "name" not in values:
                number += 1
                values = {"name": f"l{number}", **values}
            turns, mirrored = TURNS[turn]
            out.append(f"C {{{file}}} {_at(x, y)} {turns} {mirrored} {{{' '.join(f'{k}={_quoted(v)}' for k, v in values.items())}}}\n")
        ways = {name: way for name, _, _, way in symbol.pins} if symbol else {}
        kinds = {"in": "ipin", "out": "opin", "inout": "iopin"}
        for net, (place, towards) in self.ports.items():
            number += 1
            if symbol and net not in ways:
                turns, mirrored = TURNS[{RIGHT: "r", LEFT: "l", UP: "u", DOWN: "d"}[towards]]
                out.append(f"C {{devices/lab_pin.sym}} {_at(*place)} {turns} {mirrored} {{name=p{number} lab={net}}}\n")
                continue
            way = ways.get(net, {LEFT: "in", RIGHT: "out"}.get(towards, "inout"))
            # An ipin has its wire on the right, the two others on the left
            turns, mirrored = {LEFT: (0, 0), RIGHT: (0, 1), UP: (1, 0), DOWN: (3, 0)}[towards]
            if way != "in":
                turns, mirrored = {LEFT: (0, 1), RIGHT: (0, 0), UP: (3, 0), DOWN: (1, 0)}[towards]
            out.append(f"C {{devices/{kinds[way]}.sym}} {_at(*place)} {turns} {mirrored} {{name=p{number} lab={net}}}\n")
        for net, lines in self.wires.items():
            if net not in self.ports:
                a, b = max(lines, key=lambda line: (line[0][1] == line[1][1], abs(line[1][0] - line[0][0]) + abs(line[1][1] - line[0][1])))
                number += 1
                out.append(f"C {{devices/lab_wire.sym}} {_at(*(a if a[1] == b[1] else b))} 0 1 {{name=l{number} lab={net}}}\n")
        spots = [p for lines in self.wires.values() for line in lines for p in line] + [*self.closed]
        left, bottom, top = min(x for x, _ in spots), min(y for _, y in spots), max(y for _, y in spots)
        for i, net in enumerate(supplies):
            out.append(f"C {{devices/iopin.sym}} {_at(left + 4 * i, bottom - 4)} 0 0 {{name=s{i} lab={net}}}\n")
        for i, net in enumerate(net for net in ways if net not in self.ports):
            out.append(f"C {{devices/{kinds[ways[net]]}.sym}} {_at(left - 12, top - 2 * i)} 0 0 {{name=b{i} lab={net}}}\n")
        out.append(_text(left, top + 4, f"{self.name}  {self.note}".strip(), 1, 0.5))
        out += [_text(*text) for text in self.texts]
        (folder / f"{self.name}.sch").write_text("".join(out), encoding="utf-8", newline="\n")


def _quoted(value) -> str:
    return f'"{value}"' if " " in str(value) else str(value)


def _straight(steps: set) -> list:
    """Join steps of the grid that follow each other in one direction, but end a line wherever three or more meet. xschem
    takes crossing lines for connected only where one of them ends."""
    arms = Counter(place for step in steps for place in step)
    lines = []
    for k in (0, 1):
        for a, b in sorted((s for s in steps if s[0][1 - k] == s[1][1 - k]), key=lambda s: (s[0][1 - k], s[0][k])):
            if lines and lines[-1][1] == a and lines[-1][0][1 - k] == b[1 - k] and arms[a] < 3:
                lines[-1] = (lines[-1][0], b)
            else:
                lines.append((a, b))
    return lines


def _supplies(high: bool) -> Symbol:
    s = 1 if high else -1
    lines = [[(0, 0), (0, s)], [(-0.8, s), (0.8, s)]] + ([] if high else [[(-0.5, -1.25), (0.5, -1.25)], [(-0.2, -1.5), (0.2, -1.5)]])
    return Symbol(f"supply_{'high' if high else 'low'}", 'type=label\nformat="*.alias @lab"\ntemplate="name=l1 lab=net"',
                  [("p", (0, 0), (0, -s), "inout")], lines, texts=[(1, s, "@lab", 1, 0.2)])


def _transistor(kind: str) -> Symbol:
    """The gate is on the left. A PFET has its source above, an NFET its drain."""
    up, down = ("d", "s") if kind == "n" else ("s", "d")
    ends = {up: (up, (0, 2), DOWN, "inout"), down: (down, (0, -2), UP, "inout")}
    return Symbol(f"{kind}fet", f'type={kind}mos\nformat="@name @pinlist @body @model w=@w l=@l m=@m"\n'
                  f'template="name=X1 model={kind}fet w=1 l=1 m=1 body=net size=1/1"\nextra="body"',
                  [ends["d"], ("g", (-2, 0), RIGHT, "inout"), ends["s"]],
                  [[(0, 2), (0, 1), (-0.6, 1), (-0.6, -1), (0, -1), (0, -2)], [(-0.95, 1), (-0.95, -1)],
                   [(-2, 0), (-1.35 if kind == "p" else -0.95, 0)]],
                  [(-1.15, 0, 0.2)] if kind == "p" else [], [(0.25, 0, "@size", 1, 0.2)], (-1, -1, 1, 1))


BASIC = {"n": _transistor("n"), "p": _transistor("p"), True: _supplies(True), False: _supplies(False)}


def _subcircuit(supplies: list) -> str:
    """How xschem writes an instance. The supplies are no pins but values of the instance, so they need no wires."""
    nets = "".join(f" @{net}" for net in supplies)
    return (f'type=subcircuit\nformat="@name @pinlist{nets} @symname"\n'
            f'template="name=x1{"".join(f" {net}={net}" for net in supplies)}"\nextra="{" ".join(supplies)}"')


# Circuits of transistors

def _micrometres(text: str) -> float:
    """The foundry's netlists have sizes like 420000u, which its models take for picometres."""
    return float(text[:-1]) * 1e-6 if text[-1] == "u" else float(text)


SIDES = {"l": LEFT, "r": RIGHT, "u": UP, "d": DOWN}


def _mux_places() -> list:
    return [place for column in range(4) for side in (0, 1) for x in [28 * column + 14 * side] for place in ((x, 0, "L"), (x + 5, 0, "r"))]


def _nand_places(x: int, y: int) -> list:
    """Two PFETs side by side above two NFETs in series."""
    return [(x - 4, y + 7, "l"), (x + 4, y + 7, "r"), (x, y, "l"), (x, y - 5, "l")]


def _precharge_places(columns: int) -> list:
    return [place for c in range(columns) for place in ((22 * c, 0, "l"), (22 * c + 10, 0, "r"), (22 * c + 5, -7, "u"))]


# Place of every transistor in the order of the netlist, and of every pin with its side of the circuit
CELLS = {
    "precharge": {"places": _precharge_places(4), "ports": {"pre_b": (-7, 6, "l"), **{
        f"{side}_{c}": (22 * c + 10 * i, -13, "d") for c in range(4) for i, side in enumerate(("bl", "br"))}}},
    "replica_end": {"places": [*_precharge_places(2), (-10, -8, "l")], "ports": {"pre_b": (-7, 6, "l"), "rwe": (-17, -8, "l"), **{
        f"{side}_{c}": (22 * c + 10 * i, -13, "d") for c in range(2) for i, side in enumerate(("bl", "br"))}}},
    "mux": {"places": _mux_places(), "ports": {
        **{f"sel_{c}{s}": (-8, 13 + 2 * (2 * c + i), "l") for c in range(4) for i, s in enumerate(("", "_b"))},
        **{f"{side}_{c}": (28 * c + 14 * i + 2, 31, "u") for c in range(4) for i, side in enumerate(("bl", "br"))},
        "dbl": (110, -7, "r"), "dbr": (110, -10, "r")}},
    "sense": {"places": [(-8, 24, "l"), (8, 24, "r"), (0, 18, "u"), (-8, 11, "l"), (8, 11, "r"), (-5, 1, "r"), (5, 1, "l"),
                         (-5, -8, "r"), (5, -8, "l"), (0, -16, "l"), (20, -5, "l"), (20, 1, "l"), (-20, -5, "r"), (-20, 1, "r")],
              "ports": {"pre_d_b": (-28, 21, "l"), "se": (-28, -16, "l"), "dbl": (-5, 30, "u"), "dbr": (5, 30, "u"),
                        "out": (27, -2, "r"), "out_b": (-27, -2, "l")}},
    "hold": {"places": [*_nand_places(0, 24), *_nand_places(0, 0), *_nand_places(24, 24), *_nand_places(24, 0), (42, 0, "l"), (42, 7, "l")],
             "ports": {"se": (-14, 12, "l"), "out": (-14, 26, "l"), "out_b": (-14, 2, "l"), "dout": (49, 4, "r")}},
    "write": {"places": [(0, 3, "l"), (0, 9, "l"), (16, 29, "l"), (16, 24, "l"), (13, 17, "l"), (20, 17, "r"),
                         (16, 9, "l"), (16, 4, "l"), (13, -3, "l"), (20, -3, "r"), (32, 17, "l"), (32, -3, "l")],
              "ports": {"we_b": (-8, 29, "l"), "din": (-8, 6, "l"), "dbl": (39, 21, "r"), "dbr": (39, 1, "r")}},
    "row_nand": {"places": [(-4, 7, "l"), (4, 7, "r"), (0, -5, "l"), (0, 0, "l")],
                 "ports": {"a": (-11, -5, "l"), "b": (-11, 0, "l"), "y": (11, 3, "r")}},
    "row_drive": {"places": [(0, 6, "l"), (0, 0, "l")], "ports": {"a": (-7, 3, "l"), "y": (6, 3, "r")}},
}


def _gate_drawing(inputs: int) -> dict:
    """An inverter or a NAND, with the transistors in the order of _gate_circuit: PFETs side by side, NFETs in series."""
    right = 10 * (inputs - 1)
    return {"places": [*((10 * i, 7, "l") for i in range(inputs)), *((0, 5 * (i - inputs + 1), "l") for i in range(inputs))],
            "ports": {**{"abcdefgh"[i]: (-7, 5 * (i - inputs + 1), "l") for i in range(inputs)}, "y": (right + 6, 3, "r")}}


def cell_sheet(circuit: Subcircuit, drawing: dict) -> Sheet:
    """`drawing` has the places, the ports and, if there are better ones, the names of inner nets."""
    devices, names = transistors_of(circuit), drawing.get("names", {})
    if len(devices) != len(drawing["places"]):
        raise ValueError(f"{circuit.name}: {len(devices)} transistors, but places for {len(drawing['places'])}")
    wanted = {net for net in circuit.ports if not is_supply(net)}
    if wanted != {*drawing["ports"]}:
        raise ValueError(f"{circuit.name}: {', '.join(sorted(wanted ^ {*drawing['ports']}))} drawn or a pin, but not both")
    sheet, used = Sheet(circuit.name, "width/length in um"), Counter(net for d in devices for net in (d.drain, d.gate, d.source))
    for i, (d, (x, y, turn)) in enumerate(zip(devices, drawing["places"])):
        if turn in "lr" and is_supply(d.drain) and not is_supply(d.source):  # the netlist has the two ends the other way round
            turn = turn.upper()
        size = f"{_micrometres(d.width):g}/{_micrometres(d.length):g}" + (f" x{d.number}" if d.number > 1 else "")
        sheet.place(BASIC[d.kind], f"X{i}", {"d": names.get(d.drain, d.drain), "g": names.get(d.gate, d.gate), "s": names.get(d.source, d.source)},
                    x, y, turn, model=d.model, w=d.width, l=d.length, m=d.number, body=d.body, size=size)
    for net, (x, y, side) in drawing["ports"].items():
        sheet.port(net, (x, y), SIDES[side], alone=not used[net])
    return sheet.join()


# Blocks of gates

def _length(gate: Gate) -> float:
    return _micrometres(gate.n.length)


def _gate_circuit(name: str, gate: Gate) -> Subcircuit:
    """The gate as a circuit of its own, with inputs a, b, ... and output y."""
    pins = "abcdefgh"[:len(gate.inputs)]
    items, below = [], "gnd"
    for kind, device in (("p", gate.p), ("n", gate.n)):
        for i, pin in enumerate(pins):
            above = "y" if kind == "p" or i == len(pins) - 1 else f"y_s{i}"
            nets = ["y", pin, "vdd", "vdd"] if kind == "p" else [above, pin, below, "gnd"]
            below = above if kind == "n" else below
            items += [(f"X{kind}{i}_{j}", nets, device.model, {"w": device.width, "l": device.length}) for j in range(device.number)]
    return Subcircuit(name, [*pins, "y", "vdd", "gnd"], items)


def _gate_symbol(name: str, gate: Gate, note: str) -> Symbol:
    half = len(gate.inputs) - 1
    pins = [("abcdefgh"[i], (-2, half - 2 * i), RIGHT, "in") for i in range(half + 1)] + [("y", (2, 0), LEFT, "out")]
    lines = [[(-2, half - 2 * i), (-1, half - 2 * i)] for i in range(half + 1)] + [[(1.6, 0), (2, 0)]]
    if half:
        reach = half + 0.6
        lines += [[(0.2, -reach), (-1, -reach), (-1, reach), (0.2, reach)],
                  [(0.2 + (1 - (k / 8) ** 2) ** 0.5, reach * k / 8) for k in range(-8, 9)]]
    else:
        lines.append([(-1, -1), (-1, 1), (1.2, 0), (-1, -1)])
    top = max(half, 1)
    return Symbol(name, _subcircuit(["vdd", "gnd"]), pins, lines, [(1.4, 0, 0.2)], [(0, top + 1.1, note, 0, 0.2)] if note else [],
                  (-1, -top, 1, top + bool(note)))


def _spread(wanted: list, heights: list) -> list:
    """Places in the given order, close to the wanted ones, without overlap."""
    groups = []  # [sum of offsets wanted, number, height]
    for want, height in zip(wanted, heights):
        groups.append([want - height / 2, 1, height])
        while len(groups) > 1:
            (s1, n1, h1), (s2, n2, h2) = groups[-2:]
            if s1 / n1 + h1 <= s2 / n2:
                break
            groups[-2:] = [[s1 + s2 - n2 * h1, n1 + n2, h1 + h2]]
    places, i = [], 0
    for total, number, _ in groups:
        at = total / number
        for height in heights[i:i + number]:
            places.append(round(at + height / 2))
            at += height
        i += number
    return places


def _families(gates: list) -> dict:
    """Output -> outputs of the gates that do the same for another number, like the NANDs of a decoder."""
    families = defaultdict(list)
    for gate in gates:
        families[re.sub(r"\d+", "#", gate.output), len(gate.inputs)].append(gate)
    return {gate.output: [g.output for g in family] for family in families.values() for gate in family
            if not {g.output for g in family} & {net for g in family for net in g.inputs}}  # not a chain


def _levels(inputs: list, gates: list, families: dict) -> dict:
    least = {}
    while True:
        level, made = {}, dict.fromkeys(inputs, 0)
        for gate in gates:  # a signal from a later gate is feedback and does not count
            before = max((made[net] for net in gate.inputs if net in made), default=0)
            level[gate.output] = made[gate.output] = max(1 + before, least.get(gate.output, 0))
        aligned = {net: max(level[other] for other in family) for net, family in families.items()}
        if all(level[net] == at for net, at in aligned.items()):
            return level
        least = aligned


def block_sheet(circuit: Subcircuit, symbols: dict) -> Sheet:
    """The gates of a decoder or of the control, each behind the ones that drive it. `symbols` maps each output to its gate's symbol."""
    for gap in (3, 5, 8, 12):
        try:
            return _block_sheet(circuit, symbols, gap)
        except ValueError as exc:
            problem = exc
    raise problem


def _block_sheet(circuit: Subcircuit, symbols: dict, gap: int) -> Sheet:
    gates = gates_of(circuit)
    driven = {gate.output for gate in gates}
    inputs, outputs = ([net for net in circuit.ports if not is_supply(net) and (net in driven) == way] for way in (False, True))
    families = _families(gates)
    level = _levels(inputs, gates, families)
    for gate in reversed(gates):  # gates that only take inputs of the block stand next to the ones they drive
        users = [level[g.output] for g in gates if gate.output in g.inputs and level[g.output] > level[gate.output]]
        if users and {*gate.inputs} <= {*inputs}:
            level[gate.output] = min(users) - 1

    last = max(level.values()) + 1
    columns = [[] for _ in range(last + 1)]
    columns[0] = [(net, ()) for net in inputs]
    for gate in gates:
        columns[level[gate.output]].append((gate.output, gate.inputs))
    columns[last] = [(net, (net,)) for net in outputs]
    height, y = {}, {}
    for i, column in enumerate(columns):
        wanted = {}
        for k, (net, ins) in enumerate(column):
            height[i, net] = max(2 * len(ins) - 1, 3) + gap if 0 < i < last else 3
            known = [y[n] for n in ins if n in y]
            wanted[net] = sum(known) / len(known) if known else -10 * k
        for net, ins in column:
            if len(ins) > 1 and len(families.get(net, ())) > 1:  # in the order of their numbers
                wanted[net] = sum(sum(y[n] for n in some) / len(some) for other, some in column if other in families[net]) / len(families[net])
        listed = [net for net, _ in column]
        order = sorted(listed, key=lambda net: (wanted[net], -listed.index(net)))  # equal wishes: from the top down
        for net, place in zip(order, _spread([wanted[n] for n in order], [height[i, n] for n in order])):
            y[net if i < last else (net, "port")] = place

    sheet, x = Sheet(circuit.name, "xN: N times the smallest drive, L: length of a longer gate in um"), 0
    by_output = {gate.output: gate for gate in gates}
    for i, column in enumerate(columns):
        if i:
            turning = {net for _, ins in column for net in ins} | {net for net, _ in columns[i - 1]}
            x += 5 + min(len(turning), 14)
        for net, _ in column:
            if i == 0:
                sheet.port(net, (x, y[net]), LEFT)
            elif i == last:
                sheet.port(net, (x, y[net, "port"]), RIGHT)
            else:
                sheet.place(symbols[net], f"x{net}", dict(zip("abcdefgh", by_output[net].inputs)) | {"y": net}, x, y[net], vdd="vdd", gnd="gnd")
    return sheet.join()


# Circuits of circuits

def like(circuit: Subcircuit, pattern: str) -> list:
    """The ports of the circuit of this form, # being a number, in the order of the numbers."""
    form = re.compile(re.escape(pattern).replace(r"\#", r"(\d+)"))
    return sorted((port for port in circuit.ports if form.fullmatch(port)), key=lambda port: [int(n) for n in form.fullmatch(port).groups()])


def box(circuit: Subcircuit, note: str = "", left=(), right=(), up=(), down=(), size=(0, 0), ways={}) -> Symbol:
    """A rectangle with its lower left corner at 0. Each side lists pins from the top down or from left to right, and each pin is
    a port or a list of them. Pins on the left are inputs and those on the right outputs, unless `ways`
    says in, out or inout."""
    sides = {side: [[pin] if isinstance(pin, str) else [*pin] for pin in pins] for side, pins in ((LEFT, left), (RIGHT, right), (UP, up), (DOWN, down))}
    listed = [port for pins in sides.values() for pin in pins for port in pin]
    supplies = [port for port in circuit.ports if is_supply(port)]
    if sorted(listed) != sorted({*circuit.ports} - {*supplies}):
        raise ValueError(f"{circuit.name}: {', '.join(sorted({*listed} ^ ({*circuit.ports} - {*supplies})))} drawn or a pin, but not both")
    reach = [max((round(0.35 * len(bus(pin)) + 0.5) for pin in sides[side]), default=0) for side in (LEFT, RIGHT)]
    lines = [*filter(None, note.split("\n")), circuit.name]
    w = max(size[0], sum(reach) + round(0.35 * max(len(line) for line in lines)) + 2, 4 * max(len(sides[UP]), len(sides[DOWN])) + 2)
    h = max(size[1], 2 * max(len(sides[LEFT]), len(sides[RIGHT])) + 2, 2 * len(lines) + 2 * bool(sides[UP]) + 2 * bool(sides[DOWN]) + 1)
    pins, strokes, texts = [], [[(0, 0), (w, 0), (w, h), (0, h), (0, 0)]], [(0, h + 0.6, "@name", 1, 0.2)]
    for (dx, dy), groups in sides.items():
        for i, group in enumerate(groups):
            part = (i + 1) / (len(groups) + 1)
            edge = (0 if dx < 0 else w, h - round(h * part)) if dx else (round(w * part), h if dy > 0 else 0)
            place = edge[0] + dx, edge[1] + dy
            name = bus(group)
            pins.append((name, place, (-dx, -dy), ways.get(name) or {LEFT: "in", RIGHT: "out"}.get((dx, dy), "inout")))
            strokes.append([place, edge])
            texts.append((edge[0] - 0.4 * dx, edge[1] - 0.7 * dy, name, -dx, 0.2))
    for i, line in enumerate(lines):
        texts.append(((w + reach[0] - reach[1]) / 2, h / 2 + 1.3 * ((len(lines) - 1) / 2 - i), line, 0, 0.3 if i < len(lines) - 1 else 0.2))
    return Symbol(circuit.name, _subcircuit(supplies), pins, strokes, [], texts, (0, 0, w, h), {bus(pin): pin for pins in sides.values() for pin in pins})


def put(sheet: Sheet, symbol: Symbol, circuit: Subcircuit, items: list, x: int, y: int) -> dict:
    """Place one instance for all of `items`. Returns the place of each pin."""
    by_port = [dict(zip(circuit.ports, nets)) for _, nets, *_ in items]
    nets = {}
    for name, *_ in symbol.pins:
        group = symbol.groups.get(name, [name])
        each = [[nets_of[port] for port in group] for nets_of in by_port]
        if all(some == each[0] for some in each):  # xschem gives a net or bus that all share to each of them
            each = each[:1]
        nets[name] = bus([net for some in each for net in some])
    values = {}
    for port in circuit.ports:
        if is_supply(port):
            found = {nets_of[port] for nets_of in by_port}
            if len(found) != 1:
                raise ValueError(f"{sheet.name}: {items[0][0]} and others have several nets on {port}")
            values[port] = found.pop()
    sheet.place(symbol, vector(items)[0], nets, x, y, **values)
    return {name: (x + place[0], y + place[1]) for name, place, *_ in symbol.pins}


def _columns_sheet(circuit: Subcircuit, circuits: dict, symbols: dict, base) -> Sheet:
    """One box for all groups of four columns, from the bitlines at the top down."""
    parts = defaultdict(list)
    for item in circuit.items:
        parts[base(item[2])].append(item)
    sheet = Sheet(circuit.name, "each box stands for one circuit in every group of four columns")
    at = {"precharge": (0, 54), "mux": (0, 28), "sense": (16, 6), "write": (-26, 6), "hold": (52, 6)}
    pins = {name: put(sheet, symbols[parts[name][0][2]], circuits[parts[name][0][2]], parts[name], *at[name]) for name in at}
    for i in range(4):
        for k, side in enumerate(("bl", "br")):
            sheet.port(bus(like(circuit, f"{side}_#")[i::4]), (82, 50 - 2 * i - k), RIGHT)
    rows = {"pre_b": ("precharge", "pre_b"), "sel_#": ("mux", None), "sel_#_b": ("mux", None), "pre_d_b": ("sense", "pre_d_b"),
            "se": ("sense", "se"), "we_b": ("write", "we_b"), "din_#": ("write", "din")}
    for i, (port, (part, pin)) in enumerate(rows.items()):
        group = like(circuit, port)
        y = pins[part][pin or bus(group)][1]
        sheet.port(bus(group), (-40, {"pre_d_b": 20, "se": 1}.get(port, y)), LEFT)
    sheet.port(bus(like(circuit, "dout_#")), (82, pins["hold"]["dout"][1]), RIGHT)
    return sheet.join()


def _rows_sheet(circuit: Subcircuit, circuits: dict, symbols: dict, base) -> Sheet:
    """A NAND and a driver for each wordline. Those with the same high line are drawn as one."""
    nands, drives = ([item for item in circuit.items if base(item[2]) == name] for name in ("row_nand", "row_drive"))
    low, high = like(circuit, "low_#"), like(circuit, "high_#")
    sheet = Sheet(circuit.name, f"each gate stands for {len(low)}, one for every low line")
    for i, net in enumerate(high):
        some = slice(i * len(low), (i + 1) * len(low))
        y = -10 * i
        put(sheet, symbols[nands[0][2]], circuits[nands[0][2]], nands[some], 10, y)
        put(sheet, symbols[drives[0][2]], circuits[drives[0][2]], drives[some], 24, y)
        sheet.port(net, (0, y - 1), LEFT)
        sheet.port(bus(drives[some.start][1][1:2] + [item[1][1] for item in drives[some][1:]]), (32, y), RIGHT)
    sheet.port(bus(low), (0, 5), LEFT)
    return sheet.join()


def _flops_sheet(circuit: Subcircuit, circuits: dict, symbols: dict, sizes: list) -> Sheet:
    sheet, first = Sheet(circuit.name, "one box for each bus"), 0
    for i, size in enumerate(sizes):
        items, y = circuit.items[first:first + size], -12 * i
        numbers = range(first, first + size)
        pins = put(sheet, symbols[items[0][2]], circuits[items[0][2]], items, 12, y)
        for side, towards, x in (("d", LEFT, 0), ("q", RIGHT, 40)):
            net = bus([f"{side}_{k}" for k in numbers])
            sheet.port(net, (x, next(place[1] for (net_, place, _) in sheet.pins if net_ == net)), towards)
        first += size
    sheet.port("clk", (0, 12), LEFT)
    return sheet.join()


def _array_sheet(circuit: Subcircuit, circuits: dict, symbols: dict) -> Sheet:
    """One box for each row of bits, and one for each row of end cells."""
    rows = defaultdict(list)
    for item in circuit.items:
        rows[item[0].rpartition("_")[0]].append(item)
    bits = [items for items in rows.values() if any(net.startswith("wl_") for net in items[0][1])]
    ends = [items for items in rows.values() if items not in bits]
    sheet = Sheet(circuit.name, f"each box stands for {len(bits[0])} cells")
    listed = [ends[0], *bits, *ends[1:]]
    stack = round(1.35 * len(listed) ** 0.5)  # boxes above each other, so that the sheet is about as wide as high
    pitch = max(symbols[items[0][2]].closed[2] for items in listed) + 20
    for i, items in enumerate(listed):
        put(sheet, symbols[items[0][2]], circuits[items[0][2]], items, pitch * (i // stack), 9 * (i % stack))
    for net, (x, y), towards in [*sheet.pins]:
        if net.startswith("wl_"):
            sheet.port(net, (x - 4, y), LEFT)
    for i, side in enumerate(("bl", "br")):
        sheet.port(bus(like(circuit, f"{side}_#")), (pitch * ((len(listed) - 1) // stack + 1) - 8 + 6 * i, -6), DOWN)
    return sheet.join()


def _replica_sheet(circuit: Subcircuit, circuits: dict, symbols: dict) -> Sheet:
    array, end = circuit.items
    sheet = Sheet(circuit.name, "the array has the bitcells of the memory; most of its wordlines are tied to ground")
    put(sheet, symbols[array[2]], circuits[array[2]], [array], 14, 24)
    put(sheet, symbols[end[2]], circuits[end[2]], [end], 14, 0)
    sheet.port("rwl", (4, 40), LEFT, alone=True)
    for net in ("pre_b", "rwe"):
        sheet.port(net, (4, next(place[1] for name, place, _ in sheet.pins if name == net)), LEFT)
    sheet.port("rbl", (48, 18), RIGHT)
    return sheet.join()


# The whole memory: column and lower end of each block, and its least size
PLACES = {"flops": (0, 0, 12, 40), "control": (1, 26, 14, 22), "row_low": (1, 58, 14, 12), "row_high": (1, 78, 14, 10),
          "column_decoder": (1, 2, 14, 12), "replica": (2, 34, 14, 14), "rows": (2, 62, 14, 14), "array": (3, 58, 26, 26), "columns": (3, 6, 26, 34)}
NOTES = {"flops": "flip-flops", "control": "control", "replica": "replica column", "row_low": "row predecoder", "row_high": "row predecoder",
         "column_decoder": "column decoder", "rows": "NAND and driver\nof each wordline", "array": "bitcell array",
         "columns": "precharge\ncolumn mux\nsense amplifier\ndata latch\nwrite driver"}


def _memory_sheet(circuit: Subcircuit, circuits: dict, symbols: dict, items: dict) -> Sheet:
    """`items` are the instances of the memory, with those of its core instead of the core."""
    width = [max(symbols[items[name][2]].closed[2] for name, place in PLACES.items() if place[0] == column) for column in range(4)]
    left = [0]
    for w, channel in zip(width, (24, 26, 22)):
        left.append(left[-1] + w + channel)
    sheet = Sheet(circuit.name, "press e on a box to see what is inside, ctrl-e to return")
    for name, (column, y, *_) in PLACES.items():
        put(sheet, symbols[items[name][2]], circuits[items[name][2]], [items[name]], left[column], y)
    flops, columns = symbols[items["flops"][2]], symbols[items["columns"][2]]
    outside = {net for net in circuit.ports if not is_supply(net)}
    for net, (x, y), towards in [*sheet.pins]:
        if x < 0 and towards == RIGHT:
            sheet.port(net, (-10, y), LEFT)
        elif x > left[3] + columns.closed[2] and towards == LEFT:
            sheet.port(net, (x + 8, y), RIGHT)
    return sheet.join()


def draw(spice, top: str, out: Path, cells: dict) -> Path:
    """Draw the memory `top` of the netlist and every circuit below it. `cells` maps the cells of the foundry to drawings like
    those in CELLS. Returns the sheet of the memory."""
    out, circuits = make_dir(out), read_netlist(spice)
    memory = circuits[top]
    base = lambda name: re.sub(r"_\d+(x\d+)?$", "", name.removeprefix(f"{top}_"))
    items = {item[0][1:]: item for item in memory.items}
    core = circuits[items.pop("core")[2]]
    outer = dict(zip(core.ports, next(item for item in memory.items if item[0] == "xcore")[1]))
    items |= {name[1:]: (name, [outer[net] for net in nets], cell, size) for name, nets, cell, size in core.items}
    if {*items} != {*PLACES}:
        raise ValueError(f"no place for {', '.join(sorted({*items} ^ {*PLACES}))}")
    symbols, sheets = {}, []

    def one(name, sheet, symbol):
        sheets.append((sheet, (), symbol))
        symbols[name] = symbol

    for name, circuit in circuits.items():  # the ones of transistors
        if any("fet" not in item[2] for item in circuit.items) or name in {items[block][2] for block in PLACES}:
            continue
        drawing = cells.get(name) or CELLS.get(base(name))
        if drawing is None:
            raise ValueError(f"no places for the transistors of {name}")
        if base(name) in ("row_nand", "row_drive"):
            symbol = _gate_symbol(name, gates_of(circuit)[0], "")
        elif base(name) in CELL_PINS:
            symbol = box(circuit, **{side: [like(circuit, pin) if "#" in pin else pin for pin in pins] for side, pins in CELL_PINS[base(name)].items()})
        else:
            symbol = box(circuit, **{side: [net for net, (x, y, letter) in sorted(drawing["ports"].items(), key=lambda port: -port[1][1])
                                            if SIDES[letter] == way] for side, way in (("left", LEFT), ("right", RIGHT), ("up", UP), ("down", DOWN))})
        one(name, cell_sheet(circuit, drawing), symbol)

    use = lambda name: circuits[items[name][2]]
    size = lambda name: PLACES[name][2:]
    ports = lambda name, *forms: [like(use(name), form) if "#" in form else form for form in forms]
    variants = {}
    shortest = min(_length(gate) for name in ("row_low", "row_high", "column_decoder", "control") for gate in gates_of(use(name)))
    for name, left, right in (("row_low", ("a#", "wl_en"), ("low_#",)), ("row_high", ("a#",), ("high_#",)),
                              ("column_decoder", ("a#",), ("sel_#", "sel_#_b")),
                              ("control", ("clk", "csb", "web", "rbl"), ("pre_b", "wl_en", "we_b", "se", "rwl", "rwe"))):
        chosen = {}
        for gate in gates_of(use(name)):
            kind = "inv" if len(gate.inputs) == 1 else f"nand{len(gate.inputs)}"
            longer = _length(gate) > shortest
            variant = f"{top}_{kind}_x{gate.number}" + (f"_l{_length(gate):g}".replace(".", "p") if longer else "")
            sizes = [(d.model, d.width, d.length, d.body) for d in (gate.n, gate.p)]
            if variant not in variants:
                variants[variant] = sizes
                note = " ".join([*([f"x{gate.number}"] if gate.number > 1 else []), *([f"L={_length(gate):g}"] if longer else [])])
                one(variant, cell_sheet(_gate_circuit(variant, gate), _gate_drawing(len(gate.inputs))), _gate_symbol(variant, gate, note))
            if variants[variant] != sizes:
                raise ValueError(f"{name}: two kinds of {variant}")
            chosen[gate.output] = symbols[variant]
        one(use(name).name, block_sheet(use(name), chosen), box(use(name), NOTES[name], ports(name, *left), ports(name, *right), size=size(name)))

    flops = use("flops")
    inside = dict(zip(flops.ports, items["flops"][1]))
    user = lambda net: next((name for name, item in items.items() if name != "flops" and net in item[1]), None)
    kinds = [(_split(inside[q])[0], user(inside[q])) for q in like(flops, "q_#")]
    starts = [i for i, kind in enumerate(kinds) if i == 0 or kind != kinds[i - 1]]
    sizes = [end - start for start, end in zip(starts, [*starts[1:], len(kinds)])]
    split = lambda side: [like(flops, f"{side}_#")[start:start + n] for start, n in zip(starts, sizes)]
    one(flops.name, _flops_sheet(flops, circuits, symbols, sizes), box(flops, NOTES["flops"], [*split("d"), "clk"], split("q"), size=size("flops")))
    rows, columns, array, replica = (use(name) for name in ("rows", "columns", "array", "replica"))
    one(rows.name, _rows_sheet(rows, circuits, symbols, base), box(rows, NOTES["rows"], ports("rows", "high_#", "low_#"), ports("rows", "wl_#"), size=size("rows")))
    one(columns.name, _columns_sheet(columns, circuits, symbols, base),
        box(columns, NOTES["columns"], ports("columns", "pre_b", "pre_d_b", "we_b", "se", "sel_#", "sel_#_b", "din_#"), ports("columns", "dout_#"),
            ports("columns", "bl_#", "br_#"), size=size("columns")))
    one(array.name, _array_sheet(array, circuits, symbols),
        box(array, NOTES["array"], ports("array", "wl_#"), down=ports("array", "bl_#", "br_#"), size=size("array")))
    small = circuits[replica.items[0][2]]
    one(small.name, _array_sheet(small, circuits, symbols),
        box(small, "replica bitcells", [like(small, "wl_#")], down=sorted(like(small, "bl_#") + like(small, "br_#"), key=lambda net: _split(net)[1]),
            ways={bus(like(small, "wl_#")): "inout"}))  # most of them are tied to ground
    one(replica.name, _replica_sheet(replica, circuits, symbols), box(replica, NOTES["replica"], ("pre_b", "rwl", "rwe", "rbl"), size=size("replica"), ways={"rbl": "out"}))

    sheets.append((_memory_sheet(memory, circuits, symbols, items), [net for net in memory.ports if is_supply(net)], None))
    for symbol in (*BASIC.values(), *symbols.values()):
        symbol.write(out)
    for sheet, *more in sheets:
        sheet.write(out, *more)
    return out / f"{top}.sch"


# Pins of the symbols of CELLS inside the columns and the replica column
CELL_PINS = {
    "precharge": {"left": ["pre_b"], "down": [f"{side}_{c}" for c in range(4) for side in ("bl", "br")]},
    "mux": {"left": ["sel_#", "sel_#_b"], "up": [f"{side}_{c}" for c in range(4) for side in ("bl", "br")], "down": ["dbl", "dbr"]},
    "sense": {"left": ["pre_d_b", "se"], "right": ["out", "out_b"], "up": ["dbl", "dbr"]},
    "hold": {"left": ["out", "out_b", "se"], "right": ["dout"]},
    "write": {"left": ["we_b", "din"], "right": ["dbl", "dbr"]},
    "replica_end": {"left": ["pre_b", "rwe"], "up": ["bl_0", "br_0", "bl_1", "br_1"]},
}


def load_drawings(path: Path) -> dict:
    """The drawings of the foundry's cells."""
    drawings = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for name, drawing in drawings.items():
        check(f"{path}: {name}", {"names": {}, **drawing}, {"places": list, "ports": dict, "names": dict})
    return drawings


def _xschem(sheet: Path, *args) -> None:
    """xschem ends with 10 after errors and also after mere warnings, such as a supply with only one pin on a sheet. It finds
    the symbols only when it starts in their folder."""
    command = ["xschem", "-x", "-q", *args, sheet.name]
    try:
        done = subprocess.run(command, cwd=sheet.parent, input="", capture_output=True, text=True, errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"xschem: {exc}") from exc
    said = done.stdout + done.stderr
    errors = [line for line in said.splitlines() if "error" in line.lower() or "missing" in line.lower()]
    if done.returncode not in (0, 10) or errors or (done.returncode == 10 and "Warning:" not in said):
        raise ToolError(f"xschem exited {done.returncode} for {sheet.name}:\n" + ("\n".join(errors) or said)[-2000:])


def netlist_of(sheet: Path, workdir: Path) -> Path:
    """What xschem writes for LVS from this sheet and the ones below."""
    sheet, workdir = require_file(sheet), make_dir(workdir)
    out = workdir / f"{sheet.stem}.spice"
    out.unlink(missing_ok=True)
    _xschem(sheet, "-n", "-s", "--tcl", "set lvs_netlist 1; set top_is_subckt 1", "-o", str(workdir))
    if "IS MISSING" in require_file(out).read_text():
        raise ToolError(f"xschem does not find a symbol of {sheet.name}")
    return out


def picture(sheet: Path, folder: Path) -> Path:
    """The sheet as xschem shows it, as SVG."""
    sheet, out = require_file(sheet), make_dir(folder) / f"{sheet.stem}.svg"
    out.unlink(missing_ok=True)
    _xschem(sheet, "--command", f"xschem zoom_full; xschem print svg {{{out}}}; exit")
    if "<text" not in require_file(out).read_text(errors="replace"):
        raise ToolError(f"xschem drew nothing of {sheet.name}")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sramgen.schematic", description="Draw the schematics of a memory for xschem from its SPICE netlist")
    parser.add_argument("netlist", type=Path, help="NAME.spice of sramgen.deliver, NAME being the name of the memory")
    parser.add_argument("--cells", type=Path, required=True, help="drawings of the foundry's cells (YAML)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pictures", action="store_true", help="also write every sheet as SVG, which needs xschem")
    args = parser.parse_args(argv)
    try:
        top = draw(args.netlist, args.netlist.stem, args.out, load_drawings(args.cells))
        if args.pictures:
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda sheet: picture(sheet, args.out / "pictures"), sorted(top.parent.glob("*.sch"))))
    except (ToolError, ValueError, KeyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {top}. This command checks nothing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
