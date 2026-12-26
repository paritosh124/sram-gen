import re
from dataclasses import dataclass
from pathlib import Path

from .common import ToolError, load_gds_script, make_dir, require_file, run_magic, run_tool


@dataclass(frozen=True)
class LvsResult:
    match: bool
    log: Path


DIFFERENCE = re.compile(r"property errors|port errors|failed (to match|matching|pin matching)", re.I)
NOT_COMPARED = re.compile(r"^.*black ?box.*$", re.I | re.M)


def extract(gds: Path, top: str, tech, workdir: Path, capacitance: bool = False) -> Path:
    """Netlist extracted from the layout; with `capacitance`, parasitic capacitors are included."""
    workdir = make_dir(workdir)
    out = workdir / "layout.spice"
    out.unlink(missing_ok=True)
    # "unique" gives unconnected nets with equal labels different names, so an open net cannot hide.
    run_magic(f"""{load_gds_script(require_file(gds), top)}
extract do unique notopports
extract all
ext2spice lvs
ext2spice subcircuit top on
{'ext2spice cthresh 0' if capacitance else ''}
ext2spice -o {{{out}}}""", tech, workdir)
    if capacitance and not re.search(r"^c", require_file(out).read_text(), re.M | re.I):
        raise ToolError(f"{out}: no parasitic capacitors were extracted")
    return require_file(out)


def is_match(report: str, device_prefix: str) -> bool:
    """True only for a clean final result and no difference reported for any cell on the way.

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
