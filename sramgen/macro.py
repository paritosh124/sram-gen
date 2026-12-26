"""The complete memory: core, replica column, decoders, control and flip-flops, wired, supplied and inside one well ring.

The array is at the origin, its column circuits below, its row circuits to the left. The replica column stands left of
those. Decoders, control and the flip-flops of address and control inputs are stacked below the row circuits, those of the
data inputs below the column circuits. Signals enter from below on the fourth metal, on which the supplies cross the macro
from bottom to top.
"""
from collections import defaultdict
from dataclasses import dataclass
from math import floor

import gdstk

from .assemble import SUPPLIES, assemble
from .cell import snap
from .flop import build_flops
from .logic import build_logic, column_decoder, control, decoder
from .replica import build_replica
from .row import predecode_lines
from .route import route
from .verify.metal import named_shapes, supply_wires
from .wiring import Canvas, Grid, draw_routes, grown, reach_grid, takes_via, tap_strap

SUPPLY = {"vdd": "vdd", "gnd": "gnd", "vpb": "vdd", "vnb": "gnd"}
# Distances between the blocks, chosen for the wires that have to pass
CHANNEL = 9.0  # column circuits to logic
SPACE = 3.0  # between other blocks
PINS = 3.5  # below the flip-flops
# The delay of the replica wordline in the control block fits this size. The complete memory was simulated with 8 columns.
MAX_ROWS, MAX_COLS = 64, 128


@dataclass(frozen=True)
class Macro:
    name: str
    boundary: tuple
    pins: dict  # signal -> x of its wire on the fourth metal, at the lower edge
    supplies: dict  # vdd and gnd -> x of each of their straps, wide enough for a via up to the chip above the array
    halo: float  # distance to keep around the boundary, so that another deep n-well may follow


def logic_blocks(t, rows: int) -> dict:
    """The blocks of gates, each with the net of the macro behind every one of its ports."""
    low, high = (n.bit_length() - 1 for n in predecode_lines(rows))
    if not high:
        raise ValueError(f"a macro needs at least 16 rows, got {rows}")
    address = [f"a{i}" for i in range(max(low, high))]
    lower, upper = decoder("row_low", address[:low], "low", "wl_en"), decoder("row_high", address[:high], "high")
    nets = lambda block, first: {f"a{i}": f"aq_{first + i}" for i in range(len(block.inputs))}
    return {
        "row_low": (lower, nets(lower, 2)),
        "row_high": (upper, nets(upper, 2 + low)),
        "control": (control(t.sizes["logic_delay"][2]), {"csb": "csb_q", "web": "web_q"}),
        "column_decoder": (column_decoder(address[:2]), {"a0": "aq_0", "a1": "aq_1"}),
    }


def registers(rows: int) -> list:
    """(pin, net behind its flip-flop) of every address and control input, from left to right."""
    bits = 2 + rows.bit_length() - 1
    return [*((f"a_{i}", f"aq_{i}") for i in range(bits)), ("web", "web_q"), ("csb", "csb_q")]


