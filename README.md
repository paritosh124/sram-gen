# sram-gen

SRAM macro generator for open PDKs, first target sky130. Work in progress: it builds and checks a bitcell array, and every circuit around it: precharge, column mux, sense amplifier, data latch, write driver, wordline driver, decoders, control, replica column and flip-flops. They are placed and wired into one small, complete memory with a power grid. It has been checked with up to 64 rows, and simulated as a whole with 8 columns. Timing, abstract and Verilog models for use in a chip do not exist yet. At the hottest, highest-voltage corner point (sf, 100 °C, 1.98 V), simulation predicts that about 97% of 256 × 32 memories have no cell that fails in a read; everywhere else it is at least 99%. Nothing here has been verified on silicon.

## Run it

The tools run in one pinned container (about 12 GB unpacked), with nothing else to install:

```sh
docker run --rm -v "$PWD:/work" -w /work --user root -e PDK=sky130A "$(cat env/image.txt)" --skip bash -lc '
  python3 tools/fetch.py
  python3 -m sramgen --tech tech/sky130.yaml --bitcell tech/sky130_bitcell.yaml --rows 4 --cols 4 --out build'
```

`build/` then holds the layout (`array_4x4.gds`), its picture (`.png`), the schematic (`.spice`) and the DRC, LVS and simulation files. The command exits with 0 only if every check passed: no DRC violation beyond the known ones inside unmodified foundry cells (listed in `tech/sky130_bitcell.yaml`), an LVS match, and the right data read back at the nominal corner. The other corners are covered by the tests. `--no-sim` leaves out the simulation, for arrays too large for it.

Without a local container, open a run on the Actions tab and download its artifacts: `array`, and `circuits-and-layouts` for the circuits around it.

## Look at the results

`python3 -m sramgen.view --help` writes every circuit. The `circuits-and-layouts` artifact holds its output.

| To see | Open | With |
|---|---|---|
| A layout | `layout/*.png` | Any picture viewer |
| A layout, with layers and zoom | `layout/*.gds`, then File > Load Layer Properties > `layers.lyp` | KLayout |
| The complete memory | `layout/memory.gds` or `.png` | KLayout, any picture viewer |
| The blocks of the memory and how they are wired | `circuit/memory.png` | Any picture viewer |
| The schematic of a circuit | `circuit/*.png`, or the netlist `circuit/*.spice` | Any picture viewer, a text editor |
| Waveforms of the array | `waves.png` in the `array` artifact | Any picture viewer |
| Waveforms, with zoom | `sim/waves.raw` in the `array` artifact, then `plot v(bl_0) v(br_0)` | ngspice |

ngspice simulates netlists and plots waveforms. It does not draw schematics.

Run the tests in the same container with `pytest`.

## Rules for using the memory

These come from simulation of extracted netlists without wire resistance, so the final limits will be tighter.

- **Clock:** high for at least 8 ns and low for at least 5 ns. At the slowest corner point (ss, −40 °C, 1.62 V) reads fail below 7 ns high, and below 4 ns low accesses break down and stored data can be lost. It has been simulated as a whole only at 50 MHz with equal phases.
- **Inputs:** stable from 1 ns before the rising clock edge until 0.5 ns after it.
- **After power-up:** write once before the first read.
- **Neighbours:** keep other deep n-wells, such as a second memory, at least 5.5 µm from its boundary.
- **Supplies:** connect every `vdd` and `gnd` strap on the top metal to the power grid of the chip.

## Layout of the code

| Path | Contents |
|---|---|
| `tech/` | Everything specific to the process and the bitcell |
| `sramgen/` | The generator, with no process or port names in it |
| `sramgen/verify/` | DRC (KLayout, Magic), LVS (Magic, Netgen) and simulation (ngspice) runners |
| `tools/fetch.py` | Fetches the foundry cells and the ChipFoundry precheck rules at pinned commits and checks their hashes |

The foundry cells are not part of this repository. They come from the SkyWater `sky130_fd_bd_sram` library under the Apache License 2.0, and so do the copies of them inside a built layout. The precheck rules come from `chipfoundry/cf-precheck` under the GNU GPLv3.

- [Design](docs/superpowers/specs/2026-12-26-sram-generator-design.md)
- Plans: [array](docs/superpowers/plans/2026-12-26-sram-gen-m0-m1.md), [circuits around it](docs/superpowers/plans/2026-12-26-sram-gen-m2.md), [complete small memory](docs/superpowers/plans/2026-12-26-sram-gen-m3.md)
