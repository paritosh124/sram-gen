"""The Liberty file says what was measured, and other tools read the same from it."""
import re
from types import SimpleNamespace

import pytest

from sramgen.liberty import corner_name, longest, tried_phases, wire_cost, with_wires, write_liberty
from sramgen.verify.common import run_tool
from sramgen.verilog import write_verilog

MACRO = SimpleNamespace(name="sram_64x2", size=(132.17, 83.83), rows=16, words=2)
POINT = "tt", 27, 1.8
DELAYS = {"16x8": {"tt": (2.7, 2.9), "ss": (5.0, 5.4), "fs": (3.5, 3.8)}, "64x8": {"tt": (2.9, 3.2), "ss": (5.3, 5.9), "fs": (3.8, 4.1)},
          "16x128": {"tt": (3.2, 3.6), "ss": (6.0, 6.6)}}
WIRES = {"delays": DELAYS, "input": 0.01, "clock": 0.02}


def measured() -> dict:
    """Made up, and every number is another one, so that none can stand in for its neighbour."""
    m = {"slews": [0.05, 0.25, 0.75], "loads": [0.005, 0.03, 0.1, 0.3], "leakage": 1234.0, "energy": {"read": 20.0, "write": 26.0, "idle": 3.0},
         "capacitance": {"clk": 0.11, "csb": 0.003, "web": 0.004, "a": 0.005, "din": 0.006}}
    for k, way in enumerate(("rise", "fall")):
        m[f"delay_{way}"] = [[3 + 0.1 * k + 0.2 * i + 0.03 * j for j in range(4)] for i in range(3)]
        m[f"transition_{way}"] = [[0.05 + 0.01 * k + 0.002 * i + 0.1 * j for j in range(4)] for i in range(3)]
        m[f"setup_{way}"] = [[0.1 + 0.05 * k - 0.02 * i + 0.07 * j for j in range(3)] for i in range(3)]
        m[f"hold_{way}"] = [[-0.03 - 0.01 * k + 0.02 * i - 0.05 * j for j in range(3)] for i in range(3)]
    return m


def test_names_of_the_corners():
    assert [corner_name(*p) for p in (("tt", 27, 1.8), ("ss", -40, 1.62), ("fs", 100, 1.62))] == ["tt_027C_1v80", "ss_n40C_1v62", "fs_100C_1v62"]


def test_wire_resistance_adds_what_height_and_width_cost():
    assert wire_cost(DELAYS, "tt") == pytest.approx(0.3 + 0.4 - 0.2)
    # Not simulated at full width: the largest part of the other corners
    assert wire_cost(DELAYS, "fs") == pytest.approx(-max(0.5 / 3.2, 0.8 / 6.0))


def test_measurements_with_wires():
    m = measured()
    out = with_wires(m, WIRES, "tt")
    assert out["delay_fall"][1][2] == pytest.approx((m["delay_fall"][1][2] + 0.5) * 1.03)
    share = 0.5 / longest(m, slice(0, 2))
    assert out["transition_rise"][0][3] == pytest.approx(m["transition_rise"][0][3] * (1 + share))
    assert out["setup_rise"][2][1] == pytest.approx(m["setup_rise"][2][1] + 0.01)
    assert out["hold_rise"][2][1] == pytest.approx(m["hold_rise"][2][1] + 0.02 + 0.03 + 0.15 * 0.25)  # the clock wire and a margin
    high, low = tried_phases(m)
    assert (high, low) == pytest.approx((1.05 * 3.5, 0.75 * 3.5))
    assert (out["high"], out["low"]) == pytest.approx((high * 1.1 * (1 + share), low * 1.1 * (1 + share)))
    part = with_wires(m, WIRES, "fs")
    assert part["delay_rise"][0][0] == pytest.approx(3 * (1 + 0.5 / 3.2) * 1.03)
    assert m == measured()  # the measurements stay as they are


@pytest.fixture
def files(tmp_path):
    m = with_wires(measured(), WIRES, "tt")
    write_liberty(MACRO, m, *POINT, tmp_path / "memory.lib")
    write_verilog(MACRO, tmp_path / "memory.v")
    ports = "clk, csb, web, a, din, dout"
    (tmp_path / "chip.v").write_text(f"module chip({ports}); input clk, csb, web; input [5:0] a; input [1:0] din; output [1:0] dout;\n"
                                     f"{MACRO.name} memory ({', '.join(f'.{p}({p})' for p in ports.split(', '))});\nendmodule\n")
    return tmp_path, m


