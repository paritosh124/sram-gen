import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .common import ToolError, load_gds_script, make_dir, require_file, run_magic, run_tool


@dataclass(frozen=True)
class LvsResult:
    match: bool
    log: Path


DIFFERENCE = re.compile(r"property errors|port errors|failed (to match|matching|pin matching)", re.I)
CAPACITOR = re.compile(r"^c\S*\s+(\S+)\s+(\S+)\s+([-+\d.e]+)", re.I | re.M)
RESISTOR = re.compile(r"^r\S*\s+\S+\s+\S+\s+[\d.]+", re.I | re.M)
RESISTOR_ENDS = re.compile(r"^r\S*\s+(\S+)\s+(\S+)\s+[\d.]+", re.I | re.M)
NOT_COMPARED = re.compile(r"^.*black ?box.*$", re.I | re.M)


def extract(gds: Path, top: str, tech, workdir: Path, capacitance: bool = False, resistance: bool = False) -> Path:
    """Netlist extracted from the layout; with `capacitance`, parasitic capacitors are included, and with `resistance`
    the resistors of all wires and vias. A supply pin is then one point of the layout: the place of its label.
    Magic does not find the ground terminals of the bitcells there and connects them to the pin itself."""
    workdir = make_dir(workdir)
    out = workdir / "layout.spice"
    out.unlink(missing_ok=True)
    # Flat, because extracting cell by cell gives negative capacitances to the substrate and does not finish within
    # 15 minutes on an array of 64 x 128.
    log = run_magic(f"""{load_gds_script(require_file(gds), top)}
flatten -dotoplabels flat_copy
load flat_copy
cellname delete {top}
cellname rename flat_copy {top}
select top cell
extract do unique
{'extract do resistance' if resistance else ''}
extract all
ext2spice lvs
ext2spice subcircuit top on
{'ext2spice cthresh 0' if capacitance else ''}
{'ext2spice extresist on' if resistance else ''}
ext2spice -o {{{out}}}""", tech, workdir)
    if capacitance:
        check_capacitors(require_file(out).read_text())
    if resistance and not RESISTOR.search(require_file(out).read_text()):
        raise ToolError("no wire resistance was extracted")
    ideal = set(re.findall(r"Missing terminal .* on net (\S+)", log)) - {"gnd"}
    if ideal:
        raise ToolError(f"devices without the resistance of their wire on {', '.join(sorted(ideal)[:5])}")
    return require_file(out)


def supply_nodes(netlist: Path, top: str, straps: dict, reach: float) -> tuple:
    """Where to feed and where to measure the supplies in a netlist with wire resistance.

    `straps` maps each supply to the x of its vertical straps. Returns two maps from supply to nodes: the highest wire
    node on every strap, at most `reach` from its middle, and the wire node beside every transistor terminal."""
    places = {}
    unit = None
    for line in require_file(netlist.parent / f"{top}.res.ext").read_text().splitlines():
        words = line.split()
        if words[:1] == ["scale"]:
            unit = float(words[3]) * 1e-8  # micrometres, as this version of Magic writes it
        elif words[:1] == ["rnode"]:
            places[words[1].strip('"').lower()] = float(words[4]) * unit, float(words[5]) * unit
    wires, feet = {net: set() for net in straps}, {net: set() for net in straps}
    for a, b in RESISTOR_ENDS.findall(netlist.read_text()):
        for node, other in ((a, b), (b, a)):
            net, _, point = node.lower().partition(".")
            if net in straps and point.startswith("n"):
                wires[net].add(node)
                if other.lower().startswith(f"{net}.t"):
                    feet[net].add(node)
    fed = {}
    for net, middles in straps.items():
        known = [(*places[node.lower()], node) for node in wires[net] if node.lower() in places]
        fed[net] = []
        for middle in middles:
            on_strap = [(y, node) for x, y, node in known if abs(x - middle) <= reach]
            if not on_strap:
                raise ToolError(f"{netlist}: no node on the strap of {net} at {middle:g}")
            fed[net].append(max(on_strap)[1])
    return fed, {net: sorted(nodes) for net, nodes in feet.items()}


def subcircuit_ports(netlist, top: str) -> list:
    text = netlist.read_text().replace("\n+", " ")
    for line in text.splitlines():
        words = line.split()
        if len(words) > 2 and words[0].lower() == ".subckt" and words[1] == top:
            return [w.lower() for w in words[2:]]
    raise ToolError(f"{netlist}: no subcircuit {top}")


def check_capacitors(netlist: str) -> None:
    """Raise if there are none, or if the total between any two nets is negative, which no layout can have."""
    total = Counter()
    for a, b, value in CAPACITOR.findall(netlist):
        total[frozenset((a, b))] += float(value)
    if not total:
        raise ToolError("no parasitic capacitors were extracted")
    negative = [" to ".join(sorted(nets)) for nets, value in total.items() if value < 0]
    if negative:
        raise ToolError(f"negative capacitance between {', '.join(sorted(negative)[:5])}")


def is_match(report: str, device_prefix: str) -> bool:
    """True only for a clean final result without port or property errors.

    A cell whose two versions differ is dissolved into its parent and compared there, so such a cell passes only if
    the whole still matches.

    Netgen names a wrong device size below the top cell only after its final result, which still says "match".
    It does not look inside a "black box". That is right for the PDK's device models and wrong for anything else.
    """
    final = report.rsplit("Final result:", 1)[1].strip().splitlines()
    compared = all(device_prefix in line for line in NOT_COMPARED.findall(report))
    return final[:1] == ["Circuits match uniquely."] and compared and not DIFFERENCE.search(report)


def run_lvs(gds: Path, top: str, netlist: Path, tech, workdir: Path) -> LvsResult:
    workdir = make_dir(workdir)
    # Netgen splits its arguments on spaces, so it gets plain names relative to workdir. Copy the schematic
    # first: it may have the name the extractor writes to.
    (workdir / "schematic.spice").write_bytes(require_file(netlist).read_bytes())
    layout = extract(gds, top, tech, workdir)
    log = workdir / "lvs.txt"
    log.unlink(missing_ok=True)
    run_tool(["netgen", "-batch", "lvs", f"{layout.name} {top}", f"schematic.spice {top}",
              str(tech.pdk_path(tech.netgen_setup)), log.name], workdir)
    text = require_file(log).read_text()
    if "Final result:" not in text:
        raise ToolError(f"netgen gave no result:\n{text[-2000:]}")
    return LvsResult(is_match(text, tech.device_prefix), log)
