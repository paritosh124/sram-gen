"""Tile a bitcell into an array. Everything about the cell comes from `Bitcell`."""
import math
from dataclasses import dataclass
from pathlib import Path

import gdstk

from .interface import array_name, check_size, net_name


@dataclass(frozen=True)
class ArrayLayout:
    name: str
    bbox: tuple  # everything drawn, including overhang and end rows
    boundary: tuple  # the bitcells alone: columns and rows times the pitch
    pins: dict  # name -> (layer/texttype, x, y) of its lowest, leftmost label


def placements(b, rows: int):
    """(row, cell) for every row, including the end rows below and above the array."""
    ends = len(b.end_rows)
    for row in range(-ends, rows + ends):
        if 0 <= row < rows:
            yield row, b
        else:
            yield row, b.end_rows[-row - 1 if row < 0 else row - rows]


def _load(cell):
    """The cell flattened, with its pin labels removed and returned separately."""
    source = gdstk.read_gds(cell.gds)
    flat = next(c for c in source.cells if c.name == cell.name).copy(cell.name).flatten()
    labels = [label for label in flat.labels if label.text in cell.ports]
    flat.remove(*flat.labels)
    return flat, labels


def build_array(b, rows: int, cols: int, out_gds: Path) -> ArrayLayout:
    """Mirror cells about their origin in odd columns and rows, so neighbours share contacts."""
    check_size(b, rows, cols)
    loaded = {cell.name: _load(cell) for cell in [b, *b.end_rows]}

    top = gdstk.Cell(array_name(rows, cols))
    pins = {}
    for row, spec in placements(b, rows):
        cell, labels = loaded[spec.name]
        for col in range(cols):
            flip_x = b.mirror_x and col % 2 == 1
            flip_y = b.mirror_y and row % 2 == 1
            x = (col + flip_x) * b.pitch_x
            y = (row + flip_y) * b.pitch_y
            top.add(gdstk.Reference(cell, (x, y), rotation=math.pi if flip_x else 0,
                                    x_reflection=flip_x != flip_y))
            for label in labels:
                lx, ly = label.origin
                at = (x - lx if flip_x else x + lx, y - ly if flip_y else y + ly)
                name = net_name(b, label.text, row, col, rows)
                top.add(gdstk.Label(name, at, layer=label.layer, texttype=label.texttype))
                pins.setdefault(name, (f"{label.layer}/{label.texttype}", *at))

    out = gdstk.Library()
    out.add(top, *(cell for cell, _ in loaded.values()))
    out.write_gds(out_gds)
    (x0, y0), (x1, y1) = top.bounding_box()
    return ArrayLayout(top.name, (x0, y0, x1, y1), (0, 0, cols * b.pitch_x, rows * b.pitch_y), pins)
