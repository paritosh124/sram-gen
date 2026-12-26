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


def load_bitcell(path: Path) -> Bitcell:
    path = Path(path).resolve()
    data = yaml.safe_load(path.read_text())
    root = path.parent.parent / data.pop("root")
    for key in ("gds", "spice", "lvs_spice"):
        data[key] = root / data[key]
    data["edge_cells"] = {k: root / v for k, v in data["edge_cells"].items()}
    return Bitcell(**data)
