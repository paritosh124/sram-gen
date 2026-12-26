import os
from pathlib import Path

import gdstk
import pytest

from conftest import HD, INV
from sramgen.verify import ToolError, run_antenna, run_drc, run_lvs, run_magic_drc, run_sim
from sramgen.verify.common import run_tool
from sramgen.verify.lvs import check_capacitors, extract, is_match


def run_shuttle_drc(gds, top, tech, workdir):
    return run_drc(gds, top, tech, workdir, tech.shuttle_deck)


@pytest.fixture(params=[run_drc, run_shuttle_drc, run_magic_drc], ids=["klayout", "shuttle", "magic"])
def drc(request):
    return request.param


@pytest.mark.parametrize("width,clean", [(1, True), (100, False)])
def test_antenna_check_sees_a_large_plate_on_a_gate(width, clean, tech, tmp_path):
    cell = gdstk.Cell("plate")
    for layer, low, high in (
            ("diffusion", (0, 0), (1, 0.65)), ("n_implant", (-0.2, -0.2), (1.2, 0.85)), ("gate", (0.425, -0.6), (0.575, 0.8)),
            ("gate", (0.35, -0.8), (0.65, -0.45)), ("contact", (0.415, -0.71), (0.585, -0.54)),
            ("local", (0.33, -0.8), (0.67, -0.45)), ("local_via", (0.415, -0.71), (0.585, -0.54)),
            ("wire1", (0.3, -3), (0.7, -0.4)), ("wire1", (0, -2 - width), (2 * width, -2))):
        number, datatype = tech.layers[layer]
        cell.add(gdstk.rectangle(low, high, layer=number, datatype=datatype))
    library = gdstk.Library()
    library.add(cell)
    library.write_gds(tmp_path / "plate.gds")
    assert (run_antenna(tmp_path / "plate.gds", "plate", tech, tmp_path / "check") == []) == clean


def test_drc_clean_layout(drc, drc_gds, tech, tmp_path):
    assert drc(drc_gds(), "fixture", tech, tmp_path).violations == []


def test_drc_reports_spacing_error_in_micrometres(drc, drc_gds, tech, tmp_path):
    found = drc(drc_gds("spacing"), "fixture", tech, tmp_path).violations
    assert found
    x0, y0, x1, y1 = found[0].bbox
    assert 4.5 < x0 < 6 and 4.5 < x1 < 6


@pytest.mark.parametrize("error,rule", [("spacing", "m1.2"), ("poly width", "poly"), ("off grid", "OFFGRID")])
def test_every_rule_group_is_on(error, rule, drc_gds, tech, tmp_path):
    rules = {v.rule for v in run_drc(drc_gds(error), "fixture", tech, tmp_path).violations}
    print(error, rules)
    assert any(rule in found for found in rules)


def test_drc_missing_file_raises(drc, tech, tmp_path):
    with pytest.raises(ToolError):
        drc(tmp_path / "missing.gds", "fixture", tech, tmp_path)


def test_drc_missing_cell_raises(drc, drc_gds, tech, tmp_path):
    with pytest.raises(ToolError):
        drc(drc_gds(), "no_such_cell", tech, tmp_path)


def test_lvs_match(inv_gds, inv_netlist, tech, tmp_path):
    assert run_lvs(inv_gds, INV, inv_netlist(), tech, tmp_path).match


def test_lvs_swapped_nets_fail(inv_gds, inv_netlist, tech, tmp_path):
    assert not run_lvs(inv_gds, INV, inv_netlist(swapped=True), tech, tmp_path).match


def test_sim_inverter(tech, tmp_path):
    lib = f"{os.environ['PDK_ROOT']}/{tech.name}/{tech.model_lib}"
    deck = f"""inverter
.lib "{lib}" tt
.include "{HD}/spice/sky130_fd_sc_hd.spice"
vdd vpwr 0 1.8
vin a 0 1.8
x1 a 0 0 vpwr vpwr y {INV}
.tran 10p 2n
.meas tran vout_high_in find v(y) at=1n
.end
"""
    assert run_sim(deck, tmp_path)["vout_high_in"] < 0.1


def test_sim_garbage_raises(tmp_path):
    with pytest.raises(ToolError):
        run_sim("garbage\n", tmp_path)


def test_lvs_works_from_a_path_with_spaces(inv_gds, inv_netlist, tech, tmp_path):
    work = tmp_path / "a dir with spaces"
    work.mkdir()
    gds = work / "inv.gds"
    gds.write_bytes(inv_gds.read_bytes())
    netlist = work / "inv.spice"
    netlist.write_text(inv_netlist().read_text())
    assert run_lvs(gds, INV, netlist, tech, work).match


def test_missing_tool_raises(drc_gds, tech, tmp_path, monkeypatch):
    gds = drc_gds()
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ToolError, match="klayout"):
        run_drc(gds, "fixture", tech, tmp_path)


def test_lvs_matches_a_hierarchical_cell(parent_gds, parent_netlist, tech, tmp_path):
    result = run_lvs(parent_gds, "parent", parent_netlist(), tech, tmp_path)
    print(result.log.read_text()[-3000:])
    assert result.match


