"""Schematics with symbols and wires. The router of the layout (sramgen/route.py) draws the wires: two nets may cross, but
never share a point. A dot marks where wires of one net join. Every transistor, gate and pin comes from the netlist or
from the list of gates; only the places on the sheet are chosen here.
"""
import re
from collections import defaultdict

import matplotlib

from .render import transistors
from .route import route

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402

SUPPLIES = ("vdd", "gnd")
MARGIN = 5  # free grid steps around the symbols


class Sheet:
    """Symbols on a grid. After `join`, `wires` maps each net to straight lines ((x, y), (x, y)), and `dots` are the places
    where three or more lines of a net meet."""

    def __init__(self, title: str):
        self.title = title
        self.pins = []  # (net, place, direction towards the symbol)
        self.lines, self.circles, self.texts, self.closed = [], [], [], set()
        self.wires, self.dots = {}, set()

    def pin(self, net: str, place: tuple, towards: tuple) -> None:
        self.pins.append((net, place, towards))
        if net in SUPPLIES:
            (x, y), up = place, 1 if net == "vdd" else -1
            if towards != (0, -up):
                raise ValueError(f"{self.title}: {net} at {place} has to leave the symbol {'upwards' if up > 0 else 'downwards'}")
            for half, rise in ((0.8, 0),) if net == "vdd" else ((0.8, 0), (0.5, 0.25), (0.2, 0.5)):
                self.lines.append([(x - half, y + up * rise), (x + half, y + up * rise)])
            self.closed |= {(x + i, y + up * j) for i in (-1, 0, 1) for j in (0, 1)}

    def text(self, x, y, text, ha="center", va="center", size=7, color="black") -> None:
        self.texts.append((x, y, text, ha, va, size, color))

    def port(self, net: str, place: tuple, towards: tuple, width: str = "") -> None:
        """A pin of the whole circuit. `towards` points away from the circuit."""
        (x, y), (dx, dy) = place, towards
        self.pin(net, place, towards)
        self.lines.append([(x, y), (x + dx, y + dy)])
        self.circles.append((x + 1.2 * dx, y + 1.2 * dy, 0.2))
        self.closed |= {(x + dx, y + dy)}
        self.text(x + 1.7 * dx, y + 1.7 * dy, net + width, {1: "left", -1: "right", 0: "center"}[dx],
                  {1: "bottom", -1: "top", 0: "center"}[dy], 9, "tab:red")

    def join(self) -> "Sheet":
        """Route all nets but the supplies, which have symbols of their own."""
        spots = [place for _, place, _ in self.pins] + [*self.closed]
        low = [min(p[k] for p in spots) - MARGIN for k in (0, 1)]
        size = tuple(max(p[k] for p in spots) + MARGIN - low[k] + 1 for k in (0, 1))
        terminals = defaultdict(list)
        for net, (x, y), _ in self.pins:
            if net not in SUPPLIES:
                terminals[net].append([(layer, x - low[0], y - low[1]) for layer in (0, 1)])
        single = sorted(net for net, places in terminals.items() if len(places) < 2)
        if single:
            raise ValueError(f"{self.title}: nothing to join {', '.join(single)} to")
        blocked = {(layer, x - low[0], y - low[1]) for x, y in self.closed for layer in (0, 1)}
        for net, path in route(terminals, blocked, size).items():
            nodes = path | {node for group in terminals[net] for node in group}
            steps = {((x, y), (x + (layer == 0), y + (layer == 1))) for layer, x, y in nodes
                     if (layer, x + (layer == 0), y + (layer == 1)) in nodes}
            shift = lambda p: (p[0] + low[0], p[1] + low[1])
            steps = {(shift(a), shift(b)) for a, b in steps}
            arms = defaultdict(int)
            for place in (*(p for step in steps for p in step), *(place for own, place, _ in self.pins if own == net)):
                arms[place] += 1
            self.dots |= {place for place, count in arms.items() if count > 2}
            self.wires[net] = _straight(steps)
        return self

    def save(self, png) -> None:
        spots = [p for lines in self.wires.values() for line in lines for p in line] + [p for line in self.lines for p in line]
        (x0, x1), (y0, y1) = ((min(p[k] for p in spots) - 5, max(p[k] for p in spots) + 5) for k in (0, 1))
        scale = 0.2  # inches for a step of the grid
        figure = plt.figure(figsize=((x1 - x0) * scale, (y1 - y0 + 3) * scale))
        axis = figure.add_axes((0, 0, 1, 1))
        for line in self.lines:
            axis.plot(*zip(*line), color="black", linewidth=1.4, solid_capstyle="round")
        for x, y, radius in self.circles:
            axis.add_patch(plt.Circle((x, y), radius, facecolor="white", edgecolor="black", linewidth=1.2, zorder=3))
        for net, lines in self.wires.items():
            for line in lines:
                axis.plot(*zip(*line), color="tab:blue", linewidth=1.2, solid_capstyle="round")
            flat = max((line for line in lines if line[0][1] == line[1][1]), key=lambda line: line[1][0] - line[0][0], default=None)
            if flat and flat[1][0] - flat[0][0] >= 2 and net not in {text[2].split("[")[0] for text in self.texts}:
                axis.text(flat[0][0] + 0.3, flat[0][1] + 0.12, net, fontsize=7, color="tab:blue", va="bottom")
        if self.dots:
            axis.scatter(*zip(*self.dots), s=16, color="tab:blue", zorder=4)
        for x, y, text, ha, va, size, color in self.texts:
            axis.text(x, y, text, ha=ha, va=va, fontsize=size, color=color)
        axis.text((x0 + x1) / 2, y1 + 1.5, self.title, ha="center", va="center", fontsize=11)
        axis.set(xlim=(x0, x1), ylim=(y0, y1 + 3), aspect="equal")
        axis.axis("off")
        figure.savefig(png, dpi=130)
        plt.close(figure)


