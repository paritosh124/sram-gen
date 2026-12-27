"""The layout, netlist and LEF that a chip gets."""
import re

import gdstk
import pytest

from sramgen.export import bus_name, export_layout, export_netlist
from sramgen.lef import free_boxes, pin_areas, write_lef
from sramgen.verify import run_drc, run_lvs
from sramgen.verify.common import load_gds_script, run_magic
from sramgen.verify.lvs import extract
from test_macro import CELL, TECH, build

sizes = pytest.mark.parametrize("rows,cols", [(16, 8), (64, 128)], ids=["16x8", "64x128"])


def test_bus_names():
    assert [bus_name(p) for p in ("a_3", "din_12", "clk", "vdd")] == ["a[3]", "din[12]", "clk", "vdd"]


def test_free_boxes_cover_all_but_the_holes():
    holes = [(2, -1, 3, 2), (2.5, 1, 5, 3), (6, 4, 7, 11), (9, 5, 12, 6)]
    boxes = free_boxes((10, 10), holes)
    inside = lambda x, y, some: sum(a < x < c and b < y < d for a, b, c, d in some)
    for i in range(40):
        for j in range(40):
            x, y = i / 4 + 0.1, j / 4 + 0.1
            assert inside(x, y, boxes) == (0 if inside(x, y, holes) else 1), (x, y)


def test_pin_areas_count_gates_and_diffusion():
    text = "X1 out clk n1 gnd nf ad=1 pd=1 as=2 ps=1 w=0.5 l=2\nX2 n1 CLK\n+ out gnd nf ad=1 pd=1 as=4 ps=1 w=1 l=1\nC1 out clk 1f\n"
    assert pin_areas(text, ["clk", "out"]) == ({"clk": 2.0}, {"out": 5.0})


def exported(folder, rows, cols):
    gds, spice, made = build(folder, rows, cols)
    macro = export_layout(TECH, gds, made, folder / "chip.gds")
    export_netlist(TECH, spice, made.name, folder / "chip.spice")
    return macro, folder / "chip.gds", folder / "chip.spice", gds, made


def shapes(path, name, layer):
    return next(c for c in gdstk.read_gds(path).cells if c.name == name).get_polygons(layer=TECH.layers[layer][0], datatype=TECH.layers[layer][1])


