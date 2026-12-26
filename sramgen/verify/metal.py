"""Nets joined by drawn metal alone, without wells, substrate or pin shapes.

LVS takes the substrate for a wire, so all grounds are one net to it, even where the metal between them is missing.
"""
from dataclasses import dataclass
from pathlib import Path

import gdstk
import numpy as np

from .common import ToolError, require_file

CONDUCTORS = ("local", "wire1", "wire2", "wire3", "wire4")
VIAS = {"local_via": ("local", "wire1"), "via1": ("wire1", "wire2"), "via2": ("wire2", "wire3"), "via3": ("wire3", "wire4")}


@dataclass(frozen=True)
class MetalNet:
    names: tuple  # labels at the top of the layout, sorted
    taps: int  # contacts to wells or substrate
    box: tuple  # x0, y0, x1, y1


class _Shapes:
    """The merged shapes of one layer, and which of them lies over a point."""

    def __init__(self, polygons: list, first: int):
        self.shapes, self.first = gdstk.boolean(polygons, [], "or"), first
        self.boxes = np.array([(*low, *high) for low, high in (s.bounding_box() for s in self.shapes)]).reshape(-1, 4)

    def at(self, point):
        x, y = point
        b = self.boxes
        for i in np.flatnonzero((b[:, 0] <= x) & (b[:, 1] <= y) & (b[:, 2] >= x) & (b[:, 3] >= y)):
            if self.shapes[i].contain((x, y)):
                return self.first + int(i)
        return None


class _Trace:
    """The drawn conductors of a cell and the nets they form."""

    def __init__(self, gds: Path, top: str, t):
        cells = {cell.name: cell for cell in gdstk.read_gds(require_file(gds)).cells}
        if top not in cells:
            raise ToolError(f"{gds}: no cell {top}")
        self.t, self.drawn = t, {}
        for polygon in cells[top].get_polygons():
            self.drawn.setdefault((polygon.layer, polygon.datatype), []).append(polygon)
        self.layers, count = {}, 0
        for name in CONDUCTORS:
            self.layers[name] = _Shapes(self.drawn.get(tuple(t.layers[name]), []), count)
            count += len(self.layers[name].shapes)
        self.parent = list(range(count))
        for via, sides in VIAS.items():
            for point in self.centres(via):
                ends = [self.layers[side].at(point) for side in sides]
                if None in ends:
                    raise ToolError(f"{top}: {via} at {point[0]:g}, {point[1]:g} has metal on one side only")
                self.parent[self.net(ends[0])] = self.net(ends[1])
        self.names = {}
        for label in cells[top].labels:
            on = [self.layers[name].at(label.origin) for name in CONDUCTORS if t.layers[name][0] == label.layer]
            if not on:
                continue  # the name of a gate or a well, which are no metal
            if on[0] is None:
                raise ToolError(f"{top}: the name {label.text} is not on metal")
            self.names.setdefault(self.net(on[0]), set()).add(label.text)

    def net(self, i: int) -> int:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def centres(self, layer: str):
        for polygon in self.drawn.get(tuple(self.t.layers[layer]), []):
            (x0, y0), (x1, y1) = polygon.bounding_box()
            yield (x0 + x1) / 2, (y0 + y1) / 2


def metal_nets(gds: Path, top: str, t) -> list:
    """Every net of the drawn conductors."""
    trace, taps = _Trace(gds, top, t), {}
    tap = _Shapes(trace.drawn.get(tuple(t.layers["tap"]), []), 0)
    for point in trace.centres("contact"):
        if tap.at(point) is not None:
            shape = trace.layers["local"].at(point)
            if shape is None:
                raise ToolError(f"{top}: the tap at {point[0]:g}, {point[1]:g} has no metal")
            net = trace.net(shape)
            taps[net] = taps.get(net, 0) + 1

    boxes = np.concatenate([trace.layers[name].boxes for name in CONDUCTORS])
    members = {}
    for i in range(len(boxes)):
        members.setdefault(trace.net(i), []).append(i)
    return [MetalNet(tuple(sorted(trace.names.get(net, ()))), taps.get(net, 0),
                     (*boxes[shapes][:, :2].min(axis=0), *boxes[shapes][:, 2:].max(axis=0))) for net, shapes in members.items()]


def _inside(polygon) -> tuple:
    """A point well inside a polygon: the middle if possible, or else that of the largest cell between its corners."""
    (x0, y0), (x1, y1) = polygon.bounding_box()
    if polygon.contain(((x0 + x1) / 2, (y0 + y1) / 2)):
        return (x0 + x1) / 2, (y0 + y1) / 2
    xs, ys = (sorted({float(p[k]) for p in polygon.points}) for k in (0, 1))
    cells = [((b - a) * (d - c), (a + b) / 2, (c + d) / 2) for a, b in zip(xs, xs[1:]) for c, d in zip(ys, ys[1:])]
    return next((x, y) for _, x, y in sorted(cells, reverse=True) if polygon.contain((x, y)))


def named_shapes(gds: Path, top: str, t, layers: tuple) -> list:
    """(layer, box, name) of every polygon on `layers`; the name is None for a net without one."""
    trace = _Trace(gds, top, t)
    out = []
    for layer in layers:
        for polygon in trace.drawn.get(tuple(t.layers[layer]), []):
            (x0, y0), (x1, y1) = polygon.bounding_box()
            names = trace.names.get(trace.net(trace.layers[layer].at(_inside(polygon))), {None})
            out.append((layer, tuple(round(float(v), 6) for v in (x0, y0, x1, y1)), min(names, key=str)))
    return out


def supply_wires(gds: Path, top: str, t, layer: str) -> list:
    """(name, box) of each named wire of `layer` that runs across nearly the whole layout, in either direction."""
    trace = _Trace(gds, top, t)
    shapes = trace.layers[layer]
    every = np.concatenate([part.boxes for part in trace.layers.values()])
    size = every[:, 2:].max(axis=0) - every[:, :2].min(axis=0)
    out = []
    for i, box in enumerate(shapes.boxes):
        names = trace.names.get(trace.net(shapes.first + i), set())
        if names and ((box[2:] - box[:2]) > 0.85 * size).any():
            out.append((min(names), tuple(round(float(v), 6) for v in box)))
    return out
