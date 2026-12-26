"""Load process data. No process-specific names belong in this package."""
import os
from dataclasses import dataclass, fields
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Tech:
    name: str
    layers: dict
    rules: dict
    corners: list
    temps: list
    voltages: list
    model_lib: str
    magicrc: str
    netgen_setup: str
    drc_style: str
    klayout_deck: str

    def pdk_path(self, relative: str) -> Path:
        return Path(os.environ["PDK_ROOT"]) / self.name / relative


def load_tech(path: Path) -> Tech:
    data = yaml.safe_load(Path(path).read_text()) or {}
    missing = [f.name for f in fields(Tech) if f.name not in data]
    if missing:
        raise ValueError(f"{path}: missing keys: {', '.join(missing)}")
    data["layers"] = {k: tuple(v) for k, v in data["layers"].items()}
    return Tech(**{f.name: data[f.name] for f in fields(Tech)})
