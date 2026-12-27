"""The abstract of a macro for place and route: size, pins, antenna areas, and what the router has to stay out of."""
from collections import defaultdict

DIRECTIONS = {"dout": "OUTPUT", "vdd": "INOUT", "gnd": "INOUT"}  # everything else is an input
SLIT = 0.1
KEEP_OUT = ("The n-well ring of this macro ends at its outline, which this file cannot tell a tool. Keep all other cells 6 um",
            "away. Then their n-wells and deep n-wells are far enough from those of the macro.")
USES = {"clk": "CLOCK", "vdd": "POWER", "gnd": "GROUND"}


def pin_areas(netlist: str, pins: list) -> tuple:
    """Gate area and diffusion area in square micrometres on each of `pins`, from an extracted netlist."""
    gates, diffusion = defaultdict(float), defaultdict(float)
    wanted = {pin.lower(): pin for pin in pins}
    for line in netlist.replace("\n+", " ").splitlines():
        words = line.split()
        if words and words[0][0] in "xX" and len(words) > 6:
            size = {key.lower(): float(value) for key, _, value in (word.partition("=") for word in words[6:]) if value}
            drain, gate, source = (wanted.get(word.lower()) for word in words[1:4])
            if gate:
                gates[gate] += size["w"] * size["l"]
            for pin, area in ((drain, "ad"), (source, "as")):
                if pin:
                    diffusion[pin] += size[area]
    return dict(gates), dict(diffusion)


def free_boxes(size: tuple, holes: list) -> list:
    """Boxes that cover (0, 0, *size) apart from the boxes in `holes`."""
    width, height = size
    cuts = sorted({0, height, *(min(max(y, 0), height) for hole in holes for y in (hole[1], hole[3]))})
    out, last = [], {}  # last: (x0, x1) -> its box in the strip just below
    for low, high in zip(cuts, cuts[1:]):
        x, spans = 0, []
        for a, b in sorted((h[0], h[2]) for h in holes if h[1] < high and h[3] > low):
            if a > x:
                spans.append((x, a))
            x = max(x, b)
        if x < width:
            spans.append((x, width))
        current = {}
        for span in spans:
            box = last.get(span)
            if box is None:
                box = [span[0], low, span[1], high]
                out.append(box)
            box[3] = high
            current[span] = box
        last = current
    return [tuple(box) for box in out]


def touching(wires: list, boxes: list) -> list:
    """Those of `wires` that are connected to `boxes`, also through each other."""
    found, rest = [], list(wires)
    ends = list(boxes)
    while ends:
        a, b, c, d = ends.pop()
        new = [w for w in rest if w[0] <= c and a <= w[2] and w[1] <= d and b <= w[3]]
        rest = [w for w in rest if w not in new]
        found += new
        ends += new
    return found


def write_lef(t, macro, netlist: str, path) -> None:
    """`macro` is an Exported layout and `netlist` what was extracted from it."""
    gates, diffusion = pin_areas(netlist, list(macro.pins))
    number = lambda v: f"{v:.3f}".rstrip("0").rstrip(".")
    rect = lambda box: f"RECT {' '.join(number(v) for v in box)} ;"
    top = t.lef_layers["wire4"]
    lines = [f"# {line}" for line in KEEP_OUT] + ["VERSION 5.7 ;", 'BUSBITCHARS "[]" ;', 'DIVIDERCHAR "/" ;', f"MACRO {macro.name}", "  CLASS BLOCK ;",
             f"  FOREIGN {macro.name} 0 0 ;", "  ORIGIN 0 0 ;", f"  SIZE {number(macro.size[0])} BY {number(macro.size[1])} ;",
             "  SYMMETRY X Y ;"]
    for pin, boxes in macro.pins.items():
        bus = pin.partition("[")[0]
        lines += [f"  PIN {pin}", f"    DIRECTION {DIRECTIONS.get(bus, 'INPUT')} ;", f"    USE {USES.get(bus, 'SIGNAL')} ;"]
        if bus not in ("vdd", "gnd"):
            area, key = (diffusion, "ANTENNADIFFAREA") if bus == "dout" else (gates, "ANTENNAGATEAREA")
            if not area.get(pin):
                raise ValueError(f"no transistor on the pin {pin}")
            lines.append(f"    {key} {area[pin]:.4f} ;")
            # The side walls of the wires on the pin count for the antenna rule with those outside
            around = sum(2 * (x1 - x0 + y1 - y0) for x0, y0, x1, y1 in touching(macro.wires, boxes))
            lines.append(f"    ANTENNAPARTIALMETALSIDEAREA {around * t.rules['wire4_thickness']:.4f} LAYER {top} ;")
        lines += ["    PORT", f"      LAYER {top} ;", *(f"        {rect(box)}" for box in boxes), "    END", f"  END {pin}"]
    # Around each pin the router gets the space it needs beside a wide obstruction. A wire of another net that comes closer
    # is an obstruction of its own, with its true width: a router asks for more space beside a wide one. So a slit parts it
    # from the obstruction beyond, too narrow for anything to be routed there.
    space, holes, others = t.rules["wire4_wide_space"], [], []
    for pin in (box for boxes in macro.pins.values() for box in boxes):
        a, b, c, d = (round(v + (-space, -space, space, space)[i], 3) for i, v in enumerate(pin))
        holes.append((a, b, c, d))
        for x0, y0, x1, y1 in macro.wires:
            if x0 < c and a < x1 and y0 < d and b < y1 and not (x0 <= pin[2] and pin[0] <= x1 and y0 <= pin[3] and pin[1] <= y1):
                holes.append((round(min(a, x0 - SLIT), 3), b, round(max(c, x1 + SLIT), 3), d))
                others.append((x0, max(y0, b, 0), x1, min(y1, d, macro.size[1])))
    lines.append("  OBS")
    for name, layer in t.lef_layers.items():
        lines.append(f"    LAYER {layer} ;")
        lines += [f"      {rect(box)}" for box in (free_boxes(macro.size, holes) + sorted({*others}) if layer == top else free_boxes(macro.size, []))]
    lines += ["  END", f"END {macro.name}", "END LIBRARY", ""]
    path.write_text("\n".join(lines))