def test_lvs_fails_on_a_wrong_size_below_the_top(parent_gds, parent_netlist, tech, tmp_path):
    result = run_lvs(parent_gds, "parent", parent_netlist(resized=True), tech, tmp_path)
    print(result.log.read_text()[-3000:])
    assert not result.match


def test_lvs_does_not_compare_the_layout_with_itself(inv_gds, inv_netlist, tech, tmp_path):
    schematic = tmp_path / "layout.spice"  # the name the extractor writes to
    schematic.write_text(inv_netlist(swapped=True).read_text())
    assert not run_lvs(inv_gds, INV, schematic, tech, tmp_path).match


def test_extract_accepts_a_relative_new_folder(inv_gds, tech, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert INV in extract(inv_gds, INV, tech, Path("new/build")).read_text()


@pytest.mark.parametrize("netlist,message", [
    ("X0 a b c d nfet\n", "no parasitic"),
    ("C0 a b 2f\nC1 b a -3f\n", "a to b"),
])
def test_impossible_capacitances_raise(netlist, message):
    with pytest.raises(ToolError, match=message):
        check_capacitors(netlist)


def test_a_negative_part_of_a_positive_capacitance_is_fine():
    check_capacitors("C0 a b 2f\nC1 b a -1f\n")


RC = "rc\nv1 a 0 1\nr1 a b 1k\nc1 b 0 1p\n{extra}\n.tran 10p 5n\n.meas tran vb find v(b) at=4n\n.end\n"


def test_sim_rejects_an_initial_condition_on_a_missing_node(tmp_path):
    assert run_sim(RC.format(extra=".ic v(b)=0"), tmp_path)["vb"] > 0.9
    with pytest.raises(ToolError, match="(?i)non-existent"):
        run_sim(RC.format(extra=".ic v(nosuch)=1"), tmp_path)


def test_sim_with_an_undefined_model_raises(tmp_path):
    with pytest.raises(ToolError):
        run_sim(RC.format(extra="m1 b a 0 0 nosuchmodel"), tmp_path)


def test_sim_measurement_that_never_happens_raises(tmp_path):
    with pytest.raises(ToolError, match="never"):
        run_sim(RC.format(extra=".meas tran never when v(b)=5"), tmp_path)


@pytest.fixture
def fake_tool(tmp_path, monkeypatch):
    """Replace a tool on PATH with a shell script."""
    def make(name, body):
        folder = tmp_path / "bin"
        folder.mkdir()
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
        monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return make


@pytest.mark.parametrize("body", ["exit 1", "exit 0"], ids=["crash", "no report"])
def test_drc_never_reuses_an_old_report(body, fake_tool, drc_gds, tech, tmp_path):
    gds = drc_gds()
    assert run_drc(gds, "fixture", tech, tmp_path).violations == []
    fake_tool("klayout", body)
    with pytest.raises(ToolError):
        run_drc(gds, "fixture", tech, tmp_path)


def test_drc_starts_over_after_one_crash(fake_tool, drc_gds, tech, tmp_path):
    crash = "echo 'Crash log written to x'; exit 11"
    report = "<report-database><items></items></report-database>"
    fake_tool("klayout", f"[ -e tried ] || {{ touch tried; {crash}; }}\necho '{report}' > drc.xml")
    assert run_drc(drc_gds(), "fixture", tech, tmp_path / "once").violations == []


def test_drc_that_always_crashes_raises(fake_tool, drc_gds, tech, tmp_path):
    fake_tool("klayout", "echo 'Crash log written to x'; exit 11")
    with pytest.raises(ToolError, match="11"):
        run_drc(drc_gds(), "fixture", tech, tmp_path)


def test_drc_with_a_broken_report_raises(fake_tool, drc_gds, tech, tmp_path):
    fake_tool("klayout", "echo '<report-database><items>' > drc.xml")
    with pytest.raises(ToolError):
        run_drc(drc_gds(), "fixture", tech, tmp_path)


def test_tool_that_hangs_raises(tmp_path):
    with pytest.raises(ToolError, match="timed out"):
        run_tool(["sleep", "30"], tmp_path, timeout=1)


@pytest.mark.parametrize("report,match", [
    ("Final result: \nCircuits match uniquely.\n.\n", True),
    ("Final result: \nCircuits match uniquely with port errors.\n.\n", False),
    ("Final result: \nCircuits match uniquely.\nProperty errors were found.\n", False),
    ("Final result: \nCircuits match uniquely.\n.\nThe following cells had property errors:\n inv\n", False),
    ("Cells failed matching, or top level cell failed pin matching.\nFinal result: \nCircuits match uniquely.\n", False),
    ("Circuit 1 cell pdk__nfet and Circuit 2 cell pdk__nfet are black boxes.\nFinal result: \nCircuits match uniquely.\n", True),
    ("Circuit 1 cell latch and Circuit 2 cell latch are black boxes.\nFinal result: \nCircuits match uniquely.\n", False),
    ("Final result: \nNetlists do not match.\n", False),
])
def test_only_a_clean_report_is_a_match(report, match):
    assert is_match(report, device_prefix="pdk__") is match
