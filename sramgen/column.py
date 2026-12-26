"""Layouts of the circuits below a group of columns that share one data bit.

From the array downwards: precharge, column mux, sense amplifier, data latch, write driver. Bitlines and data lines are vertical
wires through all of them; selects, enables and supplies run sideways through every group.
"""
from dataclasses import dataclass

import gdstk

from .cell import Device, Port, add_pins, draw, fingers, snap


_SIDEWAYS = ("pre_b", "pre_d_b", "se", "we_b")  # controls that run through all groups, besides the selects


def size(t, name: str) -> tuple:
    """Width, number in parallel and length of a transistor in the technology file."""
    if name not in t.sizes:
        raise ValueError(f"the technology file has no size for {name}")
    width, number, *length = t.sizes[name]
    return width, number, length[0] if length else None


def _single(t, name):
    width, number, length = size(t, name)
    if number != 1:
        raise ValueError(f"{name}: the layout holds one transistor, not {number}")
    return lambda gate, left, right: Device(gate, left, right, width, length)


def _pairs(columns: int) -> list:
    """Bitlines from left to right. Every other column of the array is mirrored."""
    return [net for c in range(columns) for net in ((f"br_{c}", f"bl_{c}") if c % 2 == 0 else (f"bl_{c}", f"br_{c}"))]


