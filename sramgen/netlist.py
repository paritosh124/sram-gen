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
        for line in Path(spice).read_text().replace("\n+", " ").splitlines():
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

    @property
    def instances(self) -> list:
        """(name, cell, nets) of each instance."""
        return list(self._instances)

    def _used(self) -> list:
        """Instantiated cells and every registered cell below them."""
        used, queue = {}, [cell for _, cell, _ in self._instances]
        while queue:
            cell = queue.pop(0)
            if cell not in used:
                used[cell] = True
                for line in self._cells[cell][1].splitlines():
                    words = [w for w in line.split() if "=" not in w]
                    if line[:1] in ("x", "X") and words[-1] in self._cells:
                        queue.append(words[-1])
        return list(used)

    def write_spice(self, path: Path) -> None:
        lines = [self._cells[cell][1] for cell in self._used()]
        lines.append(f".subckt {self.name} {' '.join(self.ports)}")
        lines += [f"{inst} {' '.join(nets)} {cell}" for inst, cell, nets in self._instances]
        lines.append(".ends")
        Path(path).write_text("\n".join(lines) + "\n")


def write_transistors(path: Path, name: str, ports: list, devices: list, t) -> None:
    """A subcircuit of transistors, each (kind, gate, drain, source, body, width, number in parallel, length or None)."""
    lines = [f".subckt {name} {' '.join(ports)}"]
    for i, (kind, gate, drain, source, body, width, number, length) in enumerate(devices):
        lines += [f"X{i}_{j} {drain} {gate} {source} {body} {t.devices[kind]} w={width:g} l={length or t.rules['gate_length']:g}"
                  for j in range(number)]
    Path(path).write_text("\n".join([*lines, ".ends", ""]))
