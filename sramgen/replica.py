"""A column of bitcells that shows how long the bitlines need: its bitline `rbl` falls during every access.

It is an array of its own, as high as the main one, with the smallest number of columns. The wordlines of its lowest rows
are joined to `rwl`, the others to ground, so several cells pull `rbl` at once. These cells hold 0: every write pulls `rbl`
low through `rwe` while `rwl` is high.
"""
import gdstk

from .array import bitline_positions, build_array, wordline_positions
from .assemble import SUPPLIES, _box, _join_bitline
from .cell import Port, add_pins, draw, fingers, snap
from .column import StackLayout, _single, size
from .verify.metal import supply_wires


def _end(t, bitlines: dict, first: str):
    """The precharge of all bitlines, and the transistor that pulls `first` low."""
    p, row, left = _single(t, "precharge"), [], "vdd"
    names = sorted(bitlines, key=bitlines.get)
    for i, net in enumerate(names):
        row.append(p("pre_b", left, net))
        left = net
        if i % 2:
            row.append(p("pre_b", net, "vdd"))
            left = "vdd"
    ports = {net: Port(x, up=True) for net, x in bitlines.items()} | {"pre_b": None, "rwe": None}
    return draw("replica_end", row, fingers("rwe", first, "gnd", *size(t, "replica_pull")), t, ports=ports)


REPLICA_CELLS = 4  # cells that pull the replica bitline of a macro; the delay of the control block fits this number


def build_replica(b, t, rows: int, joined: int, workdir, out_gds) -> StackLayout:
    """The array has its lower left corner at the origin. `joined` wordlines are on `rwl`."""
    if not 0 < joined < rows:
        raise ValueError(f"joined must be from 1 to {rows - 1}, got {joined!r}")
    r, cols = t.rules, len(b.columns.bits)
    array = build_array(b, rows, cols, workdir / "replica_array.gds")
    source = gdstk.read_gds(workdir / "replica_array.gds")
    cell = next(c for c in source.cells if c.name == array.name)
    top, library, pins = gdstk.Cell(f"replica_{rows}x{joined}"), gdstk.Library(), {}
    supplies = SUPPLIES["array"]
    for label in cell.labels:
        if label.text in supplies:
            top.add(gdstk.Label(supplies[label.text], label.origin, layer=label.layer, texttype=label.texttype))
            layers = {tuple(layer) for layer in b.pin_layers.values()}
            top.add(next(p for p in cell.polygons if (p.layer, p.datatype) in layers and p.contain(label.origin)).copy())
    cell.remove(*cell.labels)
    top.add(gdstk.Reference(cell, (0, 0)))

    first = next(x for _, x, col in b.columns.sequence("cols", cols) if col == 0)
    lines = {net: snap(first + x) for net, x in bitline_positions(b, cols)[0].items()}
    end = _end(t, lines, "bl_0")
    # The supply rail of the precharge lies next to the array, as in the column circuits; its ports then face the array
    top.add(gdstk.Reference(end.cell, (0, snap(-r["array_gap"] - end.top))))
    for i, x in enumerate(sorted(lines.values())):
        _join_bitline(top, t, x, i % 2)

    # A bar on the second metal left of the array: below on rwl, above on the ground of the array
    half, bar = r["wire2_width"] / 2, (snap(-r["array_gap"] / 4 - r["wire2_width"]), snap(-r["array_gap"] / 4))
    exits = wordline_positions(b, rows)
    for y in exits:
        _box(top, t, "wire2", bar[0], y - half, r["array_overlap"], y + half)
    grounds = [box for net, box in supply_wires(workdir / "replica_array.gds", array.name, t, "wire2") if net == "gnd"]
    _, low, _, high = max(grounds, key=lambda box: box[1])
    _box(top, t, "wire2", bar[0], exits[joined] - half, bar[1], high)
    _box(top, t, "wire2", bar[0], low, r["array_overlap"], high)
    _box(top, t, "wire2", bar[0], exits[0] - half, bar[1], exits[joined - 1] + half)

    down = snap(-r["array_gap"] - end.top)
    pins = {net: (x, snap(y + down)) for net, (x, y) in end.pins.items() if net in ("pre_b", "rwe", "gnd")}
    pins |= {"vdd_columns": (end.pins["vdd"][0], snap(end.pins["vdd"][1] + down)),
             "rbl": (end.pins["bl_0"][0], snap(end.pins["bl_0"][1] + down))}
    # rwl gets its name on the first metal
    x, y = snap((bar[0] + bar[1]) / 2), exits[0]
    via, side, tip = r["via1_size"] / 2, r["via1_size"] / 2 + r["wire1_via1"], r["via1_size"] / 2 + r["wire1_via1_end"]
    _box(top, t, "via1", x - via, y - via, x + via, y + via)
    _box(top, t, "wire1", x - side, y - tip, x + side, y + tip)
    _box(top, t, "wire2", x - side, y - tip, x + side, y + tip)
    pins["rwl"] = (x, y)
    add_pins(top, pins, t)
    library.add(top, *top.dependencies(True))
    library.write_gds(out_gds)
    return StackLayout(top.name, snap(down + end.bottom), pins)
