"""Read a YAML file into a dataclass, naming the file and key of any mistake."""
from dataclasses import fields
from pathlib import Path

import yaml


def load(path: Path, cls, extra: tuple = ()) -> dict:
    """The file's keys, checked against the fields of `cls` and the names in `extra`."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    expected = {f.name: f.type for f in fields(cls)} | dict.fromkeys(extra)
    for problem, names in (("missing", expected.keys() - data.keys()), ("unknown", data.keys() - expected.keys())):
        if names:
            raise ValueError(f"{path}: {problem} keys: {', '.join(sorted(names))}")
    for key, value in data.items():
        if expected[key] in (str, list, dict, int, bool) and type(value) is not expected[key]:
            raise ValueError(f"{path}: {key} must be a {expected[key].__name__}, got {value!r}")
    return data
