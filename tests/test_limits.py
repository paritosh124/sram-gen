"""The memory works at the limits that its Liberty files state."""
import json
from pathlib import Path

import pytest

from sramgen.characterize_macro import expected_reads, operate_macro
from sramgen.liberty import tried_phases
from test_macro import TECH, build
from test_macro_sim import full_program

MEASURED = sorted((Path(__file__).parent.parent / "macros/sram_256x32/measured").glob("*C_*.json"))


# Clock, input that comes, input that leaves: places in the list of transition times
EDGES = {"fast": (0, 0, 0), "slow": (2, 2, 2), "fast-then-slow": (0, 0, 2)}


@pytest.mark.parametrize("edges", EDGES)
@pytest.mark.parametrize("path", MEASURED, ids=[path.stem for path in MEASURED])
def test_the_full_memory_works_at_its_limits(path, edges, tmp_path):
    """The shortest clock phases, with every input right only from the setup time before the clock edge to the hold time
    after it, each bit with its own times. All without wire resistance and margins, which the file then adds."""
    m = json.loads(path.read_text())
    clock, comes, leaves = EDGES[edges]
    high, low = tried_phases(m)
    setup = m["setup_fall"][clock][comes], m["setup_rise"][clock][comes]  # of a 0 and of a 1
    hold = m["hold_rise"][clock][leaves], m["hold_fall"][clock][leaves]
    gds, _, made = build(tmp_path, 64, 128)
    last = 2 ** 32 - 1
    operations = [*full_program(64, 32), ("idle", None, None), ("read", 0, None)]
    assert operations[-3] == ("write", 0, last)
    found = operate_macro(TECH, gds, made, operations, high + low, tmp_path / "sim", m["corner"], m["temp"], m["vdd"],
                          setup=setup, hold=hold, high=high, slew=tuple(m["slews"][i] for i in EDGES[edges]), limit=21000)
    print(path.stem, edges, "high", round(high, 3), "low", round(low, 3), "setup", setup, "hold", hold, "delay", round(found["delay"], 3))
    for i, (word, bits) in enumerate(zip(expected_reads(operations), found["held"])):
        if word is not None:
            assert bits == [word >> bit & 1 for bit in range(32)], operations[i]
    # Both have a load of 30 fF. A read at the shortest clock is as fast as the measured one, and the measurement is not out of date
    assert found["delay"] == pytest.approx(max(m[f"delay_{way}"][clock][1] for way in ("rise", "fall")), rel=0.03)
