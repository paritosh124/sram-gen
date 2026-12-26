# sram-gen

SRAM macro generator for open PDKs, first target sky130. Work in progress: today it builds and checks a bitcell array. There is no periphery yet, and nothing here has been verified on silicon.

## Run it

The tools run in one pinned container (about 12 GB unpacked), with nothing else to install:

```sh
docker run --rm -v "$PWD:/work" -w /work --user root -e PDK=sky130A "$(cat env/image.txt)" --skip bash -lc '
  python3 tools/fetch.py
  python3 -m sramgen --tech tech/sky130.yaml --bitcell tech/sky130_bitcell.yaml --rows 4 --cols 4 --out build'
```

`build/` then holds the layout (`array_4x4.gds`), its picture (`.png`), the schematic (`.spice`) and the DRC, LVS and simulation files. The command exits with 0 only if every check passed: no DRC violation beyond the known ones inside unmodified foundry cells (listed in `tech/sky130_bitcell.yaml`), an LVS match, and the right data read back at the nominal corner. The other corners are covered by the tests. `--no-sim` leaves out the simulation, for arrays too large for it.

Without a local container, open a run on the Actions tab and download its `array` artifact.

Run the tests in the same container with `pytest`.

## Layout of the code

| Path | Contents |
|---|---|
| `tech/` | Everything specific to the process and the bitcell |
| `sramgen/` | The generator, with no process or port names in it |
| `sramgen/verify/` | DRC (KLayout, Magic), LVS (Magic, Netgen) and simulation (ngspice) runners |
| `tools/fetch.py` | Fetches the foundry cells and the ChipFoundry precheck rules at pinned commits and checks their hashes |

The foundry cells are not part of this repository. They come from the SkyWater `sky130_fd_bd_sram` library under the Apache License 2.0, and so do the copies of them inside a built layout. The precheck rules come from `chipfoundry/cf-precheck` under the GNU GPLv3.

- [Design](docs/superpowers/specs/2026-12-26-sram-generator-design.md)
- [Plan](docs/superpowers/plans/2026-12-26-sram-gen-m0-m1.md)
