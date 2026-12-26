import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

import gdstk

from .common import ToolError, load_gds_script, make_dir, require_file, run_magic, run_tool

POINT = re.compile(r"(-?[\d.]+),(-?[\d.]+)")


@dataclass(frozen=True)
class Violation:
    rule: str
    bbox: tuple  # x0, y0, x1, y1 in micrometres, in the coordinates of `cell`
    cell: str


@dataclass(frozen=True)
class DrcReport:
    violations: list


def run_magic_drc(gds: Path, top: str, tech, workdir: Path) -> DrcReport:
    workdir = make_dir(workdir)
    gds = require_file(gds)
    report = workdir / "drc.txt"
    report.unlink(missing_ok=True)
    run_magic(f"""{load_gds_script(gds, top)}
drc style {tech.drc_style}
drc euclidean on
drc check
drc catchup
set scale [cif scale out]
set fp [open {{{report}}} w]
puts $fp "scale $scale"
foreach {{rule boxes}} [drc listall why] {{
  foreach box $boxes {{ puts $fp "$rule\\t$box" }}
}}
puts $fp end
close $fp""", tech, workdir)
    lines = require_file(report).read_text().splitlines()
    if lines[-1] != "end":
        raise ToolError(f"{report}: incomplete report")
    scale = float(lines[0].split()[1])
    violations = []
    for line in lines[1:-1]:
        rule, box = line.split("\t")
        violations.append(Violation(rule, tuple(float(v) * scale for v in box.split()), top))
    return DrcReport(violations)


def run_drc(gds: Path, top: str, tech, workdir: Path, deck: Path = None) -> DrcReport:
    """A KLayout rule deck, by default the one in the PDK."""
    workdir = make_dir(workdir)
    gds = require_file(gds)
    if top not in {cell.name for cell in gdstk.read_gds(gds).cells}:
        raise ToolError(f"{gds}: no cell {top}")
    report = workdir / "drc.xml"
    report.unlink(missing_ok=True)
    options = {"input": gds, "top_cell": top, "report": report}
    options.update({key: str(value).lower() for key, value in tech.klayout_options.items()})
    args = ["klayout", "-b", "-r", str(require_file(deck or tech.pdk_path(tech.klayout_deck)))]
    for key, value in options.items():
        args += ["-rd", f"{key}={value}"]
    try:
        run_tool(args, workdir)
    except ToolError as exc:
        # KLayout sometimes crashes while it shuts down its threads. A crash is no result, so start over, once.
        if "Crash log written" not in str(exc):
            raise
        report.unlink(missing_ok=True)
        run_tool(args, workdir)
    try:
        root = ElementTree.parse(require_file(report)).getroot()
    except ElementTree.ParseError as exc:
        raise ToolError(f"{report}: {exc}") from exc
    violations = []
    for item in root.iter("item"):
        points = [(float(x), float(y)) for v in item.iter("value") for x, y in POINT.findall(v.text or "")]
        xs, ys = zip(*points) if points else ((0.0,), (0.0,))
        violations.append(Violation(item.findtext("category").strip("'"), (min(xs), min(ys), max(xs), max(ys)),
                                    item.findtext("cell")))
    return DrcReport(violations)
