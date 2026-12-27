"""Measure the pins of a memory at one corner point and write them as JSON: python -m sramgen.characterize --help"""
import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .bitcell import load_bitcell
from .characterize_ports import LOADS_PF, SLEWS, measure_access, measure_constraints, wire_delays
from .flop import build_flops, load_flop
from .macro import build_macro
from .replica import REPLICA_CELLS
from .tech import load_tech
from .verify import ToolError
from .verify.lvs import extract, subcircuit_ports


def measure(t, b, flop, rows: int, cols: int, point: tuple, workdir: Path) -> dict:
    """Two simulations at once: the memory for hours at full size, the flip-flop for minutes."""
    made = build_macro(b, t, flop, rows, cols, REPLICA_CELLS, workdir, workdir / "macro.gds")
    row = build_flops(flop, t, 1, flop.width + flop.tap_width, workdir / "flop.gds")
    with ThreadPoolExecutor(2) as pool:
        access = pool.submit(measure_access, t, workdir / "macro.gds", made, workdir / "access", *point)
        limits = pool.submit(measure_constraints, t, workdir / "flop.gds", row.name, workdir / "flop", *point)
        return {"slews": SLEWS, "loads": LOADS_PF, **access.result(), **limits.result()}


def input_wires(t, b, flop, rows: int, cols: int, workdir: Path) -> dict:
    """The longest delay in ns of the wires inside the memory, from the clock pin and from any other input."""
    made = build_macro(b, t, flop, rows, cols, REPLICA_CELLS, workdir, workdir / "macro.gds")
    netlist = extract(workdir / "macro.gds", made.name, t, workdir / "wires", capacitance=True, resistance=True)
    inputs = [port for port in subcircuit_ports(netlist, made.name) if port not in ("vdd", "gnd") and not port.startswith("dout_")]
    delays = wire_delays(netlist.read_text(), inputs)
    return {"clock": delays.pop("clk"), "input": max(delays.values())}


def rounded(value):
    """Six digits are enough, and keep the file short."""
    if isinstance(value, dict):
        return {key: rounded(v) for key, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    if isinstance(value, str):
        return value
    return float(f"{value:.6g}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sramgen.characterize", description=__doc__.split(":")[0])
    for name in ("tech", "bitcell", "flop"):
        parser.add_argument(f"--{name}", type=Path, required=True, help=f"{name} data (YAML)")
    parser.add_argument("--rows", type=int, default=64)
    parser.add_argument("--cols", type=int, default=128)
    parser.add_argument("--corner", help="process corner; without one, only the wires of the inputs are measured")
    parser.add_argument("--temp", type=float)
    parser.add_argument("--vdd", type=float)
    parser.add_argument("--out", type=Path, required=True, help="the JSON file; work files go beside it")
    args = parser.parse_args(argv)
    if args.corner and (args.temp is None or args.vdd is None):
        parser.error("--corner needs --temp and --vdd")
    work = args.out.parent / f"{args.out.stem}_work"
    work.mkdir(parents=True, exist_ok=True)
    try:
        parts = load_tech(args.tech), load_bitcell(args.bitcell), load_flop(args.flop), args.rows, args.cols
        point = args.corner, args.temp, args.vdd
        found = {"macro": f"sram_{4 * args.rows}x{args.cols // 4}", "corner": args.corner, "temp": args.temp, "vdd": args.vdd,
                 **measure(*parts, point, work)} if args.corner else input_wires(*parts, work)
    except (ToolError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    args.out.write_text(json.dumps(rounded(found), indent=1) + "\n")
    print(args.out.read_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
