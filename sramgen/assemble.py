"""Put the array and the circuits around it into one layout."""
from dataclasses import dataclass

import gdstk

from .array import bitline_positions, build_array, wordline_positions
from .cell import snap
from .column import build_columns
from .row import build_rows

# Supplies that share no metal yet have names of their own. The substrate joins the grounds of columns and rows. The array
# lies in deep n-well, so its p-well is apart from the substrate.
SUPPLIES = {"array": {"vdd": "vdd_array", "gnd": "gnd_array", "vpb": "vdd_well", "vnb": "gnd_well"},
            "columns": {"vdd": "vdd_columns"}, "rows": {"vdd": "vdd_rows"}}


@dataclass(frozen=True)
class Assembly:
    name: str
    array: str  # names of the parts
    columns: str
    rows: str


def assemble(b, t, rows: int, cols: int, workdir, out_gds) -> Assembly:
    """The array with its column circuits below and its row circuits to the left, joined at every bitline and wordline."""
    group = 4
    if cols % group:
        raise ValueError(f"cols must be a multiple of {group}, got {cols}")
    array = build_array(b, rows, cols, workdir / "array.gds")
    bitlines, pitch = bitline_positions(b, group)
    first = next(x for _, x, col in b.columns.sequence("cols", cols) if col == 0)
    columns = build_columns(t, bitlines, pitch, cols // group, workdir / "columns.gds")
    wordlines = wordline_positions(b, rows)
    beside = build_rows(t, wordlines, workdir / "rows.gds")

    gap = t.rules["array_gap"]
    top = gdstk.Cell(f"core_{rows}x{cols}")
    library, named = gdstk.Library(), set()
    pin_layers = {tuple(t.layers["wire1_pin"]), *(tuple(layer) for layer in b.pin_layers.values())}
    for part, layout, origin in (("array", array, (0, 0)), ("columns", columns, (first, -gap)), ("rows", beside, (-gap, 0))):
        source = gdstk.read_gds(workdir / f"{part}.gds")
        cell = next(c for c in source.cells if c.name == layout.name)
        # One name per net, at the top. A second one would hide a missing connection between two parts.
        for label in cell.labels:
            if label.text not in layout.pins:
                continue  # inside the part only
            net = SUPPLIES[part].get(label.text, label.text)
            if net not in named:
                named.add(net)
                x, y = label.origin
                top.add(gdstk.Label(net, (x + origin[0], y + origin[1]), layer=label.layer, texttype=label.texttype))
                # Only a label on a pin shape of its own cell becomes a port
                shapes = [p for p in cell.polygons if (p.layer, p.datatype) in pin_layers and p.contain(label.origin)]
                if not shapes:
                    raise ValueError(f"{layout.name}: {label.text} has no pin")
                top.add(shapes[0].copy().translate(*origin))
        cell.remove(*cell.labels)
        top.add(gdstk.Reference(cell, origin))
        library.add(cell, *cell.dependencies(True))
    for y in wordlines:
        _box(top, t, "wire2", -gap, y - t.rules["wire2_width"] / 2, t.rules["array_overlap"], y + t.rules["wire2_width"] / 2)
    for c in range(cols // group):
        for i, x in enumerate(sorted(bitlines.values())):
            _join_bitline(top, t, snap(first + c * pitch + x), i % 2)
    library.add(top)
    library.write_gds(out_gds)
    return Assembly(top.name, array.name, columns.name, beside.name)


def _box(cell, t, layer, x0, y0, x1, y1):
    number, datatype = t.layers[layer]
    cell.add(gdstk.rectangle((snap(x0), snap(y0)), (snap(x1), snap(y1)), layer=number, datatype=datatype))


def _join_bitline(cell, t, x: float, second: bool) -> None:
    """From the first metal of the array to the second of the columns. Neighbours have their vias at different heights,
    because two pads do not fit side by side."""
    r = t.rules
    via, half1, half2 = r["via1_size"] / 2, r["wire1_width"] / 2, r["wire2_width"] / 2
    y = -r["array_gap"] / 2 + (1 if second else -1) * r["array_gap"] / 5
    _box(cell, t, "wire1", x - half1, y, x + half1, r["array_overlap"])
    _box(cell, t, "wire2", x - half2, -r["array_gap"], x + half2, y)
    _box(cell, t, "via1", x - via, y - via, x + via, y + via)
    for layer, side, end in (("wire1", "wire1_via1", "wire1_via1_end"), ("wire2", "wire2_via1", "wire2_via1_end")):
        _box(cell, t, layer, x - via - r[side], y - via - r[end], x + via + r[side], y + via + r[end])
