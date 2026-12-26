"""Describe a foundry bitcell and the cells around it from data. A bitcell has one pair of bitlines and one wordline."""
import re
from dataclasses import dataclass, fields
from pathlib import Path

from .data import check, load

ROLES = ("bitline", "bitline_bar", "wordline", "power", "ground", "well_power", "well_ground")
ORIENTATIONS = ("R0", "R180", "MX", "MY")


@dataclass(frozen=True)
class Cell:
    name: str
    ports: list  # empty for a cell without devices
    gds: Path
    netlist: Path  # for LVS; None for a cell without devices


@dataclass(frozen=True)
class Axis:
    """One direction of the array grid: edges around a repeated unit."""
    sizes: dict  # name -> width or height, in the order of the tile table
    first: list
    repeat: list
    between: list  # goes between two repeats
    last: list
    bits: list  # the names in `repeat` that hold bits

    def sequence(self, label: str, bits: int) -> list:
        """(name, position, bit number or None) of everything along the axis."""
        if type(bits) is not int or bits < 1 or bits % len(self.bits):
            raise ValueError(f"{label} must be a positive multiple of {len(self.bits)}, got {bits!r}")
        names = [*self.first]
        for i in range(bits // len(self.bits)):
            names += [*(self.between if i else []), *self.repeat]
        names += self.last
        out, position, bit = [], 0, 0
        for name in names:
            is_bit = name in self.bits
            out.append((name, position, bit if is_bit else None))
            position = round(position + self.sizes[name], 6)
            bit += is_bit
        return out

    def length(self, label: str, bits: int) -> float:
        name, position, _ = self.sequence(label, bits)[-1]
        return round(position + self.sizes[name], 6)


@dataclass(frozen=True)
class Bitcell:
    name: str
    ports: list
    roles: dict  # port -> role, for all cells
    storage: list  # internal nodes, true then complement
    bitline_load_ff: float  # load of one bitline at full height, for simulation
    wordline_exit: float  # where a wordline leaves the row end cell on the second metal, from the bottom of the cell
    spice: Path
    cells: dict  # key -> Cell
    columns: Axis
    rows: Axis
    tiles: dict  # row name -> [(cell key, orientation)] in the order of columns.sizes
    bit_cells: list  # cell key of row 0, 1, ... then repeated
    column_ends: list  # cell keys at the bottom and top of each column
    pin_layers: dict  # "layer/texttype" of a label -> [layer, datatype] of its pin shape
    drc_exceptions: dict  # rule of the shuttle deck that the foundry cells break -> why
    lvs_corrections: dict  # text in the vendor LVS netlists that disagrees with the layout
    model_aliases: dict  # model name in the vendor netlists -> name the tools accept

    def sim_netlist(self, workdir: Path) -> Path:
        return _write(workdir, self.spice, self._aliased(self.spice))

    def lvs_netlist(self, workdir: Path, cell: Cell) -> Path:
        # the extractor writes plain micrometres
        plain = {c.name: re.sub(r"\b([wl]=[\d.]+)u\b", r"\1", self._aliased(c.netlist), flags=re.I)
                 for c in self.cells.values() if c.netlist}
        text = plain[cell.name]
        for old, new in self.lvs_corrections.items():
            if not any(old in t for t in plain.values()):
                raise ValueError(f"{self.name}: correction matches nothing: {old}")
            text = text.replace(old, new)
        return _write(workdir, cell.netlist, text)

    def allows(self, violation) -> bool:
        """True for a listed rule violation that lies in the foundry's own geometry."""
        return violation.rule in self.drc_exceptions and violation.cell in {c.name for c in self.cells.values()}

    def _aliased(self, source: Path) -> str:
        text = source.read_text()
        for old, new in self.model_aliases.items():
            text = text.replace(old, new)
        return text


def _write(workdir: Path, source: Path, text: str) -> Path:
    out = Path(workdir).resolve() / source.name
    out.write_text(text)
    return out


def load_bitcell(path: Path) -> Bitcell:
    path = Path(path).resolve()
    data = load(path, Bitcell, extra=("root",))
    root = path.parent.parent / data.pop("root")
    data["spice"] = root / data["spice"]
    data["cells"] = {key: _cell(root, f"{path}: cells: {key}", value) for key, value in data["cells"].items()}
    for axis in ("columns", "rows"):
        data[axis] = Axis(**check(f"{path}: {axis}", data[axis], {f.name: f.type for f in fields(Axis)}))
    data["tiles"] = {row: [tuple(tile.split()) for tile in tiles] for row, tiles in data["tiles"].items()}
    cell = Bitcell(**data)
    _check(path, cell)
    return cell


def _cell(root: Path, where: str, value: dict) -> Cell:
    if isinstance(value, dict) and "ports" not in value and "netlist" not in value:
        value = {**value, "ports": [], "netlist": ""}
    value = check(where, value, {"name": str, "gds": str, "netlist": str, "ports": list})
    return Cell(value["name"], value["ports"], root / value["gds"], root / value["netlist"] if value["netlist"] else None)


def _check(path: Path, b: Bitcell) -> None:
    def require(ok, message):
        if not ok:
            raise ValueError(f"{path}: {message}")

    for port in {*b.ports, *(p for c in b.cells.values() for p in c.ports)}:
        require(b.roles.get(port) in ROLES, f"port {port} has no role")
    for label, axis in (("columns", b.columns), ("rows", b.rows)):
        used = {*axis.first, *axis.repeat, *axis.between, *axis.last}
        require(used <= axis.sizes.keys(), f"{label}: no size for {sorted(used - axis.sizes.keys())}")
        names = [*axis.first, *axis.repeat, *axis.between, *axis.last]
        require(axis.bits and set(axis.bits) <= set(axis.repeat), f"{label}: bits must be in repeat")
        require(all(names.count(bit) == 1 for bit in axis.bits), f"{label}: each of {axis.bits} may be used only once")
    require(b.tiles.keys() == b.rows.sizes.keys(), f"tiles has rows {list(b.tiles)}, expected {list(b.rows.sizes)}")
    for row, tiles in b.tiles.items():
        require(len(tiles) == len(b.columns.sizes), f"tiles: {row} needs {len(b.columns.sizes)} entries")
        for tile in tiles:
            require(len(tile) == 2 and tile[0] in b.cells and tile[1] in ORIENTATIONS,
                    f"tiles: {row}: bad entry {' '.join(tile)}")
    require(b.bit_cells, "bit_cells is empty")
    for key in (*b.bit_cells, *b.column_ends):
        require(key in b.cells and b.cells[key].ports, f"{key} is not a cell with ports")
