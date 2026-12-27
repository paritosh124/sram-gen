"""The memory works at the limits that its Liberty files state."""
import json
from pathlib import Path

import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from sramgen.liberty import tried_phases
from test_macro import TECH, build
from test_macro_sim import full_program

MEASURED = sorted((Path(__file__).parent.parent / "macros/sram_256x32/measured").glob("*C_*.json"))


@pytest.mark.parametrize("edges", ["fast", "slow"])
@pytest.mark.parametrize("path", MEASURED, ids=[path.stem for path in MEASURED])
def test_the_full_memory_works_at_its_limits(path, edges, tmp_path):
    """The shortest clock phases, with every input right only from the setup time before the clock edge to the hold time
    after it. Both without wire resistance, as they were measured; the file then allows for that and a margin."""
    m = json.loads(path.read_text())
    k = 0 if edges == "fast" else -1
    high, low = tried_phases(m)
    setup, hold = (max(m[f"{kind}_{way}"][k][k] for way in ("rise", "fall")) for kind in ("setup", "hold"))
    gds, _, made = build(tmp_path, 64, 128)
    operations = full_program(64, 32)
    found = operate_macro(TECH, gds, made, operations, high + low, tmp_path / "sim", m["corner"], m["temp"], m["vdd"],
                          setup=setup, hold=hold, high=high, slew=m["slews"][k], limit=21000)
    print(path.stem, edges, "high", round(high, 3), "low", round(low, 3), "setup", setup, "hold", hold, "delay", round(found["delay"], 3))
    for i, (word, bits) in enumerate(zip(expected_reads(operations), found["held"])):
        if word is not None:
            assert bits == [word >> bit & 1 for bit in range(32)], operations[i]
