"""Read a YAML file into a dataclass, naming the file and key of any mistake."""
from dataclasses import fields
from pathlib import Path

import yaml


def load(path: Path, cls, extra: tuple = ()) -> dict:
    """The file's keys, checked against the fields of `cls` and the names in `extra`."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return check(str(path), data, {f.name: f.type for f in fields(cls)} | dict.fromkeys(extra))


def check(where: str, data: dict, expected: dict) -> dict:
    """`data` if it has exactly the expected keys, with the expected type where that is a plain one."""
    if not isinstance(data, dict):
        raise ValueError(f"{where} must be a dict, got {data!r}")
    for problem, names in (("missing", expected.keys() - data.keys()), ("unknown", data.keys() - expected.keys())):
        if names:
            raise ValueError(f"{where}: {problem} keys: {', '.join(sorted(names))}")
    for key, value in data.items():
        if expected[key] is float and type(value) in (int, float):
            continue
        if expected[key] in (str, list, dict, int, float, bool) and type(value) is not expected[key]:
            raise ValueError(f"{where}: {key} must be a {expected[key].__name__}, got {value!r}")
    return data
