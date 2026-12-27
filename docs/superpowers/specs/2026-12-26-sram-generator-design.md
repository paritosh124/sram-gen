# Design: generic SRAM generator, first target sky130

Date: 2026-12-26. Status: approved; bitcell changed and gates tightened after an independent review the same day.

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

- Open tools only: Python, gdstk, ngspice, Magic, Netgen, KLayout, a Verilog simulator.
- Tools run on GitHub Actions runners with pinned tool and PDK versions; nothing needs installing on a developer machine.
- The bitcell is the foundry single-port cell `sram_sp_cell_opt1` with its `opt1a` version in alternate rows, 1.2 × 1.58 µm, surrounded by the foundry's own row ends, column ends, corners and strap cells. All are used unmodified.
- The core cells break ordinary logic rules on purpose. Alone, the bitcell reports violations in the open decks because its shapes are cut at the cell edge. Only a complete array can be judged.
- Assumed shuttle: ChipFoundry; the owner has not booked one. Its precheck (`cf-precheck`, pinned in `tools/fetch.py`) decides what is accepted, and it refuses any layout containing the OpenRAM cells, including the dual-port cell.

### Why the bitcell changed twice

The design first named the single-port cell, then moved to the dual-port cell `openram_dp_cell` because the single-port cell alone failed the open deck. That reason was wrong: the failures were edge effects. The dual-port cell is refused by the shuttle precheck by name and is 3.2 times larger. The macro `sram22_256x32m4w8`, built on single-port cells, is nearly clean in both decks (0 and 1 violations).

## Approaches considered

| Approach | Trade-off |
|---|---|
| Use OpenRAM | Fastest, but little of the design is ours |
| Use an SRAM22 macro as is | Same size and mux as ours, reported working in silicon at 1.8 V and 25 MHz; nothing would be designed here, and it uses some core cells of its own that need waivers |
| **Own periphery generator with foundry bitcell (chosen)** | Reusable and understood; much more work; the bitcell stays process-specific |
| Own generator and own bitcell | Most portable; far larger, and cell stability must be proven by us |

## Architecture

### Organization

With a 4:1 column mux the array is 64 rows × 128 columns, about 321 × 105 µm with its edge cells.

The array is a grid described in the bitcell adapter: a repeated unit of two columns and two rows, strap columns between bit columns, and edge cells on all four sides. A substrate strap and a well strap alternate, so every well strip and substrate strip is tapped in every row. The taps lead to supply wires of their own, `vpb` and `vnb`, which the array brings out as pins. The macro's power grid joins them to `vdd` and `gnd`. SRAM22 straps every fourth column instead and is denser, but it needs tap rows made of cells that are not in the foundry library. The strap columns cost about half the array width; that is the price of using foundry cells only.

One known compromise: the library has no substrate strap for the lower row of each pair, so both rows use `wlstrap_p`. The versions differ in layer 33/43 only, which adds 15 nm to the poly mask along one wordline edge. In every lower row the strap has that correction on the other edge than the bitcells beside it. This is a risk for how the poly prints, so SkyWater has to be asked before tapeout.

Ports: `clk`, `csb`, `web`, `a[7:0]`, `din[31:0]`, `dout[31:0]`.

### Code layers

| Layer | Contents | Changes per process |
|---|---|---|
| Technology file | Layers and design rules (from M2 on), device and model names, corners, supply | Yes |
| Bitcell adapter | Cell and edge-cell GDS and SPICE, sizes, port roles, the array grid with cell orientations | Yes |
| Device generator | Transistors with width, length and fingers, contacts, taps, built from the rules | No |
| Leaf cells | Gates, wordline driver, precharge, column mux, sense amplifier, write driver, flip-flop wrapper | No |
| Assembly and routing | Array tiling, pitch matching, track-based routing, power grid | No |
| Verification and export | DRC, LVS, extraction, simulation, Liberty, LEF | Tool settings only |

Wordline drivers must fit the row pitch. Column circuits must fit the width of four bit columns with their straps, 10 µm. The column mux uses transmission gates, because it carries both full-swing writes and reads near the supply.

### Read and write

- Row decoder with predecoding.
- Bitline precharge, then column mux into a latch-type sense amplifier.
- Sense timing from a replica bitline, so it tracks process and temperature.
- Control logic generates precharge, wordline, write and sense enables from `clk`.

Interface timing: address, data and controls are sampled on the rising edge of `clk`. Read data is valid before the next rising edge and holds during writes. `csb` and `web` are active low.

An access lasts while `clk` is high, so both clock phases have a minimum. High: the read must finish, which at ss, −40 °C, 1.62 V takes between 6 and 7 ns (control, decoders, replica and columns extracted, without wire resistance). Low: the wordline has to close and the bitlines have to be precharged again. That takes between 3 and 4 ns at the same point; a shorter phase opens the next wordline on bitlines that were not precharged. The Liberty files state the limits at each corner point; at this one they are 8.32 ns high and 5.95 ns low for 256 × 32. The clock may reach the flip-flops up to 0.1 ns later than the control block.

