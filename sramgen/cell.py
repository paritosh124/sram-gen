"""Draw a cell from a list of transistors: a row of PFETs above a row of NFETs, wired in the channel between them.

Contacts sit on one grid of columns, sources and drains alternating with gates. In every column a strip of local
interconnect runs from the transistor into the channel, up to the horizontal wire of its net. Sources on a supply go the
other way, to the rail beyond their row, which also holds the well taps. A port may have a vertical wire of its own on
the next metal, at any x.
"""
from dataclasses import dataclass
from math import floor

import gdstk

from .tech import GRID


@dataclass(frozen=True)
class Device:
    gate: str
    left: str
    right: str
    width: float
    length: float = None  # None for the shortest legal gate


@dataclass(frozen=True)
class Port:
    """A vertical wire at `x`, from the net's track to the top or bottom of the cell or both."""
    x: float
    up: bool = False
    down: bool = False


@dataclass(frozen=True)
class CellLayout:
    cell: gdstk.Cell
    bottom: float
    top: float
    left: float
    right: float
    pins: dict  # net -> a point on a horizontal wire of it
    rails: dict  # supply -> y of the middle of its rail


def fingers(gate: str, left: str, right: str, width: float, number: int, length: float = None) -> list:
    """`number` transistors in parallel that share their sources and drains."""
    nets = (left, right)
    return [Device(gate, nets[i % 2], nets[1 - i % 2], width, length) for i in range(number)]


def snap(value: float) -> float:
    return round(round(value / GRID) * GRID, 6)


def _place(devices: list) -> tuple:
    """Columns of a row: [(column, net)] of the diffusion contacts, [(column, device)] of the gates, and the diffusions
    as (first column, last column, width). None in `devices` separates two diffusions; each further None skips two
    columns more."""
    contacts, gates, islands = [], [], []
    column, previous = 0, None
    for device in devices:
        if device is None:
            column, previous = column + 2, None
            continue
        if previous and previous.right == device.left and previous.width == device.width:
            islands[-1][1] = column + 2
        else:
            if previous:
                column += 2
            contacts.append((column, device.left))
            islands.append([column, column + 2, device.width])
        gates.append((column + 1, device))
        contacts.append((column + 2, device.right))
        column, previous = column + 2, device
    return contacts, gates, islands


def _tracks(spans: dict, below: dict, spacing: float) -> list:
    """Assign nets to tracks from the bottom up. A net comes after every net in `below[net]`."""
    waiting, done, tracks = dict(sorted(spans.items(), key=lambda item: item[1])), set(), []
    while waiting:
        track, end = [], float("-inf")
        for net, (left, right) in waiting.items():
            if below.get(net, set()) <= done and left >= end + spacing:
                track.append(net)
                end = right
        if not track:
            raise ValueError(f"cannot wire {', '.join(sorted(waiting))}: each has to be below another of them")
        tracks.append(track)
        done.update(track)
        for net in track:
            del waiting[net]
    return tracks


def add_pins(cell: gdstk.Cell, pins: dict, t) -> None:
    """Name nets of a finished cell. Only its own level may carry names, or the parts of a net would clash."""
    half = t.rules["wire1_width"] / 2
    for net, (x, y) in pins.items():
        layer, texttype = t.layers["wire1_label"]
        cell.add(gdstk.Label(net, (x, y), layer=layer, texttype=texttype))
        layer, datatype = t.layers["wire1_pin"]
        cell.add(gdstk.rectangle((x - half, y - half), (x + half, y + half), layer=layer, datatype=datatype))