@sizes
def test_the_exported_layout_is_the_same_one_moved(rows, cols, tmp_path):
    macro, chip, _, gds, made = exported(tmp_path, rows, cols)
    assert (macro.rows, macro.words) == (rows, cols // 4)
    one, other = (next(c for c in gdstk.read_gds(path).cells if c.name == macro.name) for path in (gds, chip))
    (x0, y0), (x1, y1) = other.bounding_box()
    assert (x0, y0, x1, y1) == pytest.approx((0, 0, *macro.size), abs=1e-6)
    for layer in TECH.layers:
        if layer == "outline":
            continue
        number = dict(layer=TECH.layers[layer][0], datatype=TECH.layers[layer][1])
        moved = [p.translate(-made.boundary[0], -made.boundary[1]) for p in one.get_polygons(**number)]
        box = lambda p: tuple(round(float(v), 3) for corner in p.bounding_box() for v in corner)
        assert sorted(map(box, moved)) == sorted(map(box, other.get_polygons(**number))), layer


@pytest.mark.parametrize("deck", ["pdk", "shuttle"])
def test_the_exported_layout_is_drc_clean(deck, tmp_path):
    macro, chip, *_ = exported(tmp_path, 16, 8)
    found = run_drc(chip, macro.name, TECH, tmp_path / "drc", *([TECH.shuttle_deck] if deck == "shuttle" else [])).violations
    assert not [v for v in found if not CELL.allows(v)]


@sizes
def test_the_exported_layout_matches_the_exported_netlist(rows, cols, tmp_path):
    macro, chip, spice, *_ = exported(tmp_path, rows, cols)
    assert f".subckt {macro.name} clk csb web a[0] a[1]" in spice.read_text()
    assert run_lvs(chip, macro.name, spice, TECH, tmp_path / "lvs").match


def test_only_circuits_get_the_name_of_the_macro(tmp_path):
    (tmp_path / "in").write_text(".subckt write a hold\nX1 a hold\n+ w sky130_fd_pr__nf w=1\n.ends write\n.subckt hold q\n.ends\n"
                                 ".subckt top a_0 write\nx0 a_0 write write\nx1 write\n+ hold\n.ends\n")
    export_netlist(TECH, tmp_path / "in", "top", tmp_path / "out")
    assert (tmp_path / "out").read_text() == (
        ".subckt top_write a hold\nX1 a hold w sky130_fd_pr__nf w=1\n.ends top_write\n.subckt top_hold q\n.ends\n"
        ".subckt top a[0] write\nx0 a[0] write top_write\nx1 write top_hold\n.ends\n")


def test_two_sizes_in_one_chip_share_only_cells_of_the_foundry(tmp_path):
    """A chip merges layouts by the names of their cells, and netlists too."""
    names = []
    for rows, cols in ((16, 8), (32, 16)):
        folder = tmp_path / f"{rows}x{cols}"
        folder.mkdir()
        macro, chip, spice, *_ = exported(folder, rows, cols)
        cells = {cell.name for cell in gdstk.read_gds(chip).cells}
        circuits = re.findall(r"^\.subckt (\S+)", spice.read_text(), re.M)
        assert macro.name in cells and macro.name in circuits and len(circuits) == len(set(circuits))
        names.append((cells, set(circuits)))
    for one, other in zip(*names):
        assert one & other and all(name.startswith("sky130_fd_") for name in one & other), one & other


def read_lef(text: str) -> tuple:
    """Pins with their area and boxes, and the boxes of the obstructions, as a plain reader of the file sees them."""
    pins, blocked, pin, layer = {}, {}, None, None
    for line in text.splitlines():
        words = line.replace(";", "").split()
        if not words:
            continue
        if words[0] == "PIN":
            pin = pins.setdefault(words[1], {"boxes": []})
        elif words[0] == "OBS":
            pin = None
        elif words[0].startswith("ANTENNA"):
            pin[words[0]] = float(words[1])
            assert words[2:] in ([], ["LAYER", TECH.lef_layers["wire4"]])
        elif words[0] == "LAYER":
            layer = words[1]
        elif words[0] == "RECT":
            box = tuple(map(float, words[1:]))
            (blocked.setdefault(layer, []) if pin is None else pin["boxes"]).append(box)
    return pins, blocked


@sizes
def test_lef_agrees_with_the_one_magic_writes(rows, cols, tmp_path):
    macro, chip, *_ = exported(tmp_path, rows, cols)
    write_lef(TECH, macro, extract(chip, macro.name, TECH, tmp_path / "x").read_text(), tmp_path / "ours.lef")
    run_magic(f"{load_gds_script(chip, macro.name)}\nlef write magic.lef -hide", TECH, tmp_path)
    ours, theirs = (tmp_path / f"{who}.lef" for who in ("ours", "magic"))
    size = lambda path: tuple(map(float, re.search(r"SIZE ([\d.]+) BY ([\d.]+)", path.read_text()).groups()))
    assert size(ours) == pytest.approx(size(theirs), abs=0.001)
    pins, magic = read_lef(ours.read_text())[0], read_lef(theirs.read_text())[0]
    assert pins.keys() == magic.keys() and len(pins) == 3 + (4 * rows).bit_length() - 1 + 2 * (cols // 4) + 2
    for name, pin in pins.items():
        assert pin["boxes"]
        if name not in ("vdd", "gnd"):
            key = "ANTENNADIFFAREA" if name.startswith("dout") else "ANTENNAGATEAREA"
            assert pin[key] == pytest.approx(magic[name][key], rel=0.01), name
            (box,) = pin["boxes"]
            assert box[1] == 0 and any(a <= box[0] + 1e-3 and b <= 1e-3 and c >= box[2] - 1e-3 and d >= box[3] - 1e-3 for a, b, c, d in magic[name]["boxes"]), name


@sizes
def test_lef_tells_the_metal_that_the_pins_have_inside(rows, cols, tmp_path):
    """It counts towards the antenna limit on the metal of the pins, together with what the router adds there."""
    macro, chip, *_ = exported(tmp_path, rows, cols)
    write_lef(TECH, macro, extract(chip, macro.name, TECH, tmp_path / "x").read_text(), tmp_path / "ours.lef")
    metal = gdstk.boolean(shapes(chip, macro.name, "wire4"), [], "or")
    signals = {name: pin for name, pin in read_lef((tmp_path / "ours.lef").read_text())[0].items() if name not in ("vdd", "gnd")}
    assert len(signals) == 3 + (4 * rows).bit_length() - 1 + 2 * (cols // 4)
    for name, pin in signals.items():
        ((x0, y0, x1, y1),) = pin["boxes"]
        (wire,) = [p for p in metal if p.contain(((x0 + x1) / 2, (y0 + y1) / 2))]
        side = wire.perimeter() * 0.8  # its thickness in the technology LEF
        assert side <= pin.get("ANTENNAPARTIALMETALSIDEAREA", 0) + 0.01 < 1.3 * side + 0.01, name


@sizes
def test_obstructions_cover_all_metal_that_is_no_pin(rows, cols, tmp_path):
    macro, chip, *_ = exported(tmp_path, rows, cols)
    write_lef(TECH, macro, extract(chip, macro.name, TECH, tmp_path / "x").read_text(), tmp_path / "ours.lef")
    pins, blocked = read_lef((tmp_path / "ours.lef").read_text())
    made = lambda boxes: [gdstk.rectangle(box[:2], box[2:]) for box in boxes]
    pads = [box for pin in pins.values() for box in pin["boxes"]]
    assert set(blocked) == set(TECH.lef_layers.values())
    for name, layer in TECH.lef_layers.items():
        metal = shapes(chip, macro.name, name)
        assert metal
        if name != "wire4":
            assert blocked[layer] == [(0, 0, *(round(v, 3) for v in macro.size))]
            continue
        # The router keeps its distance from an obstruction, and so it has to be able to reach the pins between them
        room = TECH.rules["wire4_space"] - 0.001
        assert not gdstk.boolean(made(blocked[layer]), made((a - room, b - room, c + room, d + room) for a, b, c, d in pads), "and")
        space = TECH.rules["wire4_wide_space"] + 0.001
        near = made((a - space, b - space, c + space, d + space) for a, b, c, d in pads)
        assert not gdstk.boolean(metal, made(blocked[layer]) + near, "not")
        # Each pin is metal all over, and what lies beside it within that distance belongs to the pin
        assert not gdstk.boolean(made((a + 0.001, b + 0.001, c - 0.001, d - 0.001) for a, b, c, d in pads), metal, "not")
        for shape in gdstk.boolean(metal, made(blocked[layer]), "not"):
            (x0, y0), (x1, y1) = shape.bounding_box()
            assert any(x0 < c and a < x1 and y0 < d + 0.001 and b < y1 + 0.001 for a, b, c, d in pads), (x0, y0, x1, y1)


def test_a_pin_without_a_transistor_is_an_error(tmp_path):
    macro, chip, *_ = exported(tmp_path, 16, 8)
    text = extract(chip, macro.name, TECH, tmp_path / "x").read_text()
    with pytest.raises(ValueError, match=r"no transistor on the pin din\[1\]"):
        write_lef(TECH, macro, text.replace("din[1]", "other"), tmp_path / "ours.lef")
