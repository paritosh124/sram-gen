"""Load process data. No process-specific names belong in this package."""
import os
from dataclasses import dataclass
from pathlib import Path

from .data import load

GRID = 0.005  # micrometres, on which every corner has to lie


@dataclass(frozen=True)
class Tech:
    name: str
    corners: list
    temps: list
    voltages: list
    mismatch: str
    nominal: list  # corner, temperature, voltage
    foundry_prefix: str  # start of the name of every cell and model of the foundry
    device_prefix: str  # start of the name of every device model
    core_device_prefix: str  # the same for the models that only bitcells may use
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
    lef_layers: dict  # conductor -> its name in the technology LEF
    rules: dict  # name -> micrometres
    sizes: dict  # transistor of a periphery circuit -> width, number in parallel, optional length

    def pdk_path(self, relative: str) -> Path:
        if "PDK_ROOT" not in os.environ:
            raise ValueError("PDK_ROOT is not set: it must name the folder that holds the PDK")
        return Path(os.environ["PDK_ROOT"]) / self.name / relative


def _is_size(entry) -> bool:
    if not isinstance(entry, list) or len(entry) not in (2, 3) or type(entry[1]) is not int or entry[1] < 1:
        return False
    lengths = [entry[0], *entry[2:]]
    return all(type(v) in (int, float) and v > 0 and abs(v / GRID - round(v / GRID)) < 1e-6 for v in lengths)


def load_tech(path: Path) -> Tech:
    data = load(path, Tech)
    data["layers"] = {name: tuple(pair) for name, pair in data["layers"].items()}
    for name, entry in data["sizes"].items():
        if not _is_size(entry):
            raise ValueError(f"{path}: sizes: {name} must be [width, number] or [width, number, length] in steps of "
                             f"{GRID} um, got {entry!r}")
    data["shuttle_deck"] = Path(path).resolve().parent.parent / data["shuttle_deck"]
    return Tech(**data)
