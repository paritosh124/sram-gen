import re
from pathlib import Path

import numpy as np

from .common import ToolError, make_dir, run_tool

# ngspice carries on after these, but the result is not for the circuit that was asked for
FATAL = re.compile(r"^.*(?:non-existent node|timestep too small|aborted).*$", re.M | re.I)
MEASURE = re.compile(r"^(\w+)\s*=\s*([-+0-9.eE]+)", re.M)


def _run(deck: str, workdir: Path, limit: int = 900, threads: int = 1) -> str:
    (workdir / ".spiceinit").write_text(f"set ngbehavior=hsa\nset ng_nomodcheck\nset num_threads={threads}\n")
    (workdir / "deck.spice").write_text(deck)
    out = run_tool(["ngspice", "-b", "deck.spice"], workdir, timeout=limit)
    problem = FATAL.search(out)
    if problem:
        raise ToolError(f"ngspice: {problem.group(0).strip()}")
    return out


def run_sim(deck: str, workdir: Path, waves: list = (), limit: int = 900, threads: int = 1) -> dict:
    """Run a deck in batch mode and return its .meas results by name.

    The vectors in `waves` are kept in waves.raw, which ngspice can plot, and in waves.txt. `limit` is in seconds.
    """
    workdir = make_dir(workdir)
    if waves:
        keep = f"write waves.raw {' '.join(waves)}\nset wr_singlescale\nwrdata waves.txt {' '.join(waves)}"
        deck = re.sub(r"^\.end\s*$", lambda _: f".control\nrun\n{keep}\nquit 0\n.endc\n.end\n", deck, flags=re.M)
    names = [n.lower() for n in re.findall(r"^\.meas\s+\w+\s+(\w+)", deck, re.M | re.I)]
    if not names:
        raise ToolError("deck has no .meas statement")
    out = _run(deck, workdir, limit, threads)
    found = {name: float(value) for name, value in MEASURE.findall(out) if name in names}
    missing = [n for n in names if n not in found]
    if missing:
        raise ToolError(f"no result for {missing}:\n{out[-2000:]}")
    return found


def run_control(circuit: str, commands: list, files: dict, workdir: Path) -> dict:
    """Run a circuit with ngspice commands. `files` maps each file they write with wrdata to the scale value it has to
    reach. Returns the table in each file, its first column being the scale."""
    workdir = make_dir(workdir)
    for name in files:
        (workdir / name).unlink(missing_ok=True)
    out = _run("\n".join([circuit, ".control", "set wr_singlescale", *commands, "quit 0", ".endc", ".end", ""]), workdir)
    tables = {}
    for name, end in files.items():
        if not (workdir / name).is_file():
            raise ToolError(f"ngspice wrote no {name}:\n{out[-2000:]}")
        tables[name] = np.loadtxt(workdir / name, ndmin=2)
        if not tables[name][-1, 0] >= end * (1 - 1e-6):
            raise ToolError(f"{name} stops at {tables[name][-1, 0]:g} instead of {end:g}")
    return tables
