"""Nets joined by drawn metal alone, without wells, substrate or pin shapes.

LVS takes the substrate for a wire, so all grounds are one net to it, even where the metal between them is missing.
"""
from dataclasses import dataclass
from pathlib import Path

import gdstk
import numpy as np

from .common import ToolError, require_file

CONDUCTORS = ("local", "wire1", "wire2")
VIAS = {"local_via": ("local", "wire1"), "via1": ("wire1", "wire2")}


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


def metal_nets(gds: Path, top: str, t) -> list:
    """Every net of the drawn conductors."""
    cells = {cell.name: cell for cell in gdstk.read_gds(require_file(gds)).cells}
    if top not in cells:
        raise ToolError(f"{gds}: no cell {top}")
    drawn = {}
    for polygon in cells[top].get_polygons():
        drawn.setdefault((polygon.layer, polygon.datatype), []).append(polygon)

    layers, count = {}, 0
    for name in CONDUCTORS:
        layers[name] = _Shapes(drawn.get(tuple(t.layers[name]), []), count)
        count += len(layers[name].shapes)
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def centres(layer):
        for polygon in drawn.get(tuple(t.layers[layer]), []):
            (x0, y0), (x1, y1) = polygon.bounding_box()
            yield (x0 + x1) / 2, (y0 + y1) / 2

    for via, sides in VIAS.items():
        for point in centres(via):
            ends = [layers[side].at(point) for side in sides]
            if None in ends:
                raise ToolError(f"{top}: {via} at {point[0]:g}, {point[1]:g} has metal on one side only")
            parent[root(ends[0])] = root(ends[1])

    names, taps = {}, {}
    for label in cells[top].labels:
        on = [layers[name].at(label.origin) for name in CONDUCTORS if t.layers[name][0] == label.layer]
        if not on:
            continue  # the name of a gate or a well, which are no metal
        if on[0] is None:
            raise ToolError(f"{top}: the name {label.text} is not on metal")
        names.setdefault(root(on[0]), set()).add(label.text)
    tap = _Shapes(drawn.get(tuple(t.layers["tap"]), []), 0)
    for point in centres("contact"):
        if tap.at(point) is not None:
            shape = layers["local"].at(point)
            if shape is None:
                raise ToolError(f"{top}: the tap at {point[0]:g}, {point[1]:g} has no metal")
            taps[root(shape)] = taps.get(root(shape), 0) + 1

    boxes = np.concatenate([layers[name].boxes for name in CONDUCTORS])
    members = {}
    for i in range(count):
        members.setdefault(root(i), []).append(i)
    return [MetalNet(tuple(sorted(names.get(net, ()))), taps.get(net, 0),
                     (*boxes[shapes][:, :2].min(axis=0), *boxes[shapes][:, 2:].max(axis=0))) for net, shapes in members.items()]
