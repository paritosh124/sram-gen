"""Schematic netlists, built independently of the layout."""
from pathlib import Path


class Circuit:
    def __init__(self, name: str, ports: list):
        self.name = name
        self.ports = list(ports)
        self._cells = {}  # name -> (port count, subcircuit text)
        self._instances = []

    def use(self, spice: Path) -> None:
        """Register every subcircuit defined in a SPICE file."""
        block = []
        for line in Path(spice).read_text().splitlines():
            if line.lower().startswith(".subckt"):
                block = [line]
            elif block:
                block.append(line)
                if line.lower().startswith(".ends"):
                    header = [w for w in block[0].split()[1:] if "=" not in w]
                    self._cells[header[0]] = (len(header) - 1, "\n".join(block))
                    block = []

    def add(self, inst: str, cell: str, nets: list) -> None:
        if cell not in self._cells:
            raise ValueError(f"unknown cell {cell}")
        count = self._cells[cell][0]
        if len(nets) != count:
            raise ValueError(f"{inst}: {cell} has {count} ports, got {len(nets)} nets")
        self._instances.append((inst, cell, list(nets)))

    def write_spice(self, path: Path) -> None:
        used = dict.fromkeys(cell for _, cell, _ in self._instances)
        lines = [self._cells[cell][1] for cell in used]
        lines.append(f".subckt {self.name} {' '.join(self.ports)}")
        lines += [f"{inst} {' '.join(nets)} {cell}" for inst, cell, nets in self._instances]
        lines.append(".ends")
        Path(path).write_text("\n".join(lines) + "\n")
