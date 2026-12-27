# sram-gen

SRAM macro generator for open PDKs, first target sky130. Work in progress: it builds and checks a bitcell array, and every circuit around it: precharge, column mux, sense amplifier, data latch, write driver, wordline driver, decoders, control, replica column and flip-flops. They are placed and wired into one complete memory with a power grid. At its full size, 256 words of 32 bits (64 rows × 128 columns), it passes DRC, LVS, antenna and supply checks. Extracted without wire resistance, it writes and reads correctly at 50 MHz at five corner points; the slowest clock to output is 6.5 ns (ss, −40 °C, 1.62 V). Simulation with wire resistance is too slow at that size, so it covers 16 rows × 128 columns and 64 rows × 8 columns instead. The LEF, Verilog and Liberty files that a chip needs are in `macros/sram_256x32/`. At the hottest, highest-voltage corner point (sf, 100 °C, 1.98 V), simulation predicts that about 97% of 256 × 32 memories have no cell that fails in a read; everywhere else it is at least 99%. Nothing here has been verified on silicon.

## Run it

The tools run in one pinned container (about 12 GB unpacked), with nothing else to install:

```sh
docker run --rm -v "$PWD:/work" -w /work --user root -e PDK=sky130A "$(cat env/image.txt)" --skip bash -lc '
  python3 tools/fetch.py
  python3 -m sramgen --tech tech/sky130.yaml --bitcell tech/sky130_bitcell.yaml --rows 4 --cols 4 --out build'
```

`build/` then holds the layout (`array_4x4.gds`), its picture (`.png`), the schematic (`.spice`) and the DRC, LVS and simulation files. The command exits with 0 only if every check passed: no DRC violation beyond the known ones inside unmodified foundry cells (listed in `tech/sky130_bitcell.yaml`), an LVS match, and the right data read back at the nominal corner. The other corners are covered by the tests. `--no-sim` leaves out the simulation, for arrays too large for it.

Without a local container, open a run on the Actions tab and download its artifacts: `array`, and `circuits-and-layouts` for the circuits around it.

## Use the memory in a chip

`macros/sram_256x32/` holds the LEF, the Verilog model and a Liberty file for each of five corner points. The GDS and the SPICE netlist contain cells of the foundry and are not in this repository. This writes all of them, in the container and after `tools/fetch.py`:

```sh
python3 -m sramgen.deliver --tech tech/sky130.yaml --bitcell tech/sky130_bitcell.yaml --flop tech/sky130_flop.yaml --measured macros/sram_256x32/measured --out build
```

A test places the memory in a small chip with OpenROAD and routes it. The result, with the real layouts merged, passes both KLayout rule decks, Magic's antenna check and LVS. For another size, `python3 -m sramgen.characterize --help` measures one corner point. At full size that takes hours for each.

## Look at the results

`python3 -m sramgen.view --help` writes every circuit. The `circuits-and-layouts` artifact holds its output.

| To see | Open | With |
|---|---|---|
| A layout | `layout/*.png` | Any picture viewer |
| A layout, with layers and zoom | `layout/*.gds`, then File > Load Layer Properties > `layers.lyp` | KLayout |
| The complete memory | `layout/memory.gds` or `.png` | KLayout, any picture viewer |
| The netlist of a circuit | `circuit/*.spice` | A text editor |
| The schematics of the 256 × 32 memory, from its blocks down to the transistors | `sram_256x32.sch` in the `schematics` artifact | xschem |
| The same schematics as pictures | `pictures/*.svg` in the `schematics` artifact | A web browser |
| Waveforms of the array | `waves.png` in the `array` artifact | Any picture viewer |
| Waveforms, with zoom | `sim/waves.raw` in the `array` artifact, then `plot v(bl_0) v(br_0)` | ngspice |

Start xschem in the folder of the sheets, because it looks there for their symbols: `xschem sram_256x32.sch`. Select a box and press `e` to see what is inside, and Ctrl+e to return. The sheets are drawn from the SPICE netlist of the memory by `python3 -m sramgen.schematic --help`. They need no PDK. A test lets xschem write a netlist from them and compares it with the original in Netgen, for the whole memory and for every circuit alone. A sheet draws parallel copies as one: `x0_[0..127]` stands for 128 cells.

Run the tests in the same container with `pytest`.

## Rules for using the memory

The Liberty files state the limits for timing tools. These are the main ones for 256 × 32:

| Corner point | Clock to output (0.03 pF) | Clock high, at least | Clock low, at least | Period, at least |
|---|---|---|---|---|
| tt, 27 °C, 1.8 V | 3.89 ns | 4.45 ns | 3.18 ns | 7.7 ns |
| ss, −40 °C, 1.62 V | 7.28 ns | 8.32 ns | 5.95 ns | 14.3 ns |
| fs, 100 °C, 1.62 V | 5.09 ns | 5.99 ns | 4.28 ns | 10.3 ns |
| ff, −40 °C, 1.98 V | 2.52 ns | 2.82 ns | 2.02 ns | 4.9 ns |
| sf, 100 °C, 1.98 V | 3.88 ns | 4.33 ns | 3.10 ns | 7.5 ns |

They come from simulation of the extracted memory without wire resistance. What the wires cost is estimated from smaller memories simulated with and without it, and a margin is added. Nothing was measured on silicon.

- **Clock:** 50 MHz with equal phases, 10 ns each, has room at every corner point. A phase that is too short can lose stored data.
- **Inputs:** the times before and after the clock edge depend on how fast the edges are. At ss they are up to 1.24 ns before it and 0.87 ns after it, for edges of 0.75 ns.
- **After power-up:** write once before the first read.
- **Neighbours:** keep all other cells 6 µm from its boundary, as in the test. Its n-well reaches the boundary, and the LEF can say so only in a comment. The rules ask for 1.27 µm to any n-well, 4.1 µm to n-well on another net and 5.5 µm to another deep n-well.
- **Antennas:** let the router repair antennas with diodes. Magic counts the wires on both sides of a jumper as one.
- **Power:** the energy of a write in the Liberty files belongs to a clock period of 20 ns. At 40 ns it is about 5% higher (16 × 32, tt).
- **Supplies:** connect every `vdd` and `gnd` strap on the top metal to the power grid of the chip. With all of them connected, the supply dips by at most 1.9% in the wires of the memory. With only one of each, it was 20% at 128 columns.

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
