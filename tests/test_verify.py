import os

import pytest

from conftest import HD, INV
from sramgen.verify import ToolError, run_drc, run_lvs, run_magic_drc, run_sim


@pytest.fixture(params=[run_drc, run_magic_drc], ids=["klayout", "magic"])
def drc(request):
    return request.param


def test_drc_clean_layout(drc, drc_gds, tech, tmp_path):
    assert drc(drc_gds(), "fixture", tech, tmp_path).violations == []


def test_drc_reports_spacing_error_in_micrometres(drc, drc_gds, tech, tmp_path):
    found = drc(drc_gds(bad=True), "fixture", tech, tmp_path).violations
    assert found
    x0, y0, x1, y1 = found[0].bbox
    assert 4.5 < x0 < 6 and 4.5 < x1 < 6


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