def draw(name: str, top: list, bottom: list, t, supplies: tuple = ("vdd", "gnd"), ports: dict = None,
         span: tuple = None, through: tuple = ()) -> CellLayout:
    """`top` and `bottom` list the PFETs and NFETs from left to right. `ports` maps nets to a Port, or to None for a net
    that only gets a label. `span` is the left and right edge of the cell, for cells that abut; the first contact column
    is at 0. The wires of the nets in `through` run from edge to edge, to join those of the neighbours,
    also where no transistor of this cell is on them."""
    r, ports = t.rules, dict.fromkeys(through) | (ports or {})
    cell = gdstk.Cell(name)

    def box(layer, x0, y0, x1, y1):
        cell.add(gdstk.rectangle((snap(x0), snap(y0)), (snap(x1), snap(y1)), layer=t.layers[layer][0],
                                 datatype=t.layers[layer][1]))

    def square(layer, x, y, size):
        box(layer, x - size / 2, y - size / 2, x + size / 2, y + size / 2)

    pins = {}
    for device in [d for d in (*top, *bottom) if d]:
        if device.width < r["gate_min_width"] or (device.length or r["gate_length"]) < r["gate_length"]:
            raise ValueError(f"{name}: transistor {device.gate} is smaller than the process allows")

    # Horizontal distances
    size, local = r["contact_size"], r["local_width"]
    pitch = snap(local + r["local_space"])
    end = size / 2 + r["diffusion_contact_side"]  # diffusion beyond the middle of its last contact
    strap = size / 2 + r["local_contact_end"]  # local interconnect beyond the middle of a contact
    longest = 2 * (pitch - size / 2 - r["contact_gate_space"])
    if any((d.length or 0) > longest for d in (*top, *bottom) if d):
        raise ValueError(f"{name}: a gate longer than {longest:g} does not fit between its contacts")

    if not any((*top, *bottom)):
        raise ValueError(f"{name}: no transistors")
    rows = {side: _place(devices) for side, devices in (("top", top), ("bottom", bottom)) if any(devices)}
    last = max(contacts[-1][0] for contacts, _, _ in rows.values()) * pitch
    edge = snap(size / 2 + r["tap_contact_end"] + r["tap_edge"])  # needed beyond the outer contact columns
    x0, x1 = span or (-edge, last + edge)
    if x0 > -edge + 1e-9 or x1 < last + edge - 1e-9:
        raise ValueError(f"{name} needs {last + 2 * edge:g} from {-edge:g}, but its place is {x0:g} to {x1:g}")

    # Which nets meet in the channel, and in which column
    supply = {"top": supplies[0], "bottom": supplies[1]}
    meets = {side: {} for side in ("top", "bottom")}
    for side, (contacts, gates, _) in rows.items():
        for column, net in [*contacts, *((c, d.gate) for c, d in gates)]:
            if net in supplies:
                if net != supply[side] or (column, net) not in contacts:
                    raise ValueError(f"{name}: {net} is used in the {side} row other than as a source")
                continue
            meets[side][column] = net
    columns = {net: set() for net in through}  # they come first, so that cells side by side have them on the same tracks
    for side in meets.values():
        for column, net in side.items():
            columns.setdefault(net, set()).add(column)
    for net in ports:
        if net not in columns and net not in supplies:
            raise ValueError(f"{name}: port {net} is not connected to a transistor")

    # Horizontal wires: as wide as a via needs, so that a port can land anywhere
    wire = r["via1_size"] + 2 * r["wire1_via1"]
    reach = max(size / 2 + r["wire1_contact_end"], r["via1_size"] / 2 + r["wire1_via1_end"])
    spans, single = {}, set()
    for net, used in columns.items():
        if any(column + 1 in used for column in used) and pitch - r["local_via_size"] < r["local_via_space"] - 1e-9:
            raise ValueError(f"{name}: {net} needs vias in neighbouring columns, which is too close")
        x = [column * pitch for column in used] + ([ports[net].x] if ports.get(net) else [])
        low, high = (x0, x1) if net in through else (min(x) - reach, max(x) + reach)
        if net not in through and span and (low < x0 + r["wire1_space"] / 2 - 1e-9 or high > x1 - r["wire1_space"] / 2 + 1e-9):
            raise ValueError(f"{name}: the wire of {net} reaches into the next cell")
        missing = r["wire1_area"] / wire - (high - low)
        if missing > 0:
            low, high = low - missing / 2 - GRID, high + missing / 2 + GRID
        if len(used) == 1 and net not in ports and sum(net in side.values() for side in meets.values()) == 1:
            single.add(net)  # a node inside a stack of transistors needs no wire
        else:
            spans[net] = (low, high)
    below = {}
    for column, lower in meets["bottom"].items():
        upper = meets["top"].get(column)
        if upper and upper != lower and {upper, lower} <= spans.keys():
            below.setdefault(upper, set()).add(lower)
    tracks = _tracks(spans, below, r["wire1_space"])
    step = snap(max(wire + r["wire1_space"], strap + r["local_space"] + size / 2))

    # Vertical positions, from the rail at the bottom to the rail at the top
    tap = size / 2 + r["tap_contact"]
    away = max(tap + r["diffusion_space"], strap + r["local_space"] + r["local_contact_end"] - r["diffusion_contact_end"],
               tap + r["gate_tap_space"] + r["gate_overhang"])  # rail to diffusion
    pad = {"bottom": r["gate_contact_diffusion"] + size / 2,
           "top": max(r["gate_contact_diffusion"], r["implant_diffusion"] + r["gate_contact_p_implant"]) + size / 2}
    height = {side: max(d.width for d in devices if d) for side, devices in (("top", top), ("bottom", bottom))
              if side in rows}
    first = away + height["bottom"] + pad["bottom"] if "bottom" in rows else 0
    apart = max(size + 2 * r["gate_contact_end"] + r["gate_space"], size + 2 * r["gate_cut_contact"] + r["gate_cut_space"])
    final = first + max((len(tracks) - 1) * step, apart if len(rows) == 2 else 0)
    first, final = snap(first), snap(final)
    y_track = {net: snap(first + i * step) for i, track in enumerate(tracks) for net in track}
    rail = {"bottom": 0.0, "top": snap(final + pad["top"] + height["top"] + away) if "top" in rows else None}
    half = max(tap, strap, r["rail_width"] / 2)
    # Each edge leaves half the space that wires need; the well ends at the edge, to join the one of the next cell
    margin = max(half + r["wire1_space"] / 2, tap + r["well_diffusion"])
    low = -margin if "bottom" in rows else first - wire / 2 - r["wire1_space"] / 2
    high = rail["top"] + margin if "top" in rows else final + wire / 2 + r["wire1_space"] / 2

    for side, (contacts, gates, islands) in rows.items():
        sign = 1 if side == "bottom" else -1  # towards the channel
        inner = first - pad["bottom"] if side == "bottom" else final + pad["top"]  # diffusion edge at the channel
        here = rail[side]

        def rows_of_contacts(width):
            number = floor((width - 2 * r["diffusion_contact_end"] + r["contact_space"]) / (size + r["contact_space"]) + 1e-6)
            return [inner - sign * (r["diffusion_contact_end"] + size / 2 + i * (size + r["contact_space"]))
                    for i in range(number)]

        width_at = {}
        for a, b, width in islands:
            far = inner - sign * width
            box("diffusion", a * pitch - end, min(inner, far), b * pitch + end, max(inner, far))
            width_at.update(dict.fromkeys(range(a, b + 1), width))
        for column, net in contacts:
            x, ys = column * pitch, rows_of_contacts(width_at[column])
            for y in ys:
                square("contact", x, y, size)
            ends = [min(ys) - strap, max(ys) + strap]
            if net in supplies:
                ends.append(here)
            elif net not in single:
                ends.append(y_track[net] + sign * size / 2)
            box("local", x - local / 2, min(ends), x + local / 2, max(ends))
        for column, device in gates:
            x, length = column * pitch, device.length or r["gate_length"]
            y = first if side == "bottom" else final
            far = inner - sign * (device.width + r["gate_overhang"])
            box("gate", x - length / 2, min(far, y), x + length / 2, max(far, y))
            wide = max(length / 2, size / 2 + r["gate_contact_side"])
            box("gate", x - wide, y - size / 2 - r["gate_contact_end"], x + wide, y + size / 2 + r["gate_contact_end"])
            square("contact", x, y, size)
            ends = [y - strap, y + strap]
            if device.gate not in single:
                ends += [y_track[device.gate] - size / 2, y_track[device.gate] + size / 2]
            box("local", x - local / 2, min(ends), x + local / 2, max(ends))
        y = first if side == "bottom" else final
        cut = size / 2 + r["gate_cut_contact"]
        box("gate_cut", gates[0][0] * pitch - cut, y - cut, gates[-1][0] * pitch + cut, y + cut)

        # Rail with a tap under it, implants and well
        box("tap", x0 + r["tap_edge"], here - tap, x1 - r["tap_edge"], here + tap)
        for i in range(floor((last + 1e-6) / pitch) + 1):
            square("contact", i * pitch, here, size)
            if i % 2 == 0:
                square("local_via", i * pitch, here, r["local_via_size"])
        box("local", -strap, here - strap, last + strap, here + strap)
        box("wire1", x0, here - half, x1, here + half)
        pins[supply[side]] = (0, here)
        middle = here + sign * (tap + (away - tap) / 2)
        own, other = ("n_implant", "p_implant") if side == "bottom" else ("p_implant", "n_implant")
        beyond = low if side == "bottom" else high  # to the edge, to join the implant of the next cell
        box(other, x0, min(beyond, middle), x1, max(beyond, middle))
        channel = inner + sign * r["implant_diffusion"]
        box(own, x0, min(channel, middle), x1, max(channel, middle))
        if side == "top":
            box("n_well", x0, inner - r["well_diffusion"], x1, high)

    for net, (left, right) in spans.items():
        y = y_track[net]
        box("wire1", left, y - wire / 2, right, y + wire / 2)
        for column in sorted(columns[net]):
            square("local_via", column * pitch, y, r["local_via_size"])
        port = ports.get(net)
        if net in ports:
            pins[net] = (snap((left + right) / 2), y)
        if port:
            square("via1", port.x, y, r["via1_size"])
            side, tip = r["via1_size"] / 2 + r["wire2_via1"], r["via1_size"] / 2 + r["wire2_via1_end"]
            box("wire2", port.x - side, y - tip, port.x + side, y + tip)
            box("wire2", port.x - r["wire2_width"] / 2, low if port.down else y,
                port.x + r["wire2_width"] / 2, high if port.up else y)
    return CellLayout(cell, snap(low), snap(high), snap(x0), snap(x1), pins,
                      {supply[side]: rail[side] for side in rows})