def precharge(t, bitlines: dict, span: tuple):
    """vdd - br - bl - vdd - bl - br - vdd ...: both lines of a pair are tied to the supply and to each other."""
    p, row, left = _single(t, "precharge"), [], "vdd"
    for i, net in enumerate(_pairs(len(bitlines) // 2)):
        row.append(p("pre_b", left, net))
        left = net
        if i % 2:
            row.append(p("pre_b", net, "vdd"))
            left = "vdd"
    ports = {net: Port(x, True, True) for net, x in bitlines.items()}
    return draw("precharge", row, [], t, ports=ports, span=span, through=("pre_b",))


def mux(t, bitlines: dict, data: dict, span: tuple):
    """A transmission gate from each bitline to `dbl` or `dbr`."""
    rows = {}
    for kind, suffix in (("p", "_b"), ("n", "")):
        device, row = _single(t, f"mux_{kind}"), []
        for c in range(0, len(bitlines) // 2, 2):
            for side in ("br", "bl"):
                row += [None] * bool(row)
                row += [device(f"sel_{c}{suffix}", f"{side}_{c}", f"d{side}"),
                        device(f"sel_{c + 1}{suffix}", f"d{side}", f"{side}_{c + 1}")]
        rows[kind] = row
    ports = {net: Port(x, up=True) for net, x in bitlines.items()} | {net: Port(x, down=True) for net, x in data.items()}
    selects = tuple(f"sel_{c}{suffix}" for c in range(len(bitlines) // 2) for suffix in ("", "_b"))
    return draw("mux", rows["p"], rows["n"], t, ports=ports, span=span, through=selects)


def sense(t, data: dict, outputs: dict, span: tuple):
    """A latch that follows the data lines until `se` rises and then decides. `out` is high for a stored 1, `out_b` for a
    stored 0, and both are low while `se` is."""
    n, p, along = _single(t, "sense_n"), _single(t, "sense_p"), _single(t, "sense_pass")
    out_n, out_p, pre = _single(t, "sense_out_n"), _single(t, "sense_out_p"), _single(t, "precharge")
    width, number, length = size(t, "sense_tail")
    if along("", "", "").width != p("", "", "").width:
        raise ValueError("sense_pass and sense_p share their diffusion and need the same width")
    top = [along("se", "dbl", "s"), p("s_b", "s", "vdd"), p("s", "vdd", "s_b"), along("se", "s_b", "dbr"), None,
           pre("pre_d_b", "vdd", "dbl"), pre("pre_d_b", "dbl", "dbr"), pre("pre_d_b", "dbr", "vdd"), None,
           out_p("s_b", "out", "vdd"), out_p("s", "vdd", "out_b")]
    bottom = [None, n("s_b", "s", "tail"), n("s", "tail", "s_b"), None,
              *fingers("se", "tail", "gnd", width, number, length), None, None, None,
              out_n("s_b", "out", "gnd"), out_n("s", "gnd", "out_b")]
    ports = {net: Port(x, True, True) for net, x in data.items()} | {net: Port(x, down=True) for net, x in outputs.items()}
    return draw("sense", top, bottom, t, ports=ports, span=span, through=("pre_d_b", "se"))


def hold(t, outputs: dict, held: float, span: tuple):
    """Keeps the last read on `dout`: two NAND gates set or reset the other two, but only while `se` is high."""
    n, p = _single(t, "hold_n"), _single(t, "hold_p")
    top = [p("out", "vdd", "set_b"), p("se", "set_b", "vdd"), p("se", "vdd", "reset_b"), p("out_b", "reset_b", "vdd"), None,
           p("set_b", "vdd", "q"), p("q_b", "q", "vdd"), p("q", "vdd", "q_b"), p("reset_b", "q_b", "vdd"), None,
           *fingers("q_b", "vdd", "dout", *size(t, "hold_out_p"))]
    bottom = [n("out", "set_b", "x0"), n("se", "x0", "gnd"), n("se", "gnd", "x1"), n("out_b", "x1", "reset_b"), None,
              n("set_b", "q", "x2"), n("q_b", "x2", "gnd"), n("q", "gnd", "x3"), n("reset_b", "x3", "q_b"), None,
              *fingers("q_b", "gnd", "dout", *size(t, "hold_out_n"))]
    ports = {net: Port(x, up=True) for net, x in outputs.items()} | {"dout": Port(held, down=True)}
    return draw("hold", top, bottom, t, ports=ports, span=span, through=("se",))


def write(t, data: dict, din: float, span: tuple):
    """Pulls `dbl` low for a 0 and `dbr` low for a 1 while `we_b` is low."""
    nor_n, nor_p = _single(t, "write_nor_n"), _single(t, "write_nor_p")
    inv_n, inv_p = _single(t, "write_inv_n"), _single(t, "write_inv_p")
    width, number, length = size(t, "write_pull")
    top = [nor_p("we_b", "vdd", "x0"), nor_p("din", "x0", "low_bl"), None,
           nor_p("din_b", "low_br", "x1"), nor_p("we_b", "x1", "vdd"), None, inv_p("din", "vdd", "din_b")]
    bottom = [nor_n("we_b", "low_bl", "gnd"), nor_n("din", "gnd", "low_bl"), None,
              nor_n("din_b", "low_br", "gnd"), nor_n("we_b", "gnd", "low_br"), None, inv_n("din", "gnd", "din_b"), None,
              *fingers("low_bl", "dbl", "gnd", width, number, length), None,
              *fingers("low_br", "dbr", "gnd", width, number, length)]
    ports = {net: Port(x, up=True) for net, x in data.items()} | {"din": Port(din, down=True)}
    return draw("write", top, bottom, t, ports=ports, span=span, through=("we_b",))


@dataclass(frozen=True)
class StackLayout:
    name: str
    far: float  # the edge away from the array; the edge at the array is at 0
    pins: dict
    edge: list = ()  # (net, position) of each wire of the first metal that ends at the side of the layout


def build_columns(t, bitlines: dict, pitch: float, groups: int, out_gds) -> StackLayout:
    """Draw `groups` groups side by side below y = 0. `bitlines` maps the lines of one group to their x from its left
    edge; the groups are `pitch` apart."""
    names, bitlines = sorted(bitlines, key=bitlines.get), sorted(bitlines.values())
    if names != _pairs(4):
        raise ValueError(f"the circuits fit bitlines in the order {_pairs(4)}, got {names}")
    # Two vertical wires fit between each pair of bitlines and the next: data lines, input, output and supplies
    ends = [*bitlines[2::2], pitch + bitlines[0]]
    slots = [snap(low + (high - low) * part / 3) for low, high in zip(bitlines[1::2], ends) for part in (1, 2)]
    vertical = dict(zip(("out", "vdd", "dbl", "gnd", "vdd_2", "dbr", "din", "gnd_2"), slots))
    vertical |= {"out_b": bitlines[2], "dout": bitlines[4]}  # below the mux the places of the bitlines are free

    # The widest circuit, with 26 grid columns, decides where the first contact column is
    widest = 26 * (t.rules["local_width"] + t.rules["local_space"])
    start = snap((pitch - widest) / 2)
    at = {net: snap(x - start) for net, x in (*zip(names, bitlines), *vertical.items())}
    lines, data, span = {net: at[net] for net in names}, {net: at[net] for net in ("dbl", "dbr")}, (-start, pitch - start)
    outputs = {net: at[net] for net in ("out", "out_b")}
    cells = [precharge(t, lines, span), mux(t, lines, data, span), sense(t, data, outputs, span),
             hold(t, outputs, at["dout"], span), write(t, data, at["din"], span)]
    passing = {3: ("dbl", "dbr"), 4: ("dout",)}  # nets that only cross a cell

    group, y, pins, rails, edge = gdstk.Cell("column_group"), 0.0, {}, [], []
    for i, layout in enumerate(cells):
        flipped = i == 0  # the rail of the precharge joins that of the mux, and so do their wells
        origin = y + layout.bottom if flipped else y - layout.top
        turn = -1 if flipped else 1
        group.add(gdstk.Reference(layout.cell, (start, origin), x_reflection=flipped))
        for net, (x, height) in layout.pins.items():
            point = snap(x + start), snap(origin + turn * height)
            pins.setdefault(net, point)
            if net in _SIDEWAYS or net.startswith("sel_"):
                edge.append((net, point[1]))
        rails += [(net, snap(origin + turn * height)) for net, height in layout.rails.items()]
        for net in passing.get(i, ()):
            _wire(group, t, vertical[net], y, snap(y - layout.top + layout.bottom), t.rules["wire2_width"])
        y = snap(y - layout.top + layout.bottom)
    for name in ("vdd", "gnd", "vdd_2", "gnd_2"):
        _wire(group, t, vertical[name], 0, y, t.rules["strap_width"])
        for net, height in rails:
            if name.startswith(net):
                half = t.rules["via1_size"] / 2
                layer, datatype = t.layers["via1"]
                group.add(gdstk.rectangle((vertical[name] - half, height - half), (vertical[name] + half, height + half),
                                          layer=layer, datatype=datatype))

    top = gdstk.Cell(f"columns_{4 * groups}")
    named = {}
    for g in range(groups):
        top.add(gdstk.Reference(group, (snap(g * pitch), 0)))
        for net, (x, height) in pins.items():
            if net in ("dbl", "dbr", "out", "out_b"):
                continue
            if net[:3] in ("bl_", "br_"):
                net = f"{net[:3]}{4 * g + int(net[3:])}"
            elif net in ("dout", "din"):
                net = f"{net}_{g}"
            named.setdefault(net, (snap(x + g * pitch), height))
        # A name without a pin shape, so no port: only for measurements inside the circuit
        layer, texttype = t.layers["wire1_label"]
        for net in ("dbl", "dbr"):
            x, height = pins[net]
            top.add(gdstk.Label(f"{net}_{g}", (snap(x + g * pitch), height), layer=layer, texttype=texttype))
    add_pins(top, named, t)
    library = gdstk.Library()
    library.add(top, *top.dependencies(True))
    library.write_gds(out_gds)
    return StackLayout(top.name, y, named, edge)


def _wire(cell, t, x: float, y0: float, y1: float, width: float) -> None:
    layer, datatype = t.layers["wire2"]
    cell.add(gdstk.rectangle((snap(x - width / 2), min(y0, y1)), (snap(x + width / 2), max(y0, y1)), layer=layer,
                             datatype=datatype))