The sense amplifier alone does not keep its data: its output falls back when the clock goes low. A latch behind it, open while the sense enable is high, keeps the data until the next read.

The replica column holds ordinary bitcells, because the shuttle precheck refuses the foundry's replica cell by name. Every write stores 0 in them. Before the first write since power-up they hold random data and the sense timing is undefined, so a read is allowed only after a write.

Liberty files come from our own ngspice characterization scripts, `sramgen/characterize.py`.

- **Delay, transition, power:** measured on the extracted memory at full size, without wire resistance, for three clock transitions and three loads.
- **Wire resistance:** its cost at full size is taken as that at 64 × 8 plus that at 16 × 128, minus that at 16 × 8, which both contain. Corner points without a run at 16 × 128 (fs, sf) get the largest relative cost of the others. The runs with resistance at 16 × 128 take five hours each. They were not repeated after a correction of up to 0.05 ns to how a delay is read, so 0.055 ns was added to their delays instead. Delays then get 3% more.
- **Clock phases:** the full memory is simulated with a high phase of 1.05 and a low phase of 0.75 times its longest delay. The files state those plus wire resistance plus 10%.
- **Setup and hold:** measured on one flip-flop with its wires. Measured one at a time, as foundry libraries do, both limits together leave an input valid for only 0.10 to 0.16 ns, and the memory then stored wrong data. So the stated setup is longer than the shortest one by 0.1 ns and half the transition of the input. Hold is measured with an input that arrives exactly at that setup time, and it is the longest over all arriving transitions. It then gets a margin of 0.03 ns plus 0.15 times the transition.
- **Check:** `tests/test_limits.py` simulates the full memory at the measured limits, each bit with its own times, with fast, slow and mixed edges at all five corner points.

### Netlist independence

The schematic netlist is generated from the circuit description, not from the drawn shapes or the routing code. LVS then compares two separately produced things.

Three things are shared, so LVS cannot find a mistake in them. Transistor sizes come from the technology file for both. The gates of decoders and control are one list for both; their function is tested against truth tables. And the extractor takes the substrate for a wire, so it does not notice an open ground wire; a separate check follows the supplies through metal alone.

### Power

The grid is a generator output with stated strap width and spacing. Straps on met4 bring the supplies to the macro edge for the chip grid. The extracted netlist of the whole memory can include the resistance of every wire, so the drop at the periphery is simulated. The bitcells are an exception: Magic connects their ground terminals to the pin itself. By hand, a ground wire of the array has about 0.74 Ω/µm. Fed from both ends of 64 rows, that is 20 Ω in the middle, or about 1 mV for the current of one cell. Straps are 1.18 µm wide above the array, enough for a via4 of the chip's grid, and every one of them is a pin. No diffusion is more than 15 µm from a tap of its own well.

The supply may dip by at most 5% in the wires of the macro. The test measures it at the wire beside the drain or source of every transistor outside the bitcells, with every strap fed by the chip. It does not limit the drop in the contacts and the diffusion of a transistor, which is simulated and reaches about 8% at ff. The dip of the chip's own grid comes on top.

| Rows × columns | Corner point | Dip | Clock to output |
|---|---|---|---|
| 16 × 8 | ff, −40 °C, 1.98 V | 1.8% | 1.98 ns |
| 64 × 8 | ff, −40 °C, 1.98 V | 1.9% | 2.10 ns |
| 16 × 32 | ff, −40 °C, 1.98 V | 1.8% | 2.06 ns |
| 16 × 128 | ff, −40 °C, 1.98 V | 1.9% | at most 2.38 ns |
| 16 × 128 | tt, 27 °C, 1.8 V | 1.2% | at most 3.62 ns |
| 16 × 128 | ss, −40 °C, 1.62 V | 0.7% | at most 6.73 ns |

The dip does not grow with the width, because every 5 µm of width brings another strap. With one strap per supply fed instead of all, it was 20% at 128 columns (tt). The full size, 64 × 128, does not finish with wire resistance within the 6 hours of a GitHub job. The runs at 16 × 128 take 5 hours each, so no job of the regular suite has them: run them by hand after a change to the grid or the column circuits.

In the foundry's column ends, the dummy gates of a whole row form one line of poly that is tied to ground only at its two ends. At 128 columns its middle was seen to rise to 0.92 V (ff). This does no harm: source and drain of each dummy transistor are the same bitline, so it cannot conduct to anything else, and the simulation includes its load. Real wordlines are strapped in metal, with at most 1.3 kΩ from the driver to a gate.

Every foundry core cell lies in deep n-well, and the array ends exactly at its edge. SkyWater requires n-well to reach at least 0.4 µm beyond deep n-well (nwell.5) and deep n-well to extend 1.03 µm under the n-well around an opening (nwell.6). The macro therefore puts one deep n-well under the array and the circuits beside it, closed by an n-well ring at least 1.43 µm wide on `vpb`. Without the ring, `vnb` touches the chip substrate. N-well on another net must also stay 4.5 µm away from the deep n-well (nwell.7), so the circuits beside the array have to lie inside the same ring. Neither KLayout deck checks nwell.5 and nwell.7; Magic's full DRC does.

