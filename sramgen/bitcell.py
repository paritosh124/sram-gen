"""Describe a foundry bitcell from data."""
import re
from dataclasses import dataclass
from pathlib import Path

from .data import load


@dataclass(frozen=True)
class EndCell:
    name: str
    ports: list
    gds: Path
    lvs_spice: Path


@dataclass(frozen=True)
class Bitcell:
    name: str
    ports: list
    roles: dict  # role -> ports, by access port
    storage: list  # internal nodes, true then complement
    pitch_x: float
    pitch_y: float
    gds: Path
    spice: Path
    lvs_spice: Path
    mirror_x: bool
    mirror_y: bool
    rows_multiple_of: int
    lvs_corrections: dict  # text in the vendor LVS netlist that disagrees with the layout
    end_rows: list  # EndCell rows closing the array, from the array outward
    model_aliases: dict  # model name in the vendor netlists -> name the tools accept

    def role(self, port: str) -> tuple:
        """(role, access port) of a port."""
        for role, ports in self.roles.items():
            if port in ports:
                return role, ports.index(port)
        raise ValueError(f"{self.name}: port {port} has no role")

    def sim_netlist(self, workdir: Path) -> Path:
        return self._aliased(self.spice, workdir)

    def lvs_netlist(self, workdir: Path, cell=None) -> Path:
        out = self._aliased((cell or self).lvs_spice, workdir)
        # the extractor writes plain micrometres
        text = re.sub(r"\b([wl]=[\d.]+)u\b", r"\1", out.read_text(), flags=re.I)
        for old, new in self.lvs_corrections.items():
            if cell is None and old not in text:
                raise ValueError(f"{self.name}: correction matches nothing: {old}")
            text = text.replace(old, new)
        out.write_text(text)
        return out

    def _aliased(self, source: Path, workdir: Path) -> Path:
        text = source.read_text()
        for old, new in self.model_aliases.items():
            text = text.replace(old, new)
        out = Path(workdir).resolve() / source.name
        out.write_text(text)
        return out


def load_bitcell(path: Path) -> Bitcell:
    path = Path(path).resolve()
    data = load(path, Bitcell, extra=("root",))
    root = path.parent.parent / data.pop("root")
    for key in ("gds", "spice", "lvs_spice"):
        data[key] = root / data[key]
    data["end_rows"] = [EndCell(e["name"], e["ports"], root / e["gds"], root / e["lvs_spice"])
                        for e in data["end_rows"]]
    cell = Bitcell(**data)
    for port in {*cell.ports, *(p for end in cell.end_rows for p in end.ports)}:
        cell.role(port)
    return cell
