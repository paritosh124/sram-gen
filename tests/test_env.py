import os
import shutil
from pathlib import Path

import pytest


@pytest.mark.parametrize("tool", ["ngspice", "magic", "netgen", "klayout"])
def test_tool_on_path(tool):
    assert shutil.which(tool)


def test_pdk_present():
    assert (Path(os.environ["PDK_ROOT"]) / "sky130A" / "libs.tech").is_dir()


def test_python_deps():
    import gdstk  # noqa: F401
    import yaml  # noqa: F401