## Verification gates

1. DRC: zero violations in the PDK's KLayout deck. In the shuttle's current deck, zero apart from the exceptions listed in the bitcell adapter. There is one: `MR_mcon.CON.10`, because in the foundry's own core cells local interconnect ends 10 to 15 nm short of the contact edge. SRAM22 widened it in its own copies; we keep the foundry geometry, so the shuttle operator has to agree to this exception. It is accepted only inside those foundry cells, so a generated contact with the same error still fails. The same shortfall exists at the contacts below (licon), where neither deck reports it; the operator should be told of both. Both are prechecks with part of the rules, not foundry signoff.
2. Magic DRC on the whole macro: errors are allowed only inside the core marker (`areaid.ce`) of unmodified foundry cells. Generated shapes never carry that marker.
3. LVS: unique match of the flattened layout, with no property or port difference. Substrate connections are part of the comparison. N-well taps are not proven by it, because the extractor joins all n-wells through the deep n-well; Magic's latch-up rules check them at macro level. A second check follows metal and vias only: every tap must reach a named supply, and each supply must be one piece of metal.
4. Simulation on the extracted netlist, trimmed to the critical paths for speed: tt, ss, ff, sf, fs; −40, 27, 100 °C; 1.62, 1.8, 1.98 V. It covers read, write over the opposite value, and unselected columns in a written row (half-select).
5. Function: a March C− test on the Verilog model, and read and write patterns on a small extracted macro.
6. Margins, by Monte Carlo with mismatch. For each, the mean minus 4.7 standard deviations must stay above zero, at each of the three worst corner points of a sweep without mismatch. 4.7 corresponds to 99% yield over 8,192 cells if the distribution is Gaussian, which is an assumption. A run whose spread is zero is an error, because it means the mismatch models were not active.
   - Read stability: static noise margin with both bitlines held at the supply. This also covers unselected columns in a written row. Accepted exception (2026-12-26): at sf, 100 °C, 1.98 V the foundry cell reaches 4.64 standard deviations, which means about 97% instead of 99% of memories without a failing cell. All 44 other points meet 99%. At 85 °C and 1.98 V it would be 98.9%. The real yield should be better, because the test holds the bitlines at the supply, while in a read they fall.
   - Write margin: the highest bitline voltage that still writes, minus the lowest one that the write driver reaches through the mux.
   - Read current of the weakest cell, minus the leakage of the 63 other cells holding the opposite value, against what the sense timing needs.
   - Sense amplifier offset against the bitline difference at the moment the sense enable fires.
7. Liberty and LEF: setup, hold, clock to output, power and pin capacitance at each corner; blockages, pins and antenna data. Both are read back by OpenROAD without errors.
8. The shuttle's own precheck passes on the macro placed in its user project.
9. Target: 50 MHz at the slow corner. This is a proposal, not a measured capability.

Final signoff and any waiver for the core cells come from SkyWater through the shuttle. Passing the gates above does not replace that.

Limit: ordinary Monte Carlo cannot prove the failure rate needed for 8,192 cells. Gate 6 extrapolates from the spread instead, and the design relies on the foundry cell beyond that.

## Portability proof

GF180 has no separate bitcell library, only bitcell layouts inside its released macros. So the second-process test is limited to device generator and leaf cells building DRC and LVS clean on GF180 with no code changes. A full GF180 macro needs a bitcell first.

## Milestones

| Step | Done when |
|---|---|
| M0 environment | A sample cell passes DRC, LVS and simulation from one command |
| M1 bitcell adapter | Arrays with all edges pass DRC in both decks, LVS and read/write simulation |
| M2 leaf cells | Each passes DRC, LVS and its own testbench, in this order: bitcell margins; column path (precharge, mux, sense amplifier, write driver); wordline driver at the 1.58 µm row pitch; decoder, flip-flops and control |
| M3 small macro | 64 rows × 8 columns works end to end after extraction, so bitlines have their full length. New in it: wiring of decoders, control and flip-flops to the core, replica column, data latch, deep n-well ring, power grid, wire resistance |
| M4 full macro | 256 × 32 passes all gates and exports all deliverables. Done: DRC, LVS, antenna, supplies, simulation of the extracted netlist at five corner points, Liberty, LEF and Verilog. Open: the shuttle's precheck in its user project |
| M5 portability | GF180 leaf cells build and pass |

M3 comes before scaling so that integration problems show up early.

## Left to the builder

Transistor sizing, routing algorithm details, repository layout.

## Sources

- <https://foss-eda-tools.googlesource.com/skywater-pdk/libs/sky130_fd_bd_sram/>
- <https://openlane-docs.readthedocs.io/en/latest/tutorials/openram.html>
- <https://gf180mcu-pdk.readthedocs.io/en/latest/IPs/SRAM/sram.html>
- <https://github.com/chipfoundry/cf-precheck>
- <https://github.com/ucb-substrate/sram22_sky130_macros>
