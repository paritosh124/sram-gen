"""Tile a bitcell and its edge cells into an array. Everything about the cells comes from `Bitcell`."""
import math
from dataclasses import dataclass
from pathlib import Path

import gdstk

from .interface import array_name, net_name


@dataclass(frozen=True)
class ArrayLayout:
    name: str
    boundary: tuple  # the grid, including edge cells
    pins: dict  # name -> (layer/texttype, x, y) of its one pin


def _load(cell, roles, pin_layers):
    """The cell flattened, and its pins as (label, pin shape or None). The labels are removed from the cell."""
    source = gdstk.read_gds(cell.gds)
    found = [c for c in source.cells if c.name == cell.name]
    if not found:
        raise ValueError(f"{cell.gds}: no cell {cell.name}")
    flat = found[0].copy(cell.name).flatten()
    pins = []
    for label in flat.labels:
        if label.text in roles:
            key = f"{label.layer}/{label.texttype}"
            if key not in pin_layers:
                raise ValueError(f"{cell.name}: label {label.text} is on layer {key}, which pin_layers does not list")
            layer = tuple(pin_layers[key])
            shapes = [p for p in flat.polygons if (p.layer, p.datatype) == layer and p.contain(label.origin)]
            pins.append((label, shapes[0] if shapes else None))
    flat.remove(*flat.labels)
    return flat, pins


def build_array(b, rows: int, cols: int, out_gds: Path) -> ArrayLayout:
    columns, lines = b.columns.sequence("cols", cols), b.rows.sequence("rows", rows)
    order = {name: i for i, name in enumerate(b.columns.sizes)}
    loaded = {}
    top = gdstk.Cell(array_name(rows, cols))
    pins = {}
    for row_name, y0, row in lines:
        for column_name, x0, col in columns:
            key, orientation = b.tiles[row_name][order[column_name]]
            if key not in loaded:
                loaded[key] = _load(b.cells[key], b.roles, b.pin_layers)
            cell, cell_pins = loaded[key]
            flip_x, flip_y = orientation in ("MY", "R180"), orientation in ("MX", "R180")
            x = x0 + flip_x * b.columns.sizes[column_name]
            y = y0 + flip_y * b.rows.sizes[row_name]
            top.add(gdstk.Reference(cell, (x, y), rotation=math.pi if flip_x else 0, x_reflection=flip_x != flip_y))
            place = lambda point: (x - point[0] if flip_x else x + point[0], y - point[1] if flip_y else y + point[1])
            for label, shape in cell_pins:
                name = net_name(b, label.text, row, col)
                # One pin per net: if devices on a net are cut off, they end up on a net without a name and LVS fails.
                if shape is not None and name not in pins:
                    pins[name] = (f"{label.layer}/{label.texttype}", *place(label.origin))
                    top.add(gdstk.Label(name, place(label.origin), layer=label.layer, texttype=label.texttype))
                    top.add(gdstk.Polygon([place(p) for p in shape.points], shape.layer, shape.datatype))

    out = gdstk.Library()
    out.add(top, *(cell for cell, _ in loaded.values()))
    out.write_gds(out_gds)
    return ArrayLayout(top.name, (0, 0, b.columns.length("cols", cols), b.rows.length("rows", rows)), pins)


def bitline_positions(b, cols: int) -> tuple:
    """x of the bitlines of the first `cols` columns, from the left edge of the first one, and the pitch of such groups."""
    order = {name: i for i, name in enumerate(b.columns.sizes)}
    found, edges = {}, {}
    bottom = b.rows.sequence("rows", len(b.rows.bits))[0][0]  # the wires leave the array through the cells at its edge
    for name, x0, col in b.columns.sequence("cols", 2 * cols):
        if col is None:
            continue
        edges[col] = x0
        key, orientation = b.tiles[bottom][order[name]]
        for label, _ in _load(b.cells[key], b.roles, b.pin_layers)[1]:
            if b.roles[label.text] in ("bitline", "bitline_bar"):
                x = label.origin[0]
                found.setdefault(net_name(b, label.text, None, col),
                                 x0 + (b.columns.sizes[name] - x if orientation in ("MY", "R180") else x))
    return {net: round(x - edges[0], 6) for net, x in found.items() if int(net[3:]) < cols}, edges[cols] - edges[0]


def wordline_positions(b, rows: int) -> list:
    """y of the wordlines where they leave the array sideways, from its bottom."""
    out = []
    for name, y0, row in b.rows.sequence("rows", rows):
        if row is not None:
            flipped = b.tiles[name][0][1] in ("MX", "R180")
            out.append(round(y0 + (b.rows.sizes[name] - b.wordline_exit if flipped else b.wordline_exit), 6))
    return out
