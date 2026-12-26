"""Wires between finished blocks: via stacks, the way from a pin to the grid of the router, and the supply straps.

A `Canvas` draws into one cell and knows the net of every shape on the metals, its own and those of the blocks below, so
nothing gets closer to a foreign net than the rules allow.
"""
from collections import defaultdict
from math import floor

import gdstk

from .cell import snap

METALS = ("wire1", "wire2", "wire3", "wire4")
CUTS = ("via1", "via2", "via3")
BUCKET = 5.0  # micrometres


class Canvas:
    def __init__(self, cell, t):
        self.cell, self.t = cell, t
        self.shapes, self.buckets = [], defaultdict(list)

    def note(self, layer: str, box: tuple, net) -> None:
        """A shape that is drawn already. A net of None is foreign to every other one."""
        for key in self._keys(layer, box, 0):
            self.buckets[key].append(len(self.shapes))
        self.shapes.append((box, net))

    def add(self, layer: str, box: tuple, net) -> None:
        box = tuple(snap(v) for v in box)
        number, datatype = self.t.layers[layer]
        self.cell.add(gdstk.rectangle(box[:2], box[2:], layer=number, datatype=datatype))
        if layer in METALS + CUTS:
            self.note(layer, box, net)

    def clear(self, layer: str, box: tuple, net, space: float = None) -> bool:
        """True if no shape of another net is closer than the space that the layer needs."""
        space = self.t.rules[f"{layer}_space"] if space is None else space
        for key in self._keys(layer, box, space):
            for i in self.buckets.get(key, ()):
                (x0, y0, x1, y1), other = self.shapes[i]
                if (other is None or other != net) and x0 < box[2] + space - 1e-6 and x1 > box[0] - space + 1e-6 \
                        and y0 < box[3] + space - 1e-6 and y1 > box[1] - space + 1e-6:
                    return False
        return True

    def fits(self, layer: str, box: tuple, net) -> bool:
        """Like `clear`, and no gap to a shape of the same net that is too narrow. Vias keep their space to every other."""
        if layer in CUTS:
            return self.clear(layer, box, "")
        if not self.clear(layer, box, net):
            return False
        space = self.t.rules[f"{layer}_space"] - 1e-6
        near = {i for key in self._keys(layer, box, space) for i in self.buckets.get(key, ()) if self.shapes[i][1] == net}
        gaps = [max(other[0] - box[2], box[0] - other[2], other[1] - box[3], box[1] - other[3])
                for other in (self.shapes[i][0] for i in near)]
        return not any(1e-6 < gap < space for gap in gaps)

    @staticmethod
    def _keys(layer, box, margin):
        for x in range(floor((box[0] - margin) / BUCKET), floor((box[2] + margin) / BUCKET) + 1):
            for y in range(floor((box[1] - margin) / BUCKET), floor((box[3] + margin) / BUCKET) + 1):
                yield layer, x, y


def grown(box: tuple, x: float, y: float) -> tuple:
    return box[0] - x, box[1] - y, box[2] + x, box[3] + y


def stack(t, window: tuple, lower: int, along_x: bool) -> list:
    """(layer, box) of the vias and metal from metal number `lower` up to the fourth one. The vias lie inside `window` with
    the metal that the lowest layer needs around them; the wire of that layer runs along x or y and is there already."""
    r, out = t.rules, []
    middle = (window[0] + window[2]) / 2, (window[1] + window[3]) / 2
    metal = {}
    for number in range(lower, 4):
        via, below, above = f"via{number}", f"wire{number}", f"wire{number + 1}"
        size, space = r[f"{via}_size"], r[f"{via}_space"]
        side, tip = r[f"{below}_{via}"], r[f"{below}_{via}_end"]
        margins = (tip, side) if along_x else (side, tip)
        counts = [max(1, floor((window[k + 2] - window[k] - 2 * margins[k] + space) / (size + space) + 1e-6)) for k in (0, 1)]
        half = [(n * size + (n - 1) * space) / 2 for n in counts]
        corner = [snap(middle[k] - half[k]) for k in (0, 1)]
        field = *corner, *(snap(corner[k] + 2 * half[k]) for k in (0, 1))
        for i in range(counts[0]):
            for j in range(counts[1]):
                x, y = field[0] + i * (size + space), field[1] + j * (size + space)
                out.append((via, (x, y, x + size, y + size)))
        if number > lower:
            metal[below].append(grown(field, *margins))
        tip = r[f"{above}_{via}_end"]
        metal.setdefault(above, []).append(grown(field, tip, tip))
    for layer, boxes in metal.items():
        box = [f(b[k] for b in boxes) for k, f in enumerate((min, min, max, max))]
        missing = r.get(f"{layer}_area", 0) / (box[2] - box[0]) - (box[3] - box[1])
        if missing > 0:
            box = grown(box, 0, missing / 2 + 0.005)
        out.append((layer, tuple(snap(v) for v in box)))
    return out


