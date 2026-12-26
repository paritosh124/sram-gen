"""Build an array and check it: python -m sramgen --help"""
import argparse
import shutil
import sys
from pathlib import Path

from .array import build_array
from .bitcell import load_bitcell
from .characterize_array import march
from .circuits.array import array_circuit
from .render import plot_waves, render
from .tech import load_tech
from .verify import ToolError, run_drc, run_lvs


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sramgen", description="Build a bitcell array and run DRC, LVS and simulation.")
    parser.add_argument("--tech", type=Path, required=True, help="process data (YAML)")
    parser.add_argument("--bitcell", type=Path, required=True, help="bitcell data (YAML)")
    parser.add_argument("--rows", type=int, default=2)
    parser.add_argument("--cols", type=int, default=2)
    parser.add_argument("--no-sim", action="store_true", help="skip the simulation, for arrays too large for it")
    parser.add_argument("--out", type=Path, default=Path("build"), help="folder for the results")
    args = parser.parse_args(argv)
    try:
        return build(load_tech(args.tech), load_bitcell(args.bitcell), args.rows, args.cols, args.out, not args.no_sim)
    except (ToolError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def build(t, b, rows: int, cols: int, out: Path, simulate: bool) -> int:
    """Write the array and its reports to `out`. Returns 0 if every check passed, else 1."""
    circuit = array_circuit(b, rows, cols)
    out.mkdir(parents=True, exist_ok=True)
    gds, spice = out / f"{circuit.name}.gds", out / f"{circuit.name}.spice"
    layout = build_array(b, rows, cols, gds)
    circuit.write_spice(spice)
    render(gds, out / f"{circuit.name}.png", t, out / "render")
    shutil.copyfile(t.pdk_path(t.klayout_layers), out / "layers.lyp")
    print(f"wrote {gds}, {spice}, layers.lyp and a picture", flush=True)

    violations = []
    for name, deck in (("PDK", None), ("shuttle", t.shuttle_deck)):
        found = run_drc(gds, layout.name, t, out / f"drc_{name.lower()}", deck).violations
        known = [v for v in found if deck and b.allows(v)]
        print(f"DRC, {name} deck: {len(found) - len(known)} violations, {len(known)} known exceptions in foundry cells", flush=True)
        violations += [v for v in found if v not in known]
    lvs = run_lvs(gds, layout.name, spice, t, out / "lvs")
    print(f"LVS: {'match' if lvs.match else 'NO MATCH'} ({lvs.log})", flush=True)
    if not simulate:
        print("simulation: skipped")
        return int(bool(violations) or not lvs.match)
    bits = [[(row + col) % 2 for col in range(cols)] for row in range(rows)]
    steps = march(b, t, gds, layout.name, bits, out / "sim", *t.nominal)
    plot_waves(out / "sim/waves.txt", rows, cols, out / "waves.png")
    for what, expected, read, weakest in steps:
        print(f"simulation, extracted netlist, {t.nominal}: {what}: {'ok' if read == expected else 'FAILED'}, "
              f"weakest bitline difference {1000 * weakest:.0f} mV")
    return int(bool(violations) or not lvs.match or any(read != expected for _, expected, read, _ in steps))


if __name__ == "__main__":
    sys.exit(main())
