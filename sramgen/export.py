"""The layout and netlist of a macro as a chip gets them: corner at the origin, an outline, bus names such as a[3] for a_3, and
cells whose names no other macro has."""
import re
from dataclasses import dataclass

import gdstk

from .cell import snap


@dataclass(frozen=True)
class Exported:
    name: str
    size: tuple
    pins: dict  # port -> boxes on the fourth metal
    wires: list  # boxes of all other shapes there
    rows: int
    words: int  # bits of a word


def bus_name(port: str) -> str:
    head, _, bit = port.rpartition("_")
    return f"{head}[{bit}]" if head and bit.isdigit() else port


def own_name(t, cell: str, macro: str) -> str:
    """The name of a cell in the files of `macro`. A chip merges files by the names of their cells, so only those of the
    foundry, which are the same everywhere, keep theirs."""
    return cell if cell == macro or cell.startswith(t.foundry_prefix) else f"{macro}_{cell}"


def export_layout(t, gds, made, out_gds) -> Exported:
    """Write a moved copy of the layout `gds` of the macro `made`. The circuits are the same."""
    library = gdstk.read_gds(gds)
    top = next(cell for cell in library.cells if cell.name == made.name)
    x0, y0, x1, y1 = made.boundary
    size = snap(x1 - x0), snap(y1 - y0)
    if top.paths:
        raise ValueError(f"{made.name} has paths, which would stay behind")
    for polygon in top.polygons:
        polygon.translate(-x0, -y0)
    for item in (*top.references, *top.labels):
        item.origin = snap(item.origin[0] - x0), snap(item.origin[1] - y0)
    for label in top.labels:
        label.text = bus_name(label.text)
    outline = t.layers["outline"]
    top.add(gdstk.rectangle((0, 0), size, layer=outline[0], datatype=outline[1]))
    for cell in library.cells:
        cell.name = own_name(t, cell.name, made.name)
    library.write_gds(out_gds)

    columns = {snap(x - x0): bus_name(net) for net, x in made.pins.items()}
    columns |= {snap(x - x0): net for net, xs in made.supplies.items() for x in xs}
    pins, wires = {name: [] for name in columns.values()}, []
    for polygon in top.polygons:
        layer, box = (polygon.layer, polygon.datatype), tuple(snap(v) for corner in polygon.bounding_box() for v in corner)
        if layer == tuple(t.layers["wire4_pin"]):
            pins[columns[snap((box[0] + box[2]) / 2)]].append(box)
        elif layer == tuple(t.layers["wire4"]):
            wires.append(box)
    empty = [name for name, boxes in pins.items() if not boxes]
    if empty:
        raise ValueError(f"no shape for the pins {', '.join(empty)}")
    count = lambda bus: sum(name.startswith(f"{bus}[") for name in pins)
    return Exported(made.name, size, pins, wires, 2 ** (count("a") - 2), count("din"))


def export_netlist(t, spice, name: str, out_spice) -> None:
    """The schematic, whose top circuit gets bus names for its ports."""
    text = re.sub(r"\n\+ *", " ", spice.read_text())  # each device on one line
    head, found, tail = text.rpartition(f".subckt {name} ")
    if not found:
        raise ValueError(f"{spice}: no circuit {name}")
    header, _, body = tail.partition("\n")
    renamed = {port: bus_name(port) for port in header.split()}
    lines = [" ".join(renamed.get(word, word) for word in line.split(" ")) for line in body.splitlines()]
    text = "\n".join([f"{head}{found}{' '.join(renamed.values())}", *lines, ""])
    circuits = {cell: own_name(t, cell, name) for cell in re.findall(r"^\.subckt (\S+)", text, re.M | re.I)}

    def rename(line: str) -> str:
        """A net can have the name of a circuit, so only the word in the place of the circuit counts."""
        words = line.split(" ")
        at = 1 if line.lower().startswith((".subckt ", ".ends ")) else max((i for i, word in enumerate(words) if word and "=" not in word), default=0)
        if at and line[0] in ".xX":
            words[at] = circuits.get(words[at], words[at])
        return " ".join(words)

    out_spice.write_text("\n".join(map(rename, text.split("\n"))))