def takes_via(t, layer: str, box: tuple) -> bool:
    """Whether a wire is wide enough for a via up to the next metal."""
    via = f"via{METALS.index(layer) + 1}"
    return min(box[2] - box[0], box[3] - box[1]) >= t.rules[f"{via}_size"] + 2 * t.rules[f"{layer}_{via}"] - 1e-6


def tap_strap(canvas: Canvas, net: str, x: tuple, wires: list) -> list:
    """Join a vertical strap on the fourth metal, from x[0] to x[1], to each (layer, box) in `wires` that it crosses,
    wherever there is room. Returns the wires it reached."""
    t, reached, patches = canvas.t, [], defaultdict(list)
    for layer, box in wires:
        low, high = max(x[0], box[0]), min(x[1], box[2])
        along_x = box[2] - box[0] > box[3] - box[1]
        for window in _windows(t, (low, box[1], high, box[3]), along_x):
            parts = stack(t, window, METALS.index(layer) + 1, along_x)
            if all(canvas.clear(name, part, net) for name, part in parts if name in METALS):
                if (layer, box) not in reached:
                    reached.append((layer, box))
                for name, part in parts:
                    if name != "wire4":
                        canvas.add(name, part, net)
                    if name in METALS:
                        patches[name].append(part)
    # Pieces of one net that are closer than the rules allow become one
    for name in ("wire2", "wire3"):
        pieces = sorted(patches[name], key=lambda p: p[1])
        for one, other in zip(pieces, pieces[1:]):
            if one[3] < other[1] < one[3] + t.rules[f"{name}_space"]:
                canvas.add(name, (max(one[0], other[0]), one[3], min(one[2], other[2]), other[1]), net)
    return reached


def _windows(t, box: tuple, along_x: bool) -> list:
    """Places for a stack where strap and wire overlap: one along x, every few micrometres along y."""
    if along_x:
        return [box] if box[2] - box[0] > 0.5 else []
    if box[2] - box[0] < t.rules["via2_size"]:
        return []
    count = max(1, floor((box[3] - box[1]) / t.rules["power_pitch"]))
    step = (box[3] - box[1]) / count
    return [(box[0], snap(box[1] + (i + 0.5) * step - 0.5), box[2], snap(box[1] + (i + 0.5) * step + 0.5)) for i in range(count)]


class Grid:
    """The grid of the router over an area. Node (layer, i, j) is at x0 + i * pitch, y0 + j * pitch."""

    def __init__(self, t, area: tuple):
        self.t, self.pitch = t, t.rules["route_pitch"]
        self.x0, self.y0 = (snap(-floor(-area[k] / self.pitch) * self.pitch) for k in (0, 1))
        self.size = tuple(floor((area[k + 2] - origin) / self.pitch + 1e-6) + 1 for k, origin in ((0, self.x0), (1, self.y0)))

    def at(self, i: int, j: int) -> tuple:
        return snap(self.x0 + i * self.pitch), snap(self.y0 + j * self.pitch)

    def near(self, x: float, y: float) -> tuple:
        return round((x - self.x0) / self.pitch), round((y - self.y0) / self.pitch)

    def holds(self, i: int, j: int) -> bool:
        return 0 <= i < self.size[0] and 0 <= j < self.size[1]

    def wire(self, layer: int, i: int, j: int, i2: int = None, j2: int = None) -> tuple:
        """The wire from one node to another on the same layer, with room for a via at both ends."""
        r = self.t.rules
        side, tip = r["route_width"] / 2, max(r["via3_size"] / 2 + r["wire3_via3_end"], r["route_width"] / 2)
        (x, y), (x2, y2) = self.at(i, j), self.at(i if i2 is None else i2, j if j2 is None else j2)
        return grown((min(x, x2), min(y, y2), max(x, x2), max(y, y2)), *((tip, side) if layer == 0 else (side, side)))

    def blocked(self, canvas: Canvas, zones: list) -> set:
        """Nodes inside `zones` or too close to a shape that is there."""
        out = set()
        for i in range(self.size[0]):
            for j in range(self.size[1]):
                x, y = self.at(i, j)
                inside = any(z[0] <= x <= z[2] and z[1] <= y <= z[3] for z in zones)
                for layer in (0, 1):
                    if inside or not canvas.clear(f"wire{3 + layer}", self.wire(layer, i, j), ""):
                        out.add((layer, i, j))
        return out


