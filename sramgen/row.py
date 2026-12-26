"""Layout of the circuits beside the rows of the array: a NAND gate and a driver for each wordline.

The cells lie on their side, each as high as two rows. From the array outwards: the drivers of both rows, the gate of the
even row, the gate of the odd row. The lines of the predecoder run past all rows, through the channels of the gates.
Between the two outputs of a pair, a strap on the second metal joins all rails of one supply: vdd and gnd in turn.
"""
from math import pi

import gdstk

from .cell import Device, Port, add_pins, draw, snap
from .column import StackLayout, _single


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
    start = snap((pitch - 4 * (t.rules["local_width"] + t.rules["local_space"])) / 2)
    span = (-start, snap(pitch - start))
    lines = [snap(y - bottom - start) for y in wordlines[:2]]
    gates = [snap(pitch * part - start) for part in (0.36, 0.64)]  # outputs of the gates, clear of the wordlines and the strap

    n, p = _single(t, "row_drive_n"), _single(t, "row_drive_p")
    driver = draw("row_drive", [p("wlb_0", "wl_0", "vdd"), p("wlb_1", "vdd", "wl_1")],
                  [n("wlb_0", "wl_0", "gnd"), n("wlb_1", "gnd", "wl_1")], t, span=span,
                  ports={f"wlb_{i}": Port(gates[i], up=True) for i in (0, 1)}
                  | {f"wl_{i}": Port(lines[i], down=True) for i in (0, 1)})
    n, p = _single(t, "row_nand_n"), _single(t, "row_nand_p")
    top, pins, tracks, rails = gdstk.Cell(f"rows_{rows}"), {}, {}, set()

    def place(layout, right, mirrored, y):
        """Right edge at `right`; the supply side points left, or right if mirrored. Yields each net and its pin."""
        origin = right - layout.top if mirrored else right + layout.bottom
        top.add(gdstk.Reference(layout.cell, (snap(origin), y), rotation=pi / 2, x_reflection=mirrored))
        rails.update((net, snap(origin + height if mirrored else origin - height)) for net, height in layout.rails.items())
        for net, (x, height) in layout.pins.items():
            yield net, (snap(origin + height if mirrored else origin - height), snap(y + x))

    left = 0
    for pair in range(rows // 2):
        y = snap(bottom + pair * pitch + start)
        for net, at in place(driver, 0, False, y):
            pins.setdefault(f"wl_{2 * pair + int(net[3:])}" if net[:3] == "wl_" else net, at)
        right = snap(driver.bottom - driver.top)
        for odd in (0, 1):
            row = 2 * pair + odd
            select, block = f"low_{row % low}", f"high_{row // low}"
            shared = f"high_{pair % high}"  # joins the two wires of this line on both sides
            through = (*(f"low_{i}" for i in range(odd, low, 2)), *(f"high_{i}" for i in range(high)))
            ports = {"out": Port(gates[odd], up=not odd, down=bool(odd)), shared: Port(lines[0], down=True)}
            gate = draw(f"row_nand_{row}", [p(select, "vdd", "out"), p(block, "out", "vdd")],
                        [n(select, "gnd", "x"), n(block, "x", "out")], t, span=span, through=through, ports=ports)
            for net, at in place(gate, right, not odd, y):
                if net != "out":
                    if net not in ("vdd", "gnd") and tracks.setdefault((odd, net), at[0]) != at[0]:
                        raise ValueError(f"{gate.cell.name}: {net} does not meet the wire of the row below")
                    pins.setdefault(net, at)
            left = snap(right - (gate.top - gate.bottom))
            if odd:  # across the gate of the even row
                x0, half = snap(driver.bottom - driver.top), t.rules["wire2_width"] / 2
                layer, datatype = t.layers["wire2"]
                top.add(gdstk.rectangle((right, y + gates[1] - half), (x0, y + gates[1] + half), layer=layer,
                                        datatype=datatype))
            right = left
    for pair in range(rows // 2):
        y, half = snap(bottom + (pair + 0.5) * pitch), t.rules["strap_width"] / 2
        layer, datatype = t.layers["wire2"]
        top.add(gdstk.rectangle((left, y - half), (0, y + half), layer=layer, datatype=datatype))
        half, (layer, datatype) = t.rules["via1_size"] / 2, t.layers["via1"]
        for net, x in sorted(rails):
            if net == ("vdd", "gnd")[pair % 2]:
                top.add(gdstk.rectangle((x - half, y - half), (x + half, y + half), layer=layer, datatype=datatype))
    pins = {net: at for net, at in pins.items() if not net.startswith("wlb_")}
    add_pins(top, pins, t)
    library = gdstk.Library()
    library.add(top, *top.dependencies(True))
    library.write_gds(out_gds)
    return StackLayout(top.name, left, pins)
