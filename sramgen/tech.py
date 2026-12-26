"""Load process data. No process-specific names belong in this package."""
import os
from dataclasses import dataclass
from pathlib import Path

from .data import load


@dataclass(frozen=True)
class Tech:
    name: str
    corners: list
    temps: list
    voltages: list
    mismatch: str
    nominal: list  # corner, temperature, voltage
    device_prefix: str  # start of the name of every device model
    model_lib: str
    magicrc: str
    netgen_setup: str
    drc_style: str
    klayout_deck: str  # in the PDK
    shuttle_deck: Path  # the same rules as checked by the shuttle operator
    klayout_options: dict
    klayout_layers: str
    devices: dict  # n and p -> transistor model
    layers: dict  # name -> layer, datatype
    rules: dict  # name -> micrometres
    sizes: dict  # transistor of a periphery circuit -> width, number in parallel, optional length

    def pdk_path(self, relative: str) -> Path:
        if "PDK_ROOT" not in os.environ:
            raise ValueError("PDK_ROOT is not set: it must name the folder that holds the PDK")
        return Path(os.environ["PDK_ROOT"]) / self.name / relative


def load_tech(path: Path) -> Tech:
    data = load(path, Tech)
    data["layers"] = {name: tuple(pair) for name, pair in data["layers"].items()}
    data["shuttle_deck"] = Path(path).resolve().parent.parent / data["shuttle_deck"]
    return Tech(**data)