def _straight(steps: set) -> list:
    """Join steps of the grid that follow each other in one direction."""
    lines = []
    for k in (0, 1):
        for a, b in sorted((s for s in steps if s[0][1 - k] == s[1][1 - k]), key=lambda s: (s[0][1 - k], s[0][k])):
            if lines and lines[-1][1] == a and lines[-1][0][1 - k] == b[1 - k]:
                lines[-1] = (lines[-1][0], b)
            else:
                lines.append((a, b))
    return lines


# Transistors

TURNS = {"l": lambda a, b: (a, b), "r": lambda a, b: (-a, b), "u": lambda a, b: (b, -a), "d": lambda a, b: (b, a)}


def _transistor(sheet: Sheet, device: tuple, x: int, y: int, turn: str) -> None:
    """The gate is on the left, on the right, up or down. A PFET has its source above or on the right, an NFET its drain. A
    capital letter exchanges the two."""
    kind, drain, gate, source, width, length, number = device
    first, second = (source, drain) if kind == "p" else (drain, source)
    if turn.isupper():
        first, second = second, first
    place = TURNS[turn.lower()]
    at = lambda a, b: (x + place(a, b)[0], y + place(a, b)[1])
    for net, end, inward in ((first, (0, 2), (0, -1)), (second, (0, -2), (0, 1)), (gate, (-2, 0), (1, 0))):
        sheet.pin(net, at(*end), place(*inward))
    sheet.lines += [[at(*p) for p in line] for line in (
        ((0, 2), (0, 1), (-0.6, 1), (-0.6, -1), (0, -1), (0, -2)), ((-0.95, 1), (-0.95, -1)),
        ((-2, 0), (-1.35 if kind == "p" else -0.95, 0)))]
    if kind == "p":
        sheet.circles.append((*at(-1.15, 0), 0.2))
    sheet.closed |= {at(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)}
    size = f"{width:g}/{length:g}" + (f" ×{number}" if number > 1 else "")
    if turn.lower() in "lr":
        sheet.text(*at(0.25, 0), size, "left" if turn.lower() == "l" else "right")
    else:
        sheet.text(*at(0.5, 0), size)


def _nand(x: int, y: int) -> list:
    """Places of two PFETs side by side above two NFETs in series."""
    return [(x - 4, y + 7, "l"), (x + 4, y + 7, "r"), (x, y, "l"), (x, y - 5, "l")]


def _mux() -> list:
    places = []
    for column in range(4):
        for side in (0, 1):
            x = 28 * column + 14 * side
            places += [(x, 0, "L"), (x + 5, 0, "r")]
    return places


