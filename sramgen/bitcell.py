"""Describe a foundry bitcell from data."""
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Bitcell:
    name: str
    ports: list
    pitch_x: float
    pitch_y: float
    gds: Path
    spice: Path
    lvs_spice: Path
    mirror_x: bool
    mirror_y: bool
    edge_cells: dict
    strap_every: int
    sim_aliases: dict  # model name in the vendor netlist -> name the simulator accepts

    def sim_netlist(self, workdir: Path) -> Path:
        text = self.spice.read_text()
        for old, new in self.sim_aliases.items():
            text = text.replace(old, new)
        out = Path(workdir).resolve() / self.spice.name
        out.write_text(text)
        return out


def load_bitcell(path: Path) -> Bitcell:
    path = Path(path).resolve()
    data = yaml.safe_load(path.read_text())
    root = path.parent.parent / data.pop("root")
    for key in ("gds", "spice", "lvs_spice"):
        data[key] = root / data[key]
    data["edge_cells"] = {k: root / v for k, v in data["edge_cells"].items()}
    return Bitcell(**data)
