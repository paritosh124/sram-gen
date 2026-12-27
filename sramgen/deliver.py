"""Write the files a chip needs from this memory: python -m sramgen.deliver --help"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

from .bitcell import load_bitcell
from .circuits.macro import macro_circuit
from .export import export_layout, export_netlist
from .flop import load_flop
from .lef import write_lef
from .liberty import corner_name, with_wires, write_liberty
from .macro import build_macro
from .replica import REPLICA_CELLS
from .tech import load_tech
from .verify import ToolError
from .verify.lvs import extract
from .verilog import write_verilog


def deliver(t, b, flop, rows: int, cols: int, measured, out: Path) -> list:
    """GDS, SPICE, LEF and Verilog, and a Liberty file for every corner point in the folder `measured`, if there is one.
    Returns the names of the files."""
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        return _deliver(t, b, flop, rows, cols, measured, out, Path(work).resolve())


def _deliver(t, b, flop, rows: int, cols: int, measured, out: Path, work: Path) -> list:
    made = build_macro(b, t, flop, rows, cols, REPLICA_CELLS, work, work / "macro.gds")
    macro_circuit(b, t, flop, rows, cols, REPLICA_CELLS, work).write_spice(work / "macro.spice")
    file = lambda end: out / f"{made.name}{end}"
    macro = export_layout(t, work / "macro.gds", made, file(".gds"))
    export_netlist(t, work / "macro.spice", made.name, file(".spice"))
    write_lef(t, macro, extract(file(".gds"), made.name, t, work / "pins").read_text(), file(".lef"))
    write_verilog(macro, file(".v"))
    names = [file(end).name for end in (".gds", ".spice", ".lef", ".v")]
    if measured:
        wires = json.loads((measured / "wires.json").read_text())
        for path in sorted(measured.glob("*C_*.json")):
            m = json.loads(path.read_text())
            point = m["corner"], m["temp"], m["vdd"]
            if m["macro"] != made.name or path.stem != corner_name(*point):
                raise ValueError(f"{path} is about {m['macro']} at {corner_name(*point)}")
            names.append(f"{made.name}_{corner_name(*point)}.lib")
            write_liberty(macro, with_wires(m, wires, corner_name(*point)), *point, out / names[-1])
    return names


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sramgen.deliver", description=__doc__.split(":")[0])
    for name in ("tech", "bitcell", "flop"):
        parser.add_argument(f"--{name}", type=Path, required=True, help=f"{name} data (YAML)")
    parser.add_argument("--rows", type=int, default=64)
    parser.add_argument("--cols", type=int, default=128)
    parser.add_argument("--measured", type=Path, help="folder with the results of sramgen.characterize for this size")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        names = deliver(load_tech(args.tech), load_bitcell(args.bitcell), load_flop(args.flop), args.rows, args.cols, args.measured, args.out)
    except (ToolError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {', '.join(names)} to {args.out}. This command checks nothing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
