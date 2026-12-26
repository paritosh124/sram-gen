import re
from pathlib import Path

from .common import ToolError, make_dir, run_tool

# ngspice carries on after these, but the result is not for the circuit that was asked for
FATAL = re.compile(r"^.*(?:non-existent node|timestep too small|aborted).*$", re.M | re.I)
MEASURE = re.compile(r"^(\w+)\s*=\s*([-+0-9.eE]+)", re.M)


def run_sim(deck: str, workdir: Path) -> dict:
    """Run a deck in batch mode and return its .meas results by name."""
    workdir = make_dir(workdir)
    (workdir / ".spiceinit").write_text("set ngbehavior=hsa\nset ng_nomodcheck\n")
    (workdir / "deck.spice").write_text(deck)
    names = [n.lower() for n in re.findall(r"^\.meas\s+\w+\s+(\w+)", deck, re.M | re.I)]
    if not names:
        raise ToolError("deck has no .meas statement")
    out = run_tool(["ngspice", "-b", "deck.spice"], workdir)
    problem = FATAL.search(out)
    if problem:
        raise ToolError(f"ngspice: {problem.group(0).strip()}")
    found = {name: float(value) for name, value in MEASURE.findall(out) if name in names}
    missing = [n for n in names if n not in found]
    if missing:
        raise ToolError(f"no result for {missing}:\n{out[-2000:]}")
    return found