class _Builder:
    def __init__(self, t, name):
        self.t, self.top = t, gdstk.Cell(name)
        self.canvas, self.library, self.known = Canvas(self.top, t), gdstk.Library(), {}
        self.supplies, self.wires = [], {}  # (net, layer, box); block -> net -> [(layer, box)]
        self.edges = []

    def place(self, path, name: str, origin: tuple) -> tuple:
        """Put a block at `origin`. Its names stay behind."""
        cells = {c.name: c for c in gdstk.read_gds(path).cells}
        for cell in cells.values():
            for ref in list(cell.references):
                other = self.known.get(ref.cell.name)
                if other is not None and other is not ref.cell:  # drawn by an earlier block as well
                    cell.remove(ref)
                    cell.add(gdstk.Reference(other, ref.origin, ref.rotation, x_reflection=ref.x_reflection))
        for label in list(cells[name].labels):
            cells[name].remove(label)
        for key, cell in cells.items():
            if key not in self.known:
                self.known[key] = cell
                self.library.add(cell)
        self.top.add(gdstk.Reference(self.known[name], origin))
        (x0, y0), (x1, y1) = cells[name].bounding_box()
        box = _moved((x0, y0, x1, y1), origin)
        self.edges.append(box)
        return box

    def take(self, key: str, path, name: str, origin: tuple, nets: dict) -> None:
        """Learn the shapes of the block `key` on the two lower metals. `nets` maps its names to those of the macro."""
        wires = self.wires[key] = defaultdict(list)
        for layer, box, own in named_shapes(path, name, self.t, ("wire1", "wire2")):
            net = None if own is None else nets.get(own, own)
            box = _moved(box, origin)
            self.canvas.note(layer, box, net)
            if net:
                wires[net].append((layer, box))
        for polygon in next(c for c in gdstk.read_gds(path).cells if c.name == name).get_polygons():
            if (polygon.layer, polygon.datatype) == tuple(self.t.layers["via1"]):
                (x0, y0), (x1, y1) = polygon.bounding_box()
                self.canvas.note("via1", _moved((x0, y0, x1, y1), origin), None)

    def supply(self, path, name: str, origin: tuple, layer: str, nets: dict, width: tuple = None) -> list:
        """Remember the supply wires that cross a block, and return them. `width` replaces their ends in x."""
        found = []
        for own, box in supply_wires(path, name, self.t, layer):
            if own in nets:
                box = _moved(box, origin)
                found.append((nets[own], layer, (width[0], box[1], width[1], box[3]) if width else box))
        self.supplies += found
        return found


def _moved(box: tuple, origin: tuple) -> tuple:
    return tuple(snap(v + origin[i % 2]) for i, v in enumerate(box))