# Place of every transistor, in the order of the netlist, and of every pin with the direction away from the circuit
LEFT, RIGHT, UP, DOWN = (-1, 0), (1, 0), (0, 1), (0, -1)
CELLS = {
    "precharge": ([place for c in range(4) for place in ((22 * c, 0, "l"), (22 * c + 10, 0, "r"), (22 * c + 5, -7, "u"))],
                  {"pre_b": (-7, 6, LEFT), **{f"{side}_{c}": (22 * c + 10 * i, -13, DOWN)
                                             for c in range(4) for i, side in enumerate(("bl", "br"))}}),
    "mux": (_mux(), {**{f"sel_{c}{s}": (-8, 13 + 2 * (2 * c + i), LEFT) for c in range(4) for i, s in enumerate(("", "_b"))},
                     **{f"{side}_{c}": (28 * c + 14 * i + 2, 31, UP) for c in range(4) for i, side in enumerate(("bl", "br"))},
                     "dbl": (110, -7, RIGHT), "dbr": (110, -10, RIGHT)}),
    "sense": ([(-8, 24, "l"), (8, 24, "r"), (0, 18, "u"), (-8, 11, "l"), (8, 11, "r"),
               (-5, 1, "r"), (5, 1, "l"), (-5, -8, "r"), (5, -8, "l"), (0, -16, "l"),
               (20, -5, "l"), (20, 1, "l"), (-20, -5, "r"), (-20, 1, "r")],
              {"pre_d_b": (-28, 21, LEFT), "se": (-28, -16, LEFT), "dbl": (-5, 30, UP), "dbr": (5, 30, UP),
               "out": (27, -2, RIGHT), "out_b": (-27, -2, LEFT)}),
    "hold": ([*_nand(0, 24), *_nand(0, 0), *_nand(24, 24), *_nand(24, 0), (42, 0, "l"), (42, 7, "l")],
             {"se": (-14, 12, LEFT), "out": (-14, 26, LEFT), "out_b": (-14, 2, LEFT), "dout": (49, 4, RIGHT)}),
    "write": ([(0, 3, "l"), (0, 9, "l"), (16, 29, "l"), (16, 24, "l"), (13, 17, "l"), (20, 17, "r"),
               (16, 9, "l"), (16, 4, "l"), (13, -3, "l"), (20, -3, "r"), (32, 17, "l"), (32, -3, "l")],
              {"we_b": (-8, 29, LEFT), "din": (-8, 6, LEFT), "dbl": (39, 21, RIGHT), "dbr": (39, 1, RIGHT)}),
    "row_nand": ([(-4, 7, "l"), (4, 7, "r"), (0, -5, "l"), (0, 0, "l")],
                 {"a": (-11, -5, LEFT), "b": (-11, 0, LEFT), "y": (11, 3, RIGHT)}),
    "row_drive": ([(0, 6, "l"), (0, 0, "l")], {"a": (-7, 3, LEFT), "y": (6, 3, RIGHT)}),
}


def cell_sheet(spice, name: str) -> Sheet:
    """The transistors of one of the CELLS."""
    places, ports = CELLS[name]
    devices = transistors(spice, name)
    if len(devices) != len(places):
        raise ValueError(f"{name}: {len(devices)} transistors, but places for {len(places)}")
    sheet = Sheet(f"{name}: width/length in µm")
    for device, place in zip(devices, places):
        _transistor(sheet, device, *place)
    for net, (x, y, towards) in ports.items():
        sheet.port(net, (x, y), towards)
    return sheet.join()


# Blocks of gates

def _gate(sheet: Sheet, gate, x: int, y: int) -> None:
    half = len(gate.inputs) - 1
    for i, net in enumerate(gate.inputs):
        sheet.pin(net, (x - 2, y + half - 2 * i), (1, 0))
        sheet.lines.append([(x - 2, y + half - 2 * i), (x - 1, y + half - 2 * i)])
    sheet.pin(gate.output, (x + 2, y), (-1, 0))
    if half:
        reach = half + 0.6
        curve = [(x + 0.2 + 1.0 * (1 - (k / 8) ** 2) ** 0.5, y + reach * k / 8) for k in range(-8, 9)]
        sheet.lines.append([(x + 0.2, y - reach), (x - 1, y - reach), (x - 1, y + reach), (x + 0.2, y + reach)])
        sheet.lines.append(curve)
    else:
        sheet.lines.append([(x - 1, y - 1), (x - 1, y + 1), (x + 1.2, y), (x - 1, y - 1)])
    sheet.circles.append((x + 1.4, y, 0.2))
    sheet.lines.append([(x + 1.6, y), (x + 2, y)])
    top = max(half, 1)
    sheet.closed |= {(x + i, y + j) for i in (-1, 0, 1) for j in range(-top, top + 1)}
    note = " ".join([*([f"×{gate.strength}"] if gate.strength > 1 else []), *([f"L={gate.length:g}"] if gate.length else [])])
    if note:
        sheet.text(x, y + 1.1, note, va="bottom")
        sheet.closed |= {(x + i, y + 2) for i in (-1, 0, 1)}


