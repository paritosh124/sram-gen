"""Tile a bitcell and its edge cells into an array. Everything about the cells comes from `Bitcell`."""
import math
from dataclasses import dataclass
from pathlib import Path

import gdstk

from .interface import array_name, net_name


@dataclass(frozen=True)
class ArrayLayout:
    name: str
    bbox: tuple  # everything drawn, including overhang
    boundary: tuple  # the grid, including edge cells
    pins: dict  # name -> (layer/texttype, x, y) of its lowest, leftmost label


def _load(cell, roles):
    """The cell flattened, with its pin labels removed and returned separately."""
    source = gdstk.read_gds(cell.gds)
    flat = next(c for c in source.cells if c.name == cell.name).copy(cell.name).flatten()
    labels = [label for label in flat.labels if label.text in roles]
    flat.remove(*flat.labels)
    return flat, labels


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
                loaded[key] = _load(b.cells[key], b.roles)
            cell, labels = loaded[key]
            flip_x, flip_y = orientation in ("MY", "R180"), orientation in ("MX", "R180")
            x = x0 + flip_x * b.columns.sizes[column_name]
            y = y0 + flip_y * b.rows.sizes[row_name]
            top.add(gdstk.Reference(cell, (x, y), rotation=math.pi if flip_x else 0, x_reflection=flip_x != flip_y))
            for label in labels:
                lx, ly = label.origin
                at = (x - lx if flip_x else x + lx, y - ly if flip_y else y + ly)
                name = net_name(b, label.text, row, col)
                top.add(gdstk.Label(name, at, layer=label.layer, texttype=label.texttype))
                pins.setdefault(name, (f"{label.layer}/{label.texttype}", *at))

    out = gdstk.Library()
    out.add(top, *(cell for cell, _ in loaded.values()))
    out.write_gds(out_gds)
    (x0, y0), (x1, y1) = top.bounding_box()
    return ArrayLayout(top.name, (x0, y0, x1, y1), (0, 0, b.columns.length("cols", cols), b.rows.length("rows", rows)),
                       pins)
