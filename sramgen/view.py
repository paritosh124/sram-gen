"""Write every circuit of the memory with a picture of its layout and its schematic: python -m sramgen.view --help"""
import argparse
import shutil
import sys
from pathlib import Path

from .array import bitline_positions, wordline_positions
from .assemble import assemble
from .bitcell import load_bitcell
from .circuits.column import column_circuit
from .circuits.core import core_circuit
from .circuits.logic import write_logic
from .circuits.macro import macro_circuit
from .circuits.replica import replica_circuit
from .circuits.row import row_circuit
from .column import build_columns
from .flop import build_flops, flop_circuit, load_flop
from .logic import build_logic, column_decoder, control, decoder
from .macro import build_macro
from .render import render
from .replica import REPLICA_CELLS, build_replica
from .row import build_rows
from .schematic import CELLS, block_sheet, cell_sheet, memory_sheet
from .tech import load_tech
from .verify import ToolError


def write_all(t, b, flop, out: Path, rows: int, cols: int, memory_rows: int) -> list:
    """Returns the names of the layouts."""
    layouts, circuits = out / "layout", out / "circuit"
    for folder in (layouts, circuits):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(t.pdk_path(t.klayout_layers), layouts / "layers.lyp")
    bitlines, pitch = bitline_positions(b, 4)
    build_columns(t, bitlines, pitch, 1, layouts / "columns.gds")
    column_circuit(t, 1, circuits).write_spice(circuits / "columns.spice")
    build_rows(t, wordline_positions(b, 4), layouts / "rows.gds")
    row_circuit(t, 4, circuits).write_spice(circuits / "rows.spice")
    build_flops(flop, t, 3, pitch, layouts / "flops.gds")
    flop_circuit(flop, t, 3).write_spice(circuits / "flops.spice")
    blocks = [decoder("row_low", ["a0", "a1", "a2"], "low", "wl_en"), decoder("row_high", ["a0", "a1", "a2"], "high"),
              column_decoder(["a0", "a1"]), control(t.sizes["logic_delay"][2])]
    for block in blocks:
        build_logic(block, t, layouts / f"{block.name}.gds")
        write_logic(block, t, circuits / f"{block.name}.spice")
    parts = out / "parts"
    parts.mkdir(exist_ok=True)
    assemble(b, t, rows, cols, parts, layouts / "core.gds")
    core_circuit(b, t, rows, cols, parts).write_spice(circuits / "core.spice")
    build_replica(b, t, rows, REPLICA_CELLS, parts, layouts / "replica.gds")
    replica_circuit(b, t, rows, REPLICA_CELLS, parts).write_spice(circuits / "replica.spice")
    build_macro(b, t, flop, memory_rows, cols, REPLICA_CELLS, parts, layouts / "memory.gds")
    memory = macro_circuit(b, t, flop, memory_rows, cols, REPLICA_CELLS, parts)
    memory.write_spice(circuits / "memory.spice")
    memory_sheet(memory, core_circuit(b, t, memory_rows, cols, parts)).save(circuits / "memory.png")
    shutil.rmtree(parts)

    names = ["columns", "rows", "flops", *(block.name for block in blocks), "core", "replica", "memory"]
    for name in names:
        render(layouts / f"{name}.gds", layouts / f"{name}.png", t, out / "render")
    shutil.rmtree(out / "render")
    for name in CELLS:
        cell_sheet(circuits / f"{name}.spice", name).save(circuits / f"{name}.png")
    for block in blocks:
        block_sheet(block).save(circuits / f"{block.name}.png")
    return names


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="sramgen.view", description=__doc__.split(":")[0])
    for name in ("tech", "bitcell", "flop"):
        parser.add_argument(f"--{name}", type=Path, required=True, help=f"{name} data (YAML)")
    parser.add_argument("--rows", type=int, default=8)
    parser.add_argument("--cols", type=int, default=8)
    parser.add_argument("--memory-rows", type=int, default=16, help="rows of the complete memory")
    parser.add_argument("--out", type=Path, default=Path("build"))
    args = parser.parse_args(argv)
    try:
        names = write_all(load_tech(args.tech), load_bitcell(args.bitcell), load_flop(args.flop), args.out, args.rows, args.cols, args.memory_rows)
    except (ToolError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {', '.join(names)} to {args.out}/layout and {args.out}/circuit. This command checks nothing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