def _spread(wanted: list, heights: list) -> list:
    """Places in the given order, close to the wanted ones, without overlap."""
    groups = []  # [sum of offsets wanted, number, height, members]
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


def block_sheet(block) -> Sheet:
    """The gates of a block, each behind the ones that drive it."""
    for gap in (3, 5, 8, 12):
        try:
            return _block_sheet(block, gap)
        except ValueError as exc:
            problem = exc
    raise problem


def _families(block) -> dict:
    """Output -> outputs of the gates that do the same for another number, like the NANDs of a decoder."""
    families = defaultdict(list)
    for gate in block.gates:
        families[re.sub(r"\d+", "#", gate.output), len(gate.inputs)].append(gate)
    return {gate.output: [g.output for g in family] for family in families.values() for gate in family
            if not {g.output for g in family} & {net for g in family for net in g.inputs}}  # not a chain


def _levels(block, families: dict) -> dict:
    least = {}
    while True:
        level, made = {}, dict.fromkeys(block.inputs, 0)
        for gate in block.gates:  # a signal from a later gate is feedback and does not count
            before = max((made[net] for net in gate.inputs if net in made), default=0)
            level[gate.output] = made[gate.output] = max(1 + before, least.get(gate.output, 0))
        aligned = {net: max(level[other] for other in family) for net, family in families.items()}
        if all(level[net] == at for net, at in aligned.items()):
            return level
        least = aligned


def _block_sheet(block, gap: int) -> Sheet:
    families = _families(block)
    level = _levels(block, families)
    for gate in reversed(block.gates):  # gates that only take inputs of the block stand next to the ones they drive
        users = [level[g.output] for g in block.gates if gate.output in g.inputs and level[g.output] > level[gate.output]]
        if users and set(gate.inputs) <= {*block.inputs}:
            level[gate.output] = min(users) - 1

    last = max(level.values()) + 1
    columns = [[] for _ in range(last + 1)]
    for net in block.inputs:
        columns[0].append((net, ()))
    for gate in block.gates:
        columns[level[gate.output]].append((gate.output, gate.inputs))
    for net in block.outputs:
        columns[last].append((net, (net,)))
    height, y = {}, {}
    for i, column in enumerate(columns):
        for net, inputs in column:
            height[i, net] = max(2 * len(inputs) - 1, 3) + gap if 0 < i < last else 3
        wanted = {}
        for k, (net, inputs) in enumerate(column):
            known = [y[n] for n in inputs if n in y]
            wanted[net] = sum(known) / len(known) if known else -10 * k
        for net, inputs in column:
            if len(inputs) > 1 and len(families.get(net, ())) > 1:  # in the order of their numbers
                wanted[net] = sum(sum(y[n] for n in ins) / len(ins) for other, ins in column if other in families[net]) / len(families[net])
        order = sorted((net for net, _ in column), key=lambda net: wanted[net])
        # Equal wishes keep the order of the list, from the top down
        order.sort(key=lambda net: (wanted[net], -[n for n, _ in column].index(net)))
        for net, place in zip(order, _spread([wanted[n] for n in order], [height[i, n] for n in order])):
            if i < last:
                y[net] = place
            else:
                y[net, "port"] = place

    sheet, x = Sheet(f"{block.name}: ×n is n times the smallest drive, L a longer gate in µm"), 0
    gates = {gate.output: gate for gate in block.gates}
    for i, column in enumerate(columns):
        if i:
            turning = {net for _, inputs in column for net in inputs} | {net for net, _ in columns[i - 1]}
            x += 5 + min(len(turning), 14)
        for net, _ in column:
            if i == 0:
                sheet.port(net, (x, y[net]), LEFT)
            elif i == last:
                sheet.port(net, (x, y[net, "port"]), RIGHT)
            else:
                _gate(sheet, gates[net], x, y[net])
    return sheet.join()


# The whole memory