def build_macro(b, t, f, rows: int, cols: int, joined: int, workdir, out_gds) -> Macro:
    """`joined` replica cells pull the replica bitline."""
    if rows > MAX_ROWS or cols > MAX_COLS:
        raise ValueError(f"a macro has at most {MAX_ROWS} rows and {MAX_COLS} columns, got {rows} x {cols}")
    r, gap, blocks = t.rules, t.rules["array_gap"], logic_blocks(t, rows)
    name = f"sram_{4 * rows}x{cols // 4}"
    build = _Builder(t, name)
    canvas, top = build.canvas, build.top

    # The core, whose parts are known one by one
    core = assemble(b, t, rows, cols, workdir, workdir / "core.gds")
    build.place(workdir / "core.gds", core.name, (0, 0))
    first = next(x for _, x, col in b.columns.sequence("cols", cols) if col == 0)
    right = b.columns.length("cols", cols)
    height = b.rows.length("rows", rows)
    plain = {"vdd": "vdd", "gnd": "gnd"}
    columns_at, rows_at = (first, -gap), (-gap, 0)
    build.take("columns", workdir / "columns.gds", core.columns, columns_at, {"pre_d_b": "pre_b", **{f"din_{g}": f"dq_{g}" for g in range(cols // 4)}})
    build.take("rows", workdir / "rows.gds", core.rows, rows_at, {})
    column_straps = build.supply(workdir / "columns.gds", core.columns, columns_at, "wire2", plain)
    build.supply(workdir / "rows.gds", core.rows, rows_at, "wire2", plain)
    columns_box = _box_of(workdir / "columns.gds", core.columns, columns_at)
    rows_box = _box_of(workdir / "rows.gds", core.rows, rows_at)

    # The replica column. Its array has the supply wires of the main one at the same heights
    replica = build_replica(b, t, rows, joined, workdir, workdir / "replica.gds")
    small = _box_of(workdir / "replica.gds", replica.name, (0, 0))
    replica_at = (snap(rows_box[0] - SPACE - small[2]), 0)
    build.place(workdir / "replica.gds", replica.name, replica_at)
    build.take("replica", workdir / "replica.gds", replica.name, replica_at,
               {"vdd_columns": "vdd", **{inside: SUPPLY[own] for own, inside in SUPPLIES["array"].items()}})
    array = f"array_{rows}x{len(b.columns.bits)}"
    build.supply(workdir / "replica_array.gds", array, replica_at, "wire2", SUPPLY)
    build.supply(workdir / "replica_array.gds", array, (0, 0), "wire2", SUPPLY, (0, right))
    build.supplies += [(net, layer, box) for net in ("vdd", "gnd") for layer, box in build.wires["replica"][net]
                       if layer == "wire1" and box[3] < -gap and box[2] - box[0] > 3]  # the rails of its precharge

    # Logic and flip-flops below the row circuits
    y, wall = snap(small[1] - SPACE / 2), snap(columns_box[0] - CHANNEL)
    left = replica_at[0]
    for key, (block, nets) in blocks.items():
        layout = build_logic(block, t, workdir / f"{key}.gds")
        at = snap(wall - layout.right), snap(y - layout.top)
        build.place(workdir / f"{key}.gds", key, at)
        build.take(key, workdir / f"{key}.gds", key, at, nets)
        build.supply(workdir / f"{key}.gds", key, at, "wire1", plain)
        y, left = snap(y - layout.top + layout.bottom), min(left, snap(wall - layout.right + layout.left))
    inputs, groups = registers(rows), cols // 4
    pitch = f.width + f.tap_width
    bits = {f"{side}_{i}": pair[k] for i, pair in enumerate(inputs) for k, side in enumerate("dq")}
    build_flops(f, t, len(inputs), pitch, workdir / "address_flops.gds")
    data = {f"{side}_{g}": f"{net}_{g}" for g in range(groups) for side, net in (("d", "din"), ("q", "dq"))}
    group_pitch = snap((columns_box[2] - columns_box[0]) / groups)
    build_flops(f, t, groups, group_pitch, workdir / "data_flops.gds")
    for file, count, x, under, nets in (("address_flops", len(inputs), snap(wall - len(inputs) * pitch), y, bits),
                                        ("data_flops", groups, columns_box[0], columns_box[1], data)):
        own = _box_of(workdir / f"{file}.gds", f"flops_{count}", (0, 0))
        at = x, snap(under - SPACE - own[3])
        _rename(workdir / f"{file}.gds", f"flops_{count}", file)
        build.place(workdir / f"{file}.gds", file, at)
        build.take(file, workdir / f"{file}.gds", file, at, nets)
        build.supply(workdir / f"{file}.gds", file, at, "wire1", plain)

    # Everything lies in one deep n-well, closed by a ring of n-well
    x0, y0, x1, y1 = (f(e[k] for e in build.edges) for k, f in enumerate((min, min, max, max)))
    inside = x0, snap(y0 - PINS), x1, y1
    ring, outside = _well_ring(build, t, inside)
    build.supplies += [("vdd", "wire1", box) for box in ring]

    # Supplies on the fourth metal: over the straps of the column circuits, and evenly spaced elsewhere
    half = r["power_width"] / 2
    straps = [(net, snap((box[0] + box[2]) / 2)) for net, _, box in column_straps]
    for start, end, step in ((left, replica_at[0] - SPACE, r["power_pitch"]),
                             (replica_at[0] + small[0], replica_at[0] + small[2], (small[2] - small[0]) / 3),
                             (rows_box[0], rows_box[2], r["power_pitch"])):
        for i in range(max(2, floor((end - start) / step))):
            straps.append((("vdd", "gnd")[i % 2], snap(start + (i + 0.5) * step)))
    for net, x in straps:
        canvas.add("wire4", (x - half, outside[1], x + half, outside[3]), net)
    # Wide wires on the third metal join them above and below the circuits: vdd over the ring, gnd beside it
    # Above the logic, where no router needs the room, the straps are wide enough for the vias of the chip's grid
    pad, pad_low = (r["via4_size"] / 2 + r["wire4_via4"]), snap(rows_box[1] + r["route_pitch"] + r["wire4_space"])
    pads = [(net, (snap(x - pad), pad_low, snap(x + pad), outside[3])) for net, x in straps]
    for net, box in pads:
        canvas.add("wire4", box, net)
    ends = min(x for _, x in straps) - half, max(x for _, x in straps) + half
    for box in ring:
        middle = (box[1] + box[3]) / 2
        canvas.add("wire3", (ends[0], middle - half, ends[1], middle + half), "vdd")
    for low in (snap(inside[1] - 2 * half - r["wire3_space"]), snap(inside[3] + r["wire3_space"])):
        bus = ends[0], low, ends[1], snap(low + 2 * half)
        canvas.add("wire3", bus, "gnd")
        build.supplies.append(("gnd", "wire3", bus))
    # Inside the array the supply wires are too narrow for a via. The straps feed them from its upper and lower edge.
    build.supplies = [wire for wire in build.supplies if takes_via(t, *wire[1:])]
    reached, crossings, tapped = set(), 0, 0
    for net, x in straps:
        wires = [(layer, box) for own, layer, box in build.supplies if own == net and box[0] < x + half and box[2] > x - half]
        taps = tap_strap(canvas, net, (x - half, x + half), wires)
        reached.update((net, *wire) for wire in taps)
        crossings, tapped = crossings + len(wires), tapped + len(taps)
    missed = sorted({*build.supplies} - reached)
    if missed:
        raise ValueError(f"no supply strap reaches {missed[:5]}")
    if tapped < 0.95 * crossings:
        raise ValueError(f"only {tapped} of {crossings} crossings of straps and supply wires have room for a via")

    # Signals. The router stays off the array and the circuits at its edges
    grid = Grid(t, (inside[0], inside[1], inside[2], rows_box[1]))
    zones = [(columns_box[0] - 0.2, columns_box[1] - 0.2, right + 1, height), (rows_box[0], rows_box[1] - 0.2, right, height),
             (replica_at[0], -gap, replica_at[0] + small[2], height)]
    blocked, taken, terminals = grid.blocked(canvas, zones), set(), {}

    def reach(net, wire, extend=""):
        terminals.setdefault(net, []).append(reach_grid(canvas, grid, net, wire, blocked, taken, extend))

    def wires(block, net, layer):
        return [box for own, box in build.wires[block][net] if own == layer]

    controls = ["pre_b", "se", "we_b", *(f"sel_{c}{suffix}" for c in range(4) for suffix in ("", "_b"))]
    for net in controls:  # at the left edge of the column circuits, where a net may have several wires
        for box in {box[1]: box for box in wires("columns", net, "wire1") if box[0] < columns_box[0] + 0.05}.values():
            reach(net, ("wire1", box), "left")
    for net in [net for net in build.wires["rows"] if net.startswith(("low_", "high_"))]:
        reach(net, ("wire1", min(wires("rows", net, "wire1"), key=lambda box: box[1])), "down")
    reach("rwl", ("wire2", min(wires("replica", "rwl", "wire2"), key=lambda box: (box[2] - box[0], box[1]))), "down")
    ports = {"replica": ["pre_b", "rwe", "rbl"],
             **{key: [nets.get(port, port) for port in (*block.inputs, *block.outputs)] for key, (block, nets) in blocks.items()}}
    for key, nets in ports.items():
        longest = {net: max(wires(key, net, "wire1"), key=lambda box: box[2] - box[0]) for net in nets}
        for net, box in sorted(longest.items(), key=lambda item: item[1][2] - item[1][0]):  # the shortest has the least choice
            reach(net, ("wire1", box))
    for g in range(groups):
        for net in (f"dq_{g}", f"dout_{g}"):
            reach(net, ("wire2", min(wires("columns", net, "wire2"), key=lambda box: box[1])), "down")
    wanted = {"clk": terminals["clk"][0][0][1]}  # pin -> column of the grid it should be near
    for file, nets in (("address_flops", bits), ("data_flops", data)):
        reach("clk", ("wire1", max(wires(file, "clk", "wire1"), key=lambda box: box[2] - box[0])))
        for own, net in nets.items():
            if own.startswith("d"):
                reach(net, ("wire2", min(wires(file, net, "wire2"), key=lambda box: box[1])), "down")
                wanted[net] = terminals[net][0][0][1]
            else:
                reach(net, ("wire2", max(wires(file, net, "wire2"), key=lambda box: box[3])), "up")
    wanted |= {f"dout_{g}": terminals[f"dout_{g}"][0][0][1] for g in range(groups)}
    pins = {}
    for net, i in wanted.items():
        for column in sorted(range(grid.size[0]), key=lambda n: abs(n - i)):
            nodes = [(1, column, 0), (1, column, 1)]
            if not any(node in blocked or node in taken for node in nodes):
                break
        else:
            raise ValueError(f"no room for the pin {net}")
        terminals[net].append(nodes)
        taken.update(nodes)
        pins[net] = grid.at(column, 0)[0]
    paths = route(terminals, blocked, grid.size)
    draw_routes(canvas, grid, paths, terminals)

    # Pins at the lower edge, on the wires that leave the macro there
    wide = r["route_width"] / 2
    for net, x in pins.items():
        canvas.add("wire4", (x - wide, outside[1], x + wide, grid.at(0, 0)[1]), net)
    shapes = [(net, (x - wide, outside[1], x + wide, snap(outside[1] + 3 * wide))) for net, x in pins.items()] + pads
    layer, texttype = t.layers["wire4_label"]
    labelled = set()
    for net, box in shapes:
        canvas.add("wire4_pin", box, net)
        if net not in labelled:  # one label per supply: in simulations with wire resistance all its current enters there
            labelled.add(net)
            at = snap((box[0] + box[2]) / 2), snap((box[1] + box[3]) / 2)
            top.add(gdstk.Label(net, at, layer=layer, texttype=texttype))
    build.library.add(top)
    build.library.write_gds(out_gds)
    return Macro(name, outside, pins, {net: sorted({x for own, x in straps if own == net}) for net in ("vdd", "gnd")},
                 r["deep_well_space"] - 2 * r["deep_well_edge"])


def _box_of(path, name: str, origin: tuple) -> tuple:
    cell = next(c for c in gdstk.read_gds(path).cells if c.name == name)
    (x0, y0), (x1, y1) = cell.bounding_box()
    return _moved((x0, y0, x1, y1), origin)


def _rename(path, old: str, new: str) -> None:
    """Two rows of flip-flops may have the same length, and so the same name."""
    library = gdstk.read_gds(path)
    next(c for c in library.cells if c.name == old).name = new
    library.write_gds(path)


def _well_ring(build, t, inside: tuple) -> tuple:
    """Deep n-well under everything and a tapped n-well ring around it. Returns the four sides of the ring on the first
    metal, and the outer edge."""
    r, add = t.rules, build.canvas.add
    width = snap(r["deep_well_overlap"] + r["deep_well_edge"] + 0.17)
    inner = grown(inside, r["ring_gap"], r["ring_gap"])
    outer = tuple(snap(v) for v in grown(inner, width, width))
    add("deep_well", grown(outer, -r["deep_well_edge"], -r["deep_well_edge"]), None)
    middle = grown(inner, width / 2, width / 2)  # the line along the middle of the ring
    tap, metal, size = r["contact_size"] / 2 + r["tap_contact_end"], r["rail_width"] / 2, r["contact_size"]
    x0, y0, x1, y1 = middle

    def sides(half):
        return [(x0 - half, y0 - half, x1 + half, y0 + half), (x0 - half, y1 - half, x1 + half, y1 + half),
                (x0 - half, y0 - half, x0 + half, y1 + half), (x1 - half, y0 - half, x1 + half, y1 + half)]

    for layer, half in (("n_well", width / 2), ("tap", tap), ("n_implant", tap + r["implant_diffusion"]),
                        ("local", size / 2 + r["local_contact_end"]), ("wire1", metal)):
        for box in sides(half):
            add(layer, box, "vdd")
    step = size + max(r["contact_space"], r["local_via_space"])
    for a, z, fixed, flat in ((x0, x1, y0, True), (x0, x1, y1, True), (y0, y1, x0, False), (y0, y1, x1, False)):
        count = floor((z - a) / step)
        # The corners belong to the sides along x
        for i in range(count + 1) if flat else range(1, count):
            at = snap(a + i * (z - a) / count)
            x, y = (at, fixed) if flat else (fixed, at)
            for layer in ("contact", "local_via"):
                add(layer, (x - size / 2, y - size / 2, x + size / 2, y + size / 2), "vdd")
    return [tuple(snap(v) for v in box) for box in sides(metal)[:2]], outer
