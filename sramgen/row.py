"""Layout of the circuits beside the rows of the array: a NAND gate and a driver for each wordline.

The cells lie on their side, each as high as two rows. From the array outwards: the driver of the even row, the driver of
the odd row, the gate of the even row, the gate of the odd row. The lines of the predecoder run past all rows, through the channels of the gates.
Between the two outputs of a pair, a strap on the second metal joins all rails of one supply: vdd and gnd in turn.
"""
from math import pi

import gdstk

from .cell import Port, add_pins, draw, fingers, snap
from .column import StackLayout, _single, size


def predecode_lines(rows: int) -> tuple:
    """How many lines select a row within a block of rows, and how many select the block."""
    if type(rows) is not int or rows < 4 or rows & (rows - 1):
        raise ValueError(f"rows must be a power of two from 4 on, got {rows!r}")
    low = min(rows, 8)
    return low, rows // low


def build_rows(t, wordlines: list, out_gds) -> StackLayout:
    """`wordlines` are their y in the array. The layout keeps these y; its right edge is at x = 0."""
    rows = len(wordlines)
    low, high = predecode_lines(rows)
    pitch = snap(wordlines[2] - wordlines[0])
    if any(abs(wordlines[i + 2] - wordlines[i] - pitch) > 1e-6 for i in range(rows - 2)):
        raise ValueError("the wordlines of every other row must be evenly spaced")
    bottom = snap((wordlines[0] + wordlines[1] - pitch) / 2)  # of the first pair
    # Heights within a pair for wires on the second metal: wordlines, inputs of the drivers, and a strap between those
    lines = [snap(y - bottom) for y in wordlines[:2]]
    inputs = [snap(pitch * part) for part in (0.36, 0.64)]
    strap = snap(pitch / 2)
    top, pins, tracks, rails = gdstk.Cell(f"rows_{rows}"), {}, {}, set()

    def cell(name, pfets, nfets, ports, through=()):
        """The cell in the middle of its place, which is one pair of rows high, and where its first column is."""
        grid = t.rules["local_width"] + t.rules["local_space"]
        start = snap((pitch - grid * 2 * max(len(pfets), len(nfets))) / 2)
        ports = {net: Port(snap(y - start), up, not up) for net, (y, up) in ports.items()}
        return draw(name, pfets, nfets, t, span=(-start, snap(pitch - start)), ports=ports, through=through), start

    def box(layer, x0, y0, x1, y1):
        number, datatype = t.layers[layer]
        top.add(gdstk.rectangle((snap(x0), snap(y0)), (snap(x1), snap(y1)), layer=number, datatype=datatype))

    def place(made, right, mirrored, y):
        """Right edge at `right`; the supply side points left, or right if mirrored. Yields each net and its pin."""
        layout, start = made
        origin = right - layout.top if mirrored else right + layout.bottom
        top.add(gdstk.Reference(layout.cell, (snap(origin), snap(y + start)), rotation=pi / 2, x_reflection=mirrored))
        rails.update((net, snap(origin + height if mirrored else origin - height)) for net, height in layout.rails.items())
        for net, (x, height) in layout.pins.items():
            yield net, (snap(origin + height if mirrored else origin - height), snap(y + start + x))

    drivers = [cell(f"row_drive_{odd}", *(fingers("in", supply, "out", *size(t, f"row_drive_{kind}"))
                                          for kind, supply in (("p", "vdd"), ("n", "gnd"))),
                    {"out": (lines[odd], bool(odd)), "in": (inputs[odd], not odd)}) for odd in (0, 1)]
    n, p = _single(t, "row_nand_n"), _single(t, "row_nand_p")
    half = t.rules["wire2_width"] / 2
    for pair in range(rows // 2):
        y, right = snap(bottom + pair * pitch), 0
        gates = []
        for odd in (0, 1):
            row = 2 * pair + odd
            select, block = f"low_{row % low}", f"high_{row // low}"
            shared = f"high_{pair % high}"  # joins the two wires of this line, one in each gate
            through = (*(f"low_{i}" for i in range(odd, low, 2)), *(f"high_{i}" for i in range(high)))
            gates.append(cell(f"row_nand_{row}", [p(select, "vdd", "out"), p(block, "out", "vdd")],
                              [n(select, "gnd", "x"), n(block, "x", "out")],
                              {"out": (inputs[odd], bool(odd)), shared: (lines[0], True)}, through))
        # Each part, and the wire that crosses it on the way from a part further out
        for i, (made, crossing) in enumerate(zip((*drivers, *gates), (lines[1], inputs[0], inputs[1], None))):
            odd = i % 2
            for net, at in place(made, right, bool(odd), y):
                if net in ("in", "out"):
                    if net == "out" and i < 2:
                        pins[f"wl_{2 * pair + odd}"] = at
                    continue
                if net not in ("vdd", "gnd") and tracks.setdefault((odd, net), at[0]) != at[0]:
                    raise ValueError(f"{made[0].cell.name}: {net} does not meet the wire of the row below")
                pins.setdefault(net, at)
            left = snap(right - (made[0].top - made[0].bottom))
            if crossing is not None:
                box("wire2", left, y + crossing - half, right, y + crossing + half)
            right = left
    for pair in range(rows // 2):
        y, wide, via = bottom + pair * pitch + strap, t.rules["strap_width"] / 2, t.rules["via1_size"] / 2
        box("wire2", left, y - wide, 0, y + wide)
        for net, x in sorted(rails):
            if net == ("vdd", "gnd")[pair % 2]:
                box("via1", x - via, y - via, x + via, y + via)
    add_pins(top, pins, t)
    library = gdstk.Library()
    library.add(top, *top.dependencies(True))
    library.write_gds(out_gds)
    return StackLayout(top.name, left, pins)