def reach_grid(canvas: Canvas, grid: Grid, net: str, wire: tuple, blocked: set, taken: set, extend: str = "") -> list:
    """Join a wire of a block to two neighbouring nodes of the grid and return these.

    `wire` is (layer, box) with layer wire1 or wire2. A wire on the first metal is tapped somewhere on its length, or, with
    `extend` (left, right, down, up), beyond that end; one on the second metal goes on beyond the end that `extend` names.
    """
    r, (layer, (x0, y0, x1, y1)) = canvas.t.rules, wire
    via1, via2 = r["via1_size"] / 2, r["via2_size"] / 2
    pads = {"wire1": (via1 + r["wire1_via1"], via1 + r["wire1_via1_end"]), "wire2": (via1 + r["wire2_via1"], via1 + r["wire2_via1_end"]),
            "up": (via2 + r["wire2_via2"], via2 + r["wire2_via2_end"])}
    middle, options = (snap((x0 + x1) / 2), snap((y0 + y1) / 2)), []

    def free(nodes):
        return all(grid.holds(*n[1:]) and n not in blocked and n not in taken for n in nodes)

    def ways(i, k, j):
        """Nodes that no other terminal may take, so that a way out remains: straight on from a dense row of wires."""
        if layer == "wire1" and extend in ("left", "right"):
            sign = 1 if extend == "right" else -1
            yield [(0, sign * max(sign * i, sign * k) + sign * n, j) for n in range(1, 5)]
        elif layer == "wire1" and extend:
            for n in (i, k):
                yield [(1, n, j + (d if extend == "up" else -d)) for d in range(5)]
        else:
            for n in (i, k):
                for d in (-1, 1):
                    yield [(1, n, j), (1, n, j + d)]

    def option(i, j, parts):
        """`parts` plus the via to the third metal at the node, and a bar over this node and one beside it."""
        x, y = grid.at(i, j)
        for k in (i + 1, i - 1):
            nodes = [(0, i, j), (0, k, j)]
            if not free(nodes):
                continue
            way_out = next((way for way in ways(i, k, j) if free(way)), None)
            if way_out is None:
                continue
            everything = [*parts, ("via2", (x - via2, y - via2, x + via2, y + via2)), ("wire3", grid.wire(0, i, j, k, j))]
            if all(canvas.fits(name, box, net) for name, box in everything):
                options.append((nodes, way_out, everything))
                return True
        return False

    def tapped(x, y, i, j, sideways, extra):
        """First metal at (x, y), up to the second one and along y, or along x if `sideways`, to the node."""
        gx, gy = grid.at(i, j)
        turn = (lambda pad: pad[::-1]) if sideways else (lambda pad: pad)
        box = (min(x, gx), min(y, gy), max(x, gx), max(y, gy))
        long = max(pads["wire2"][1], pads["up"][1])
        parts = [*extra, ("via1", (x - via1, y - via1, x + via1, y + via1)),
                 ("wire1", grown((x, y, x, y), *(pads["wire1"][::-1] if not sideways else pads["wire1"])))]
        if abs(gx - x) < 1e-6 or abs(gy - y) < 1e-6:
            return option(i, j, [*parts, ("wire2", grown(box, *turn((pads["up"][0], long))))])
        return option(i, j, [*parts, ("wire2", grown((x, box[1], x, box[3]), pads["up"][0], long)),
                             ("wire2", grown((box[0], gy, box[2], gy), pads["up"][1], pads["up"][0]))])

    if layer == "wire1":
        flat = x1 - x0 > y1 - y0  # runs along x
        half = (y1 - y0 if flat else x1 - x0) / 2
        at = 0 if flat else 1  # the direction in which the tap may move
        low, high = wire[1][at] + pads["wire1"][1], wire[1][at + 2] - pads["wire1"][1]
        if extend:
            sign = 1 if extend in ("right", "up") else -1
            edge = wire[1][at + 2] if sign > 0 else wire[1][at]
            places = [edge + sign * (0.3 + 0.1 * n) for n in range(300)]
        else:
            places = [middle[at], *(middle[at] + s * 0.1 * n for n in range(1, 1000) for s in (1, -1))]
            places = [p for p in places if low - 1e-9 <= p <= high + 1e-9]
        done = set()
        for place in places:
            node = list(grid.near(*((place, middle[1]) if flat else (middle[0], place))))
            if node[at] in done:
                continue
            done.add(node[at])
            position = grid.at(*node)[at]
            if not extend and not low - 1e-9 <= position <= high + 1e-9 or extend and sign * (position - edge) < 0.2:
                continue
            for shift in sorted(range(-8, 9), key=abs) if extend else (0, 1, -1, 2, -2):
                goal = list(node)
                goal[1 - at] += shift
                x, y = (position, middle[1]) if flat else (middle[0], position)
                extra = []
                if extend:
                    ends = sorted((edge, position + sign * pads["wire1"][1]))
                    extra = [("wire1", (ends[0], middle[1] - half, ends[1], middle[1] + half) if flat else
                              (middle[0] - half, ends[0], middle[0] + half, ends[1]))]
                if tapped(x, y, *goal, not flat, extra):
                    break
            if options:
                break
        if not options and not extend:  # with a bend
            around = sorted(((a, b) for a in range(-10, 11) for b in range(-6, 7)), key=lambda n: abs(n[0]) + abs(n[1]))
            for place in places[::3]:
                point = (snap(place), middle[1]) if flat else (middle[0], snap(place))
                i, j = grid.near(*point)
                if any(tapped(*point, i + a, j + b, False, []) for a, b in around):
                    break
    else:
        down = extend == "down"
        edge, half = (y0 if down else y1), (x1 - x0) / 2
        for far in range(1, 12):
            j = grid.near(0, edge)[1] + (-far if down else far)
            for shift in (0, 1, -1, 2, -2, 3, -3, 4, -4):
                i = grid.near(middle[0], 0)[0] + shift
                gx, gy = grid.at(i, j)
                wide = pads["up"][0]
                # Down or up from the end of the wire, then along x to the node
                bend = grown((min(middle[0], gx), gy, max(middle[0], gx), gy), pads["up"][1], wide)
                upright = (middle[0] - half, min(edge, gy - wide), middle[0] + half, max(edge, gy + wide))
                if option(i, j, [("wire2", upright), ("wire2", bend)]):
                    break
            if options:
                break
    if not options:
        raise ValueError(f"{net}: no way from its wire at {middle[0]:g}, {middle[1]:g} to the router")
    nodes, way_out, parts = options[0]
    for name, box in parts:
        canvas.add(name, box, net)
    taken.update(nodes, way_out)
    return nodes


def draw_routes(canvas: Canvas, grid: Grid, paths: dict, terminals: dict) -> None:
    r = canvas.t.rules
    via = r["via3_size"] / 2
    for net, path in paths.items():
        nodes = set(path) | {n for group in terminals[net] for n in group}
        for layer in (0, 1):
            lines = defaultdict(list)
            for _, i, j in (n for n in nodes if n[0] == layer):
                lines[j if layer == 0 else i].append(i if layer == 0 else j)
            for line, places in lines.items():
                places.sort()
                start = previous = places[0]
                for place in [*places[1:], None]:
                    if place != previous + 1:
                        ends = (start, line, previous, line) if layer == 0 else (line, start, line, previous)
                        canvas.add(f"wire{3 + layer}", grid.wire(layer, *ends), net)
                        start = place
                    previous = place
        for _, i, j in (n for n in nodes if n[0] == 0 and (1, *n[1:]) in nodes):
            x, y = grid.at(i, j)
            canvas.add("via3", (x - via, y - via, x + via, y + via), net)
