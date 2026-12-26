from dataclasses import dataclass
from pathlib import Path

from .common import ToolError, load_gds_script, require_file, run_magic, run_tool


@dataclass(frozen=True)
class LvsResult:
    match: bool
    log: Path


def extract(gds: Path, top: str, tech, workdir: Path, capacitance: bool = False) -> Path:
    """Netlist extracted from the layout; with `capacitance`, parasitic capacitors are included."""
    out = workdir / "layout.spice"
    out.unlink(missing_ok=True)
    run_magic(f"""{load_gds_script(require_file(gds), top)}
extract all
ext2spice lvs
ext2spice subcircuit top on
{'ext2spice cthresh 0' if capacitance else ''}
ext2spice -o {{{out}}}""", tech, workdir)
    return require_file(out)


def run_lvs(gds: Path, top: str, netlist: Path, tech, workdir: Path) -> LvsResult:
    workdir = Path(workdir).resolve()
    netlist = require_file(netlist)
    layout = extract(gds, top, tech, workdir)
    log = workdir / "lvs.txt"
    log.unlink(missing_ok=True)
    # Netgen splits its arguments on spaces, so pass plain names relative to workdir
    (workdir / "schematic.spice").write_bytes(netlist.read_bytes())
    run_tool(["netgen", "-batch", "lvs", f"{layout.name} {top}", f"schematic.spice {top}",
              str(tech.pdk_path(tech.netgen_setup)), log.name], workdir)
    text = require_file(log).read_text()
    if "Final result:" not in text:
        raise ToolError(f"netgen gave no result:\n{text[-2000:]}")
    final = text.split("Final result:")[-1]
    bad = ("Property errors were found", "failed pin matching")
    match = "Circuits match uniquely" in final and not any(b in text for b in bad)
    return LvsResult(match, log)