# Place and size of each block, and the signals on its sides from the top down or from left to right
BLOCKS = {
    "flops": (0, 0, 12, 40, ["csb", "web", "a", "din", "clk"], ["held_csb", "held_web", "held_a", "write"], [], []),
    "control": (34, 26, 14, 22, ["clk", "held_csb", "held_web", "rbl"], ["pre_b", "wl_en", "we_b", "se", "rwl", "rwe"], [], []),
    "replica": (68, 36, 14, 14, ["rbl", "pre_b", "rwl", "rwe"], [], [], []),
    "row_low": (34, 58, 14, 10, ["held_a", "wl_en"], ["low"], [], []),
    "row_high": (34, 76, 14, 8, ["held_a"], ["high"], [], []),
    "column_decoder": (34, 4, 14, 10, ["held_a"], ["sel", "sel_b"], [], []),
    "rows": (68, 64, 14, 14, ["high", "low"], ["wl"], [], []),
    "array": (104, 58, 26, 26, ["wl"], [], [], ["bl", "br"]),
    "columns": (104, 8, 26, 32, ["pre_b", "we_b", "se", "sel", "sel_b", "write"], ["dout"], ["bl", "br"], []),
}
NOTES = {"flops": "flip-flops", "control": "control", "replica": "replica\ncolumn", "row_low": "row\npredecoder", "row_high": "row\npredecoder",
         "column_decoder": "column\ndecoder", "rows": "NAND and\nwordline driver\nof each row", "array": "bitcell array",
         "columns": "precharge\ncolumn mux\nsense amplifier\ndata latch\nwrite driver"}
MEMORY_PORTS = {"csb": LEFT, "web": LEFT, "a": LEFT, "din": LEFT, "clk": LEFT, "dout": RIGHT}


def _bus(net: str) -> tuple:
    """Name and number of a wire that belongs to a bus."""
    stem, number, rest = re.fullmatch(r"(.*?)_?(\d+)?(_b)?", net).groups()
    return (stem + (rest or ""), int(number)) if number else (net, None)


def memory_sheet(memory, core) -> Sheet:
    """`memory` is the circuit of the complete memory, `core` the one of its instance xcore, which is drawn opened. Nets with
    a number at the end become a bus."""
    blocks = {name[1:]: nets for name, _, nets in memory.instances}
    outer = dict(zip(core.ports, blocks.pop("core")))
    blocks |= {name[1:]: [outer.get(net, f"core.{net}") for net in nets] for name, _, nets in core.instances}
    ports = memory.ports
    if {*blocks} != {*BLOCKS}:
        raise ValueError(f"no place for {', '.join(sorted({*blocks} ^ {*BLOCKS}))}")
    width = defaultdict(set)
    for net in (net for nets in blocks.values() for net in nets):
        width[_bus(net)[0]].add(_bus(net)[1])
    label = lambda bus: bus if width[bus] == {None} else f"{bus}[{len(width[bus])}]"
    sheet = Sheet("The memory: name[n] is a bus of n wires, supplies not drawn")
    for name, (x, y, w, h, left, right, up, down) in BLOCKS.items():
        found = {_bus(net)[0] for net in blocks[name] if net[:3] not in SUPPLIES}
        if found != {*left, *right, *up, *down}:
            raise ValueError(f"{name}: {', '.join(sorted(found ^ {*left, *right, *up, *down}))} drawn or connected, but not both")
        sheet.lines.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)])
        sheet.closed |= {(x + i, y + j) for i in range(w + 1) for j in range(h + 1)}
        for buses, towards in ((left, RIGHT), (right, LEFT), (up, DOWN), (down, UP)):
            for i, bus in enumerate(buses):
                part = (i + 1) / (len(buses) + 1)
                px, py = {RIGHT: (x - 1, y + h - round(h * part)), LEFT: (x + w + 1, y + h - round(h * part)),
                          DOWN: (x + round(w * part), y + h + 1), UP: (x + round(w * part), y - 1)}[towards]
                sheet.pin(bus, (px, py), towards)
                sheet.lines.append([(px, py), (px + towards[0], py + towards[1])])
                sheet.text(px + 1.4 * towards[0], py + 1.4 * towards[1], label(bus), {1: "left", -1: "right", 0: "center"}[towards[0]],
                           {1: "bottom", -1: "top", 0: "center"}[towards[1]], 8, "tab:blue")
        sheet.text(x + w / 2, y + h / 2, NOTES[name], size=10)
    outside = {_bus(net)[0] for net in ports if net not in SUPPLIES}
    if outside != {*MEMORY_PORTS}:
        raise ValueError(f"pins of the memory: {', '.join(sorted(outside ^ {*MEMORY_PORTS}))} drawn or there, but not both")
    for bus, towards in MEMORY_PORTS.items():
        x, y = next(place for net, place, _ in sheet.pins if net == bus)
        sheet.port(bus, (x + 8 * towards[0], y), towards, label(bus)[len(bus):])
    return sheet.join()
