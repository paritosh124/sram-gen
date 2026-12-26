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
    model_aliases: dict  # model name in the vendor netlists -> name the tools accept

    def sim_netlist(self, workdir: Path) -> Path:
        return self._aliased(self.spice, workdir)

    def lvs_netlist(self, workdir: Path) -> Path:
        return self._aliased(self.lvs_spice, workdir)

    def _aliased(self, source: Path, workdir: Path) -> Path:
        text = source.read_text()
        for old, new in self.model_aliases.items():
            text = text.replace(old, new)
        out = Path(workdir).resolve() / source.name
        out.write_text(text)
        return out


def load_bitcell(path: Path) -> Bitcell:
    path = Path(path).resolve()
    data = yaml.safe_load(path.read_text())
    root = path.parent.parent / data.pop("root")
    for key in ("gds", "spice", "lvs_spice"):
        data[key] = root / data[key]
    return Bitcell(**data)