def sta(folder, commands: str) -> str:
    (folder / "run.tcl").write_text("read_liberty memory.lib\nread_verilog chip.v\nlink_design chip\n"
                                    "create_clock -name clk -period 20 [get_ports clk]\nset_propagated_clock clk\n" + commands + "\n")
    out = run_tool(["sta", "-no_splash", "-exit", "run.tcl"], folder)
    assert "Error" not in out and "Warning" not in out, out
    return out


def number(out: str, what: str) -> float:
    lines = [line for line in out.splitlines() if re.search(what, line)]
    assert len(lines) == 1, out
    return float(re.search(r"-?\d+\.\d+", lines[0]).group())


@pytest.mark.parametrize("i,j", [(0, 0), (0, 3), (2, 0), (1, 2)])
@pytest.mark.parametrize("way", ["rise", "fall"])
def test_sta_finds_the_delay(files, i, j, way):
    folder, m = files
    out = sta(folder, f"set_input_transition {m['slews'][i]} [get_ports clk]\nset_load {m['loads'][j]} [get_ports dout]\n"
                      f"set_output_delay 0 -clock clk [get_ports dout]\nreport_checks -{way}_to dout[1] -digits 5 -fields {{slew cap}}")
    line = next(line for line in out.splitlines() if "memory/dout[1]" in line)
    slew, delay = re.findall(r"-?\d+\.\d+", line)[-3:-1]
    assert float(delay) == pytest.approx(m[f"delay_{way}"][i][j], abs=2e-4)
    assert float(slew) == pytest.approx(m[f"transition_{way}"][i][j], abs=2e-4)


@pytest.mark.parametrize("pin", ["csb", "web", "a[5]", "din[0]"])
@pytest.mark.parametrize("way", ["rise", "fall"])
def test_sta_finds_setup_and_hold(files, pin, way):
    folder, m = files
    for i, j in ((0, 2), (2, 1)):
        for kind, side in (("setup", "max"), ("hold", "min")):
            out = sta(folder, f"set_input_transition {m['slews'][i]} [get_ports clk]\nset_input_transition {m['slews'][j]} [get_ports {{{pin}}}]\n"
                              f"set_input_delay 1 -clock clk [get_ports {{{pin}}}]\n"
                              f"report_checks -path_delay {side} -{way}_through [get_pins {{memory/{pin}}}] -digits 5")
            sign = -1 if kind == "setup" else 1
            assert number(out, f"library {kind} time") == pytest.approx(sign * m[f"{kind}_{way}"][i][j], abs=2e-4)


def test_sta_finds_the_limits_of_the_clock(files):
    folder, m = files
    numbers = lambda out: [abs(float(v)) for v in re.findall(r"-?\d+\.\d+", out)]
    assert m["high"] + m["low"] == pytest.approx(min(numbers(sta(folder, "report_check_types -min_period -verbose -digits 4")),
                                                     key=lambda v: abs(v - m["high"] - m["low"])), abs=1e-3)
    # Only the worst pulse is reported, so each phase in turn is the short one
    for phase, fall in (("high", 2), ("low", 18)):
        out = sta(folder, f"create_clock -name clk -period 20 -waveform {{0 {fall}}} [get_ports clk]\n"
                          "report_check_types -min_pulse_width -verbose -digits 4")
        assert any(abs(v - m[phase]) < 1e-3 for v in numbers(out)), (phase, out)


@pytest.mark.parametrize("kind,csb,web", [("read", 0, 1), ("write", 0, 0), ("idle", 1, 1)])
def test_sta_finds_the_power(files, kind, csb, web):
    folder, m = files
    still = "\n".join(f"set_case_analysis {value} [get_ports {net}]" for net, value in (("csb", csb), ("web", web)))
    out = sta(folder, f"set_power_activity -input -activity 0 -duty 0\n{still}\nreport_power -digits 6")
    numbers = re.findall(r"\d\.\d+e[-+]\d+", next(line for line in out.splitlines() if line.startswith("Total")))
    assert float(numbers[0]) == pytest.approx(m["energy"][kind] * 1e-12 / 20e-9, rel=0.01)
    assert float(numbers[2]) == pytest.approx(m["leakage"] * 1e-9, rel=0.01)


def test_yosys_finds_the_ports_of_the_model(files):
    folder, _ = files
    out = run_tool(["yosys", "-p", "read_liberty -lib memory.lib; read_verilog chip.v; hierarchy -check -top chip; check -assert; stat"], folder)
    assert MACRO.name in out and "Warning" not in out, out
