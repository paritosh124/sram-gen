# Design: generic SRAM generator, first target sky130

Date: 2026-12-26. Status: approved.

## Intent

Build an SRAM macro entirely from code with open-source tools, written so the same code can be reused for other sizes and, where a bitcell exists, other processes. Layout coordinates must not be fixed to one design or one process.

## Goals

- A synchronous single-port 1 KB macro (256 words × 32 bits, 1.8 V) on sky130.
- Deliverables: GDS, LEF, Liberty timing, Verilog model, SPICE netlist, verification reports.
- Word count, width and column mux are parameters.
- No layer name, design rule or dimension written into generator code. They come from the technology file and bitcell adapter.
- One command rebuilds and re-verifies everything.

## Non-goals

- Designing a new bitcell.
- Byte write mask, ECC, redundancy, built-in self-test, a second usable port, power-down modes.
- Beating OpenRAM or foundry macros on area or speed.

## What would count as failure

- Coordinates tuned by hand until DRC passes.
- A number reported without saying which netlist, corner and analysis produced it.
- Calling it production ready. The finish line here is a tapeout candidate; production needs measured silicon and yield data.

## Constraints

- Open tools only: Python, gdsfactory, ngspice, Magic, Netgen, KLayout, a Verilog simulator.
- Tools run on GitHub Actions runners with pinned tool and PDK versions; nothing needs installing on a developer machine.
- The foundry bitcell library `sky130_fd_bd_sram` uses special design rules, so open DRC decks can report errors inside the array.
- The bitcell is the foundry dual-port cell `openram_dp_cell`, pitch 3.12 × 1.975 µm. The macro uses port 0; port 1's wordline is held low. (Changed on 2026-12-26 from the single-port cell: the single-port cell alone reports 27 violations in the open KLayout deck and no reference array exists for comparison, while the dual-port cell and the PDK's 1 KB macro report none. Cost: a larger array.)

## Approaches considered

| Approach | Trade-off |
|---|---|
| Use OpenRAM | Fastest, but little of the design is ours |
| **Own periphery generator with foundry bitcell (chosen)** | Reusable and understood; much more work; the bitcell stays process-specific |
| Own generator and own bitcell | Most portable; far larger, and cell stability must be proven by us |

## Architecture

### Organization

With a 4:1 column mux the array is 64 rows × 128 columns, about 399 × 126 µm. Ports: `clk`, `csb`, `web`, `addr[7:0]`, `din[31:0]`, `dout[31:0]`.

### Code layers

| Layer | Contents | Changes per process |
|---|---|---|
| Technology file | Layers, design rules, device and model names, corners, supply | Yes |
| Bitcell adapter | Cell and edge-cell GDS and SPICE, pitch, pin positions, mirroring rules, allowed DRC waivers | Yes |
| Device generator | Transistors with width, length and fingers, contacts, taps, built from the rules | No |
| Leaf cells | Gates, wordline driver, precharge, column mux, sense amplifier, write driver, flip-flop wrapper | No |
| Assembly and routing | Array tiling, pitch matching, track-based routing, power grid | No |
| Verification and export | DRC, LVS, extraction, simulation, Liberty, LEF | Tool settings only |

Wordline drivers must fit the row pitch. Column circuits must fit four cell widths.

### Read and write

- Row decoder with predecoding.
- Bitline precharge, then column mux into a latch-type sense amplifier.
- Sense timing from a replica bitline, so it tracks process and temperature.
- Control logic generates precharge, wordline, write and sense enables from `clk`.

Interface timing: address, data and controls are sampled on the rising edge of `clk`. Read data is valid before the next rising edge and holds during writes. `csb` and `web` are active low.

Liberty files come from our own ngspice characterization scripts.

### Netlist independence

The schematic netlist is generated from the circuit description, not from the drawn shapes or the routing code. LVS then compares two separately produced things.

### Power

The grid is a generator output with stated strap width and spacing. Extraction includes wire resistance on supplies and bitlines, so voltage drop is simulated rather than only hand-calculated.

## Verification gates

1. DRC: zero violations in the PDK's KLayout deck (`sky130A_mr.drc`), with no waivers. Magic's deck reports 404 violations on the foundry cell alone, so it gates periphery cells only.
2. LVS: unique match.
3. Simulation on the extracted netlist, trimmed to the critical paths for speed: tt, ss, ff, sf, fs; −40, 27, 100 °C; 1.62, 1.8, 1.98 V.
4. Function: a March C− test on the Verilog model, and read and write patterns on a small extracted macro.
5. Monte Carlo: bitcell read and write margin, sense amplifier offset against available bitline swing.
6. Target: 50 MHz at the slow corner. This is a proposal, not a measured capability.

Limit: ordinary Monte Carlo cannot prove the failure rate needed for 8,192 cells. The design relies on the foundry cell for that.

## Portability proof

The GF180 documentation I searched offers finished SRAM macros and no separate bitcell library. So the second-process test is limited to device generator and leaf cells building DRC and LVS clean on GF180 with no code changes. A full GF180 macro needs a bitcell first.

## Milestones

| Step | Done when |
|---|---|
| M0 environment | A sample cell passes DRC, LVS and simulation from one command |
| M1 bitcell adapter | 2 × 2 array passes DRC, LVS and read/write simulation |
| M2 leaf cells | Each passes DRC, LVS and its own testbench |
| M3 small macro | 16 words × 8 bits works end to end after extraction |
| M4 full macro | 256 × 32 passes all gates and exports all deliverables |
| M5 portability | GF180 leaf cells build and pass |

M3 comes before scaling so that integration problems show up early.

## Left to the builder

Transistor sizing, exact bitcell variant, routing algorithm details, repository layout.

## Sources

- <https://foss-eda-tools.googlesource.com/skywater-pdk/libs/sky130_fd_bd_sram/>
- <https://openlane-docs.readthedocs.io/en/latest/tutorials/openram.html>
- <https://gf180mcu-pdk.readthedocs.io/en/latest/IPs/SRAM/sram.html>
