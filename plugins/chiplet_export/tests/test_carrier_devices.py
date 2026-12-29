# SPDX-License-Identifier: GPL-3.0-or-later
"""The cells of a package's carrier devices, and the geometry read from them.

The package is tests/fixtures/device_package, with a cell library of its own:
no device of a real PDK is known to the code under test.
"""

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import klayout.db as db
import pytest

from chiplet_export import carrier_devices
from chiplet_export.carrier_devices import DeviceRefused, device_cells

FIXTURE = Path(__file__).parent / "fixtures" / "device_package"
LIBRARY = {"module": "python/test_devices/__init__.py", "path": ["python/helpers"]}
PAIRS = {"Body.drawing": (30, 0), "Ma.drawing": (10, 0), "Ma.pin": (10, 2),
         "Mb.drawing": (20, 0), "Mb.pin": (20, 2), "99/0": (99, 0)}


def entry(ident, device, **params):
    return {"id": ident, "device": device, "params": params}


@pytest.fixture
def package(tmp_path):
    """A copy of the package whose manifest a case may change."""
    root = tmp_path / "package"
    shutil.copytree(FIXTURE, root)

    def change(edit):
        path = root / "libs.tech/adk/technology.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        edit(manifest)
        path.write_text(json.dumps(manifest), encoding="utf-8")
        return root

    change.root = root
    return change


@pytest.fixture
def draw(tmp_path):
    out = tmp_path / "out"
    out.mkdir()

    def run(*entries, root=FIXTURE, name="cells.gds", library=LIBRARY):
        return device_cells(root, list(entries), out / name, library=library)

    run.out = out
    return run


def by_id(record):
    return {device["id"]: device for device in record["devices"]}


def region(polygons):
    return db.Region([db.Polygon([db.Point(*p) for p in polygon]) for polygon in polygons])


def refusal(draw, *entries, kind, **options):
    """The refusal of ``kind``, after a look that nothing was left behind."""
    with pytest.raises(DeviceRefused) as refused:
        draw(*entries, **options)
    assert list(draw.out.iterdir()) == []
    assert refused.value.kind == kind
    return refused.value


def test_each_entry_is_drawn_at_its_own_size(draw):
    drawn = by_id(draw(entry("C1", "plate", w=10.5, l=5), entry("C2", "plate", w=3, l=8)))
    assert drawn["C1"]["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 10500, 5000]
    assert drawn["C2"]["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 3000, 8000]
    assert drawn["C1"]["params"] == {"w": 10.5, "l": 5}


def test_a_cell_that_ignores_a_parameter_is_refused(draw, package):
    root = package(lambda m: m["carrier_devices"]["plate"]["pcell"].pop("fixed"))
    refused = refusal(draw, entry("C1", "plate", w=10, l=5), root=root, kind="param_ignored")
    assert refused.entry is None
    assert str(refused) == (
        'The device "plate" does not follow its parameter "w": its cell "Plate" draws the same '
        "shapes for w 5, 10 and 20 um. In the carrier package, add to pcell.fixed of \"plate\" the "
        'cell argument that makes the cell use "w", or correct the cell.')


def test_a_parameter_that_only_one_other_value_shows_is_not_ignored(draw, package):
    # At its upper limit the cell draws nothing larger, and nothing is wrong.
    root = package(lambda m: m["carrier_devices"].update(capped={
        "pcell": {"library": "TestDevices", "cell": "Capped"}, "terminals": {},
        "params": {"w": {"unit": "um", "default": 4}}}))
    drawn = by_id(draw(entry("C1", "capped", w=8), root=root))
    assert drawn["C1"]["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 8000, 1000]


@pytest.mark.parametrize("limits, tried", [
    ({"min": 8}, "w 8, 10 and 20 um"), ({"min": 10, "max": 15}, "w 10 and 15 um"),
    ({"min": 5, "max": 10}, "w 5 and 10 um"), ({"min": 9, "max": 12}, "w 9, 10 and 12 um")])
def test_only_values_the_row_allows_are_tried(draw, package, limits, tried):
    def edit(manifest):
        row = manifest["carrier_devices"]["plate"]
        row["pcell"].pop("fixed")
        row["params"]["w"].update(limits)
    refused = refusal(draw, entry("C1", "plate", w=10), root=package(edit), kind="param_ignored")
    assert "shapes for %s. In" % tried in str(refused)


def test_a_parameter_with_one_allowed_value_is_passed_over(draw, package):
    def edit(manifest):
        row = manifest["carrier_devices"]["plate"]
        row["pcell"].pop("fixed")
        for rule in row["params"].values():
            rule.update(min=7, max=7, default=7)
    drawn = by_id(draw(entry("C1", "plate"), root=package(edit)))
    assert drawn["C1"]["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 7000, 7000]


def test_a_cell_that_refuses_both_other_values_is_not_called_ignoring(draw, package):
    root = package(lambda m: m["carrier_devices"].update(single={
        "pcell": {"library": "TestDevices", "cell": "Single"}, "terminals": {},
        "params": {"w": {"unit": "um", "default": 4}}}))
    drawn = by_id(draw(entry("C1", "single"), root=root))
    assert drawn["C1"]["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 4000, 1000]


@pytest.mark.parametrize("w, drawn_alike", [(10, "5 and 10"), (4, "2, 4 and 8"), (12, "6 and 12")])
def test_a_cell_that_refuses_one_value_and_ignores_the_other_is_refused(draw, package, w,
                                                                        drawn_alike):
    root = package(lambda m: m["carrier_devices"].update(fixed={
        "pcell": {"library": "TestDevices", "cell": "Fixed"}, "terminals": {},
        "params": {"w": {"unit": "um", "default": 4}}}))
    refused = refusal(draw, entry("C1", "fixed", w=w), root=root, kind="param_ignored")
    assert "shapes for w %s um. In" % drawn_alike in str(refused)


def test_an_ignored_count_is_refused_too(draw, package):
    root = package(lambda m: m["carrier_devices"].update(capped={
        "pcell": {"library": "TestDevices", "cell": "Capped"}, "terminals": {},
        "params": {"w": {"unit": "um", "default": 4}, "l": {"unit": "count", "default": 1}}}))
    assert 'shapes for l 1, 2 and 3.' in str(
        refusal(draw, entry("C1", "capped"), root=root, kind="param_ignored"))


def test_a_parameter_the_entry_leaves_out_takes_the_rows_default(draw):
    drawn = by_id(draw(entry("C1", "plate", w=10)))["C1"]
    assert drawn["params"] == {"w": 10, "l": 4}
    assert drawn["layers"]["Body.drawing"]["box_dbu"] == [0, 0, 10000, 4000]


def test_an_entry_is_drawn_the_same_alone_and_after_another(draw):
    alone = by_id(draw(entry("C2", "strip", w=3, l=8), name="a.gds"))
    after = by_id(draw(entry("C1", "plate"), entry("C2", "strip", w=3, l=8), name="b.gds"))
    assert after["C2"] == alone["C2"]


def test_the_extent_and_the_centre_leave_texts_out(draw):
    plate = by_id(draw(entry("C1", "plate", w=10, l=5)))["C1"]
    assert plate["extent_dbu"] == [-600, -600, 10600, 5600]
    assert plate["centre_dbu"] == [5000, 2500]
    assert set(plate["layers"]) == {"Body.drawing", "Ma.drawing", "Ma.pin", "Mb.drawing", "Mb.pin"}


def test_a_centre_off_the_grid_goes_down_also_below_zero(draw):
    # From -4005 to 0 the middle is -2002.5.
    strip = by_id(draw(entry("R1", "strip", w=4, l=4)))["R1"]
    assert strip["extent_dbu"] == [-4005, -200, 0, 4200]
    assert strip["centre_dbu"] == [-2005, 2000]


def test_a_layer_the_sheet_does_not_name_is_listed_by_its_numbers(draw):
    device = by_id(draw(entry("X1", "fickle", w=9)))["X1"]
    assert device["layers"]["99/0"]["box_dbu"] == [0, 0, 3000, 1000]
    assert device["extent_dbu"] == [0, 0, 3000, 1000]


def test_two_terminals_on_one_metal_are_two_shapes(draw):
    terminals = by_id(draw(entry("R1", "strip", w=4, l=4)))["R1"]["terminals"]
    assert {name: t["layer"] for name, t in terminals.items()} == {"P": "Ma", "N": "Ma"}
    boxes = {name: region(t["polygons_dbu"]).bbox() for name, t in terminals.items()}
    assert boxes == {"P": db.Box(-4005, -200, 0, 200), "N": db.Box(-4005, 3800, 0, 4200)}


def test_the_record_states_the_unit_the_grid_and_the_library(draw, package):
    record = draw(entry("C1", "plate"))
    assert (record["dbu_um"], record["grid_dbu"]) == (0.001, 5)
    assert record["cell_library"] == str((FIXTURE / LIBRARY["module"]).resolve())
    other = draw(entry("C1", "plate"), name="b.gds",
                 root=package(lambda m: m.update(manufacturing_grid_um=0.01)))
    assert other["grid_dbu"] == 10
    assert other["geometry_sha256"] == record["geometry_sha256"]


@pytest.mark.parametrize("grid", [0.0015, 0, -0.005])
def test_a_grid_that_is_not_whole_database_units_is_refused(draw, package, grid):
    root = package(lambda m: m.update(manufacturing_grid_um=grid))
    assert str(refusal(draw, entry("C1", "plate"), root=root, kind="grid")) == (
        "The manufacturing grid %g um is not a whole number of database units (0.001 um)." % grid)


@pytest.mark.parametrize("key", ["manufacturing_grid_um", "dbu_um"])
def test_a_package_that_states_no_grid_or_no_unit_is_refused(draw, package, key):
    root = package(lambda m: m.pop(key))
    assert str(refusal(draw, entry("C1", "plate"), root=root, kind="grid")) == (
        "The carrier package does not state %s." % key)


@pytest.mark.parametrize("edit", [
    lambda m: m["layer_properties"].pop("lyt"),
    lambda m: m.pop("layer_properties"),
    lambda m: m["layer_properties"].update(lyp="libs.tech/none.lyp"),
], ids=["no-lyt", "no-layer-properties", "names-no-file"])
def test_a_layer_file_the_package_does_not_give_is_the_package_s_fault(draw, package, edit):
    refused = refusal(draw, entry("C1", "plate"), root=package(edit), kind="package_file")
    assert (refused.fault, refused.entry) == ("package", None)
    assert "layer_properties.ly" in str(refused)


def test_a_whole_count_written_with_a_point_is_a_count(draw, package):
    root = package(lambda m: m["carrier_devices"].update(capped={
        "pcell": {"library": "TestDevices", "cell": "Capped"}, "terminals": {},
        "params": {"w": {"unit": "um", "default": 4}, "l": {"unit": "count", "default": 1}}}))
    assert 'shapes for l 1, 2 and 3.' in str(
        refusal(draw, entry("C1", "capped", l=2.0), root=root, kind="param_ignored"))


HOLE = [(3001, 2000), (2503, 11001), (9003, 17003), (17000, 9002)]


@pytest.mark.parametrize("turns", [1, 2])
def test_a_polygon_with_a_hole_comes_as_pieces_of_exactly_its_area(draw, turns):
    coil = by_id(draw(entry("L1", "coil", turns=turns)))["L1"]["layers"]["Mb.drawing"]
    ring = db.Polygon(db.Box(0, 0, 20000, 20000))
    ring.insert_hole([db.Point(*p) for p in HOLE])
    whole, area = db.Region(ring), ring.area2()
    if turns == 2:
        whole.insert(db.Box(8000, 8000, 12000, 12000))
        area += 2 * 4000 * 4000
    pieces = region(coil["polygons_dbu"])
    assert (pieces ^ whole).is_empty()
    assert sum(p.area2() for p in pieces.each()) == area
    corners = {(p.x, p.y) for q in whole.each() for e in q.each_edge() for p in (e.p1, e.p2)}
    assert {tuple(p) for polygon in coil["polygons_dbu"] for p in polygon} == corners
    assert coil["box_dbu"] == [0, 0, 20000, 20000]


def test_the_way_a_hole_is_cut_does_not_move_a_hash(draw, monkeypatch, tmp_path):
    plain = draw(entry("L1", "coil"), name="a.gds")
    source = Path(carrier_devices.__file__).read_text(encoding="utf-8")
    assert source.count("polygon.delaunay().each()") == 1
    other = tmp_path / "other_cut.py"
    other.write_text(source.replace("polygon.delaunay().each()", "polygon.decompose_convex()")
                     .replace("piece.each_point_hull()", "getattr(piece, 'each_point_hull', "
                              "lambda: piece.each_point())()"), encoding="utf-8")
    plugin = Path(carrier_devices.__file__).parent
    shutil.copy(plugin / "layer_map.py", tmp_path)
    shutil.copytree(plugin / "vendor", tmp_path / "vendor",
                    ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(carrier_devices, "__file__", str(other))
    turned = draw(entry("L1", "coil"), name="b.gds")
    first, second = (by_id(r)["L1"]["layers"]["Mb.drawing"] for r in (plain, turned))
    assert first["polygons_dbu"] != second["polygons_dbu"]
    assert first["sha256"] == second["sha256"]
    assert plain["geometry_sha256"] == turned["geometry_sha256"]


@pytest.mark.parametrize("wanted", [
    entry("C1", "plate", w=10, l=5), entry("R1", "strip"), entry("L1", "coil", turns=2)])
def test_the_metal_is_its_terminals_and_a_rest_that_leaves_them_free(draw, wanted):
    device = draw(wanted)["devices"][0]
    for name in {t["layer"] for t in device["terminals"].values()}:
        metal = region(device["layers"][name + ".drawing"]["polygons_dbu"])
        pins = db.Region()
        for terminal in device["terminals"].values():
            if terminal["layer"] == name:
                pins += region(terminal["polygons_dbu"])
        assert (pins - metal).is_empty()
        rest = metal - pins
        assert (rest & pins).is_empty()
        assert ((rest + pins).merged() ^ metal).is_empty()


def test_the_hash_follows_the_geometry_only(draw, package):
    def digest(name, *entries, **options):
        return draw(*entries, name=name, **options)["geometry_sha256"]

    first = digest("a.gds", entry("L1", "coil"), entry("C1", "plate"))
    assert digest("b.gds", entry("C1", "plate"), entry("L1", "coil")) == first
    assert digest("c.gds", entry("L1", "coil"), entry("C1", "plate"), root=package.root) == first
    assert digest("d.gds", entry("L1", "coil"), entry("C1", "plate", w=5)) != first
    # Equal boxes on every layer, other turns.
    assert digest("e.gds", entry("L1", "coil", turns=2), entry("C1", "plate")) != first


def test_the_layout_holds_one_cell_for_each_different_request(draw):
    record = draw(entry("C1", "plate", w=5), entry("C2", "plate", w=5.0),
                  entry("C3", "plate", w=6), entry("R1", "strip"), entry("X1", "fickle"))
    cells = [device["cell"] for device in record["devices"]]
    assert cells[0] == cells[1] and len(set(cells)) == 4
    layout = db.Layout()
    layout.read(str(draw.out / "cells.gds"))
    assert layout.dbu == record["dbu_um"]
    assert sorted(c.name for c in layout.each_cell()) == sorted(set(cells))
    for device in record["devices"]:
        cell = layout.cell(device["cell"])
        for name, layer in device["layers"].items():
            shapes = db.Region(cell.begin_shapes_rec(layout.layer(*PAIRS[name])))
            assert (shapes ^ region(layer["polygons_dbu"])).is_empty(), (device["id"], name)


def test_the_layout_states_no_time_so_the_same_request_is_the_same_bytes(draw):
    draw(entry("C1", "plate"))
    data = (draw.out / "cells.gds").read_bytes()
    # HEADER is 6 bytes; BGNLIB then holds 12 two-byte numbers, two times.
    assert data[6:10] == b"\x00\x1c\x01\x02"
    assert data[10:34] == bytes(24)


def test_no_entry_starts_no_process(draw, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("a process was started"))
    record = draw()
    assert record["devices"] == []
    assert list(draw.out.iterdir()) == []


@pytest.mark.parametrize("bad, kind, text", [
    (entry("X1", "fickle", w=1), "cell_empty",
     'the cell "Fickle" draws nothing for w 1 um.'),
    (entry("X1", "fickle", w=2), "cell_failed",
     'the cell "Fickle" stopped with an error for w 2 um. The cell '
                                 'library says: ValueError: not this size in PCellDeclaration.produce'),
    (entry("X1", "fickle", w=3), "cell_empty",
     'the cell "Fickle" draws nothing for w 3 um.'),
    (entry("X1", "fickle", w=4), "no_pin",
     'the cell "Fickle" draws no pin for the terminal "A". '
                                 'No shape on Ma.pin holds the text "A".'),
    (entry("X1", "fickle", w=6), "cell_failed",
     'the cell "Fickle" stopped with an error for w 6 um. The cell '
                                 'library says: ValueError: late failure in PCellDeclaration.produce'),
    (entry("X1", "fickle", w=7), "cell_failed",
     'the cell "Fickle" stopped with an error for w 7 um. The cell '
                                 'library says: ValueError: late failure'),
    (entry("X1", "fickle", w=8), "cell_failed",
     'the cell "Fickle" stopped with an error for w 8 um. The cell '
                                 'library says: late failure'),
    (entry("X1", "plate", depth=3), "unknown_param",
     'the device "plate" has no parameter "depth". It has: l, w.'),
    (entry("X1", "nosuch"), "unknown_device",
     'the carrier package has no device "nosuch". '
                            'It has: coil, fickle, plate, strip.'),
    (entry("X1", "coil", turns=1.5), "not_whole",
     '"turns" must be a whole number, but is 1.5.'),
    (entry("X1", "plate", w=float("nan")), "not_a_number",
     '"w" must be a number, but is nan.'),
    (entry("X1", "plate", w=True), "not_a_number",
     '"w" must be a number, but is True.'),
    (entry("X1", "plate", w="5"), "not_a_number",
     '"w" must be a number, but is 5.'),
])
def test_an_entry_that_cannot_be_drawn_is_named_and_nothing_is_given(draw, bad, kind, text):
    refused = refusal(draw, entry("C1", "plate"), bad, kind=kind)
    assert refused.entry == "X1"
    assert str(refused) == 'Entry "X1": ' + text


def test_one_shape_with_the_names_of_two_terminals_is_refused(draw, package):
    root = package(lambda m: m["carrier_devices"]["fickle"]["terminals"].update(B={"layer": "Ma"}))
    assert str(refusal(draw, entry("X1", "fickle", w=5), root=root,
                       kind="shared_pin")) == (
        'Entry "X1": the cell "Fickle" draws one shape on Ma.pin for two terminals, "A" and "B".')


def _plate(**pcell):
    return lambda manifest: manifest["carrier_devices"]["plate"]["pcell"].update(pcell)


@pytest.mark.parametrize("edit, kind, text", [
    (_plate(fixed={"depth": 1}), "param_not_in_cell",
     'The carrier package gives the device "plate" the parameter '
                                 '"depth", which its cell "Plate" does not have.'),
    (lambda m: m["carrier_devices"]["plate"]["params"].update(depth={"unit": "um", "default": 1}),
     "param_not_in_cell",
     'The carrier package gives the device "plate" the parameter "depth", which its cell "Plate" '
     'does not have.'),
    (_plate(fixed={"w": "3u"}), "fixed_and_settable",
     'The carrier package both fixes "w" for the device "plate" and '
                                'lets an entry set it.'),
    (_plate(cell="Nosuch"), "no_cell",
     'The carrier package names the cell "Nosuch" for the device "plate", '
                            'and its library "TestDevices" has no such cell.'),
    (_plate(library="Nosuch"), "library_not_registered",
     'The cell library LIBRARY was loaded, but it did not register the '
                               'library "Nosuch" that the device "plate" names.'),
    (lambda m: m["carrier_devices"]["plate"]["terminals"]["TOP"].update(layer="Body"),
     "no_pin_layer",
     'The layer sheet SHEET has no layer "Body.pin", which the device "plate" needs for its '
     'terminal "TOP".'),
])
def test_a_row_the_package_does_not_answer_is_refused(draw, package, edit, kind, text):
    root = package(edit)
    refused = refusal(draw, entry("C1", "plate"), root=root, kind=kind)
    assert refused.entry is None
    assert str(refused) == text.replace("LIBRARY", str(root / LIBRARY["module"])).replace(
        "SHEET", str(root / "layers.lyp"))


@pytest.mark.parametrize("body, says", [
    ("raise RuntimeError('no such licence')\n", "RuntimeError: no such licence"),
    ("import sys\nsys.exit(1)\n", "SystemExit: 1"),
    ("import nosuchmodule\n", "ModuleNotFoundError: No module named 'nosuchmodule'"),
])
def test_a_library_that_fails_to_load_is_refused_with_its_reason(draw, package, body, says):
    module = package.root / LIBRARY["module"]
    module.write_text(body, encoding="utf-8")
    assert str(refusal(draw, entry("C1", "plate"), root=package.root,
                       kind="library_not_loaded")) == (
        "The cell library %s cannot be loaded: %s" % (module, says))


@pytest.mark.parametrize("way", ["import", "link", "named"])
def test_a_library_from_outside_the_package_is_refused(draw, package, tmp_path, way):
    module = package.root / LIBRARY["module"]
    outside = tmp_path / "elsewhere" / "outside_devices"
    outside.parent.mkdir()
    shutil.move(str(module.parent), str(outside))
    library = LIBRARY
    if way == "import":
        module.parent.mkdir()
        module.write_text("import sys\nsys.path.insert(0, %r)\nimport outside_devices\n"
                          % str(outside.parent), encoding="utf-8")
    elif way == "link":
        module.parent.symlink_to(outside)
    else:
        library = dict(LIBRARY, module="../elsewhere/outside_devices/__init__.py")
    assert str(refusal(draw, entry("C1", "plate"), root=package.root, library=library,
                       kind="library_outside")) == (
        "The cell library in use is %s, which is outside the carrier package %s."
        % (outside / "__init__.py", package.root))


def test_a_drawing_process_that_dies_is_refused(draw, package):
    (package.root / LIBRARY["module"]).write_text(
        "import os\nos.write(2, b'out of paper\\n')\nos._exit(7)\n", encoding="utf-8")
    refused = refusal(draw, entry("C1", "plate"), root=package.root, kind="process_died")
    assert str(refused) == (
        "The carrier devices could not be drawn: the drawing process ended with exit code 7.")


def test_a_drawing_process_that_hangs_is_refused(draw, package, monkeypatch):
    monkeypatch.setattr(carrier_devices, "TIMEOUT_S", 1)
    (package.root / LIBRARY["module"]).write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
    assert str(refusal(draw, entry("C1", "plate"), root=package.root,
                       kind="process_hung")) == (
        "The carrier devices could not be drawn: the drawing process did not end within 1 s.")


def test_the_callers_klayout_folders_do_not_reach_the_cells(draw, package, monkeypatch, tmp_path):
    seen = tmp_path / "seen.json"
    module = package.root / LIBRARY["module"]
    module.write_text("import json, os\nopen(%r, 'w').write(json.dumps(dict(os.environ)))\n"
                      % str(seen) + module.read_text(encoding="utf-8"), encoding="utf-8")
    for name in ("KLAYOUT_PATH", "KLAYOUT_HOME", "KLAYOUT_LYP_FILE"):
        monkeypatch.setenv(name, "/somewhere")
    draw(entry("C1", "plate"), root=package.root)
    env = json.loads(seen.read_text(encoding="utf-8"))
    assert "KLAYOUT_PATH" not in env and "KLAYOUT_LYP_FILE" not in env
    assert env["KLAYOUT_HOME"] != "/somewhere"


def test_the_callers_python_folders_do_not_reach_the_cells(draw, package, monkeypatch, tmp_path):
    # An incomplete package is refused, not completed from another tree.
    other = tmp_path / "other"
    shutil.move(package.root / "python/helpers", other)
    monkeypatch.setenv("PYTHONPATH", str(other))
    refused = refusal(draw, entry("C1", "plate"), root=package.root, kind="library_not_loaded")
    assert "device_units" in str(refused)


def test_the_callers_python_settings_do_not_stop_the_drawing(draw, monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "/nowhere")
    monkeypatch.setenv("PYTHONSAFEPATH", "1")
    assert by_id(draw(entry("C1", "plate", w=10, l=5)))["C1"]


def test_no_device_of_a_pdk_is_named_in_the_code():
    source = Path(carrier_devices.__file__).read_text(encoding="utf-8").lower()
    assert "device_cells" in source
    for word in ("cmim", "tfr", "inductor", "intm4tm2", "metal"):
        assert re.search(word, source) is None, word


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_the_record_placed_by_its_rule_is_the_cell_placed(draw, angle):
    strip = draw(entry("R1", "strip", w=4, l=4))["devices"][0]
    layout = db.Layout()
    layout.read(str(draw.out / "cells.gds"))
    at = (123455, -40000)
    top = layout.create_cell("PLACED")
    top.insert(db.CellInstArray(layout.cell(strip["cell"]).cell_index(),
                                carrier_devices.placement(strip["centre_dbu"], at, angle)))
    drawn = db.Region(top.begin_shapes_rec(layout.layer(*PAIRS["Ma.drawing"])))

    def by_hand(x, y):
        x, y = x - strip["centre_dbu"][0], y - strip["centre_dbu"][1]
        for _ in range(angle // 90):
            x, y = -y, x
        return x + at[0], y + at[1]

    expected = region([[by_hand(*p) for p in polygon]
                       for polygon in strip["layers"]["Ma.drawing"]["polygons_dbu"]])
    assert not drawn.is_empty() and (drawn ^ expected).is_empty()
    assert all(v % 5 == 0 for p in drawn.each() for q in p.each_point_hull() for v in (q.x, q.y))


def composed(draw, *entries):
    """The devices placed in a layout that already holds a carrier, as it is
    read back from its file; and the record."""
    record = draw(*(e[0] for e in entries))
    for device, (_, at, rotation) in zip(record["devices"], entries):
        device["placement"] = {"at": at, "rotation": rotation}
    layout = db.Layout()
    layout.dbu = record["dbu_um"]
    layout.layer(77, 0)  # so that the two files number their layers differently
    top = layout.create_cell("CARRIER")
    top.shapes(layout.layer(*PAIRS["Ma.drawing"])).insert(db.Box(-9000, -9000, -8000, -8000))
    cells = db.Layout()
    cells.read(str(draw.out / "cells.gds"))
    carrier_devices.place_cells(top, cells, [
        (device["id"], device["cell"], carrier_devices.placement(
            device["centre_dbu"], [round(v / layout.dbu) for v in device["placement"]["at"]],
            device["placement"]["rotation"])) for device in record["devices"]])
    path = draw.out / "carrier.gds"
    layout.write(str(path))
    read = db.Layout()
    read.read(str(path))
    return read, record


def test_a_placed_cell_is_the_drawn_cell(draw):
    carrier, record = composed(draw, (entry("C1", "plate", w=10, l=5), [100, 50], 90),
                               (entry("X1", "fickle", w=9), [300, 50], 0))
    alone = db.Layout()
    alone.read(str(draw.out / "cells.gds"))
    for device in record["devices"]:
        drawn, placed = alone.cell(device["cell"]), carrier.cell(device["cell"])
        pairs = {(i.layer, i.datatype) for l in (alone, carrier) for i in l.layer_infos()}
        for pair in pairs:
            first, second = (db.Region(cell.begin_shapes_rec(cell.layout().layer(*pair)))
                             for cell in (drawn, placed))
            assert (first ^ second).is_empty(), (device["id"], pair)
        texts = [sorted((t.string, t.x, t.y) for i in cell.layout().layer_indexes()
                        for t in db.Texts(cell.begin_shapes_rec(i)).each())
                 for cell in (drawn, placed)]
        assert texts[0] == texts[1] != []


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_the_record_and_its_placement_give_what_the_carrier_holds(draw, rotation):
    # The strip's centre is below zero and off the grid.
    carrier, record = composed(draw, (entry("R1", "strip", w=4, l=9), [100.005, -20], rotation),
                               (entry("C1", "plate", w=10, l=5), [200, 0.025], rotation))
    expected = {}
    for device in record["devices"]:
        at = [round(value / record["dbu_um"]) for value in device["placement"]["at"]]
        turn = carrier_devices.placement(device["centre_dbu"], at, rotation)
        for name, layer in device["layers"].items():
            expected[name] = expected.get(name, db.Region()) + region(
                layer["polygons_dbu"]).transformed(turn)
    top = carrier.top_cell()
    for name, shapes in expected.items():
        held = db.Region(top.begin_shapes_rec(carrier.layer(*PAIRS[name])))
        if name == "Ma.drawing":
            held -= db.Region(db.Box(-9000, -9000, -8000, -8000))
        assert (held ^ shapes).is_empty(), name


def test_equal_devices_share_one_cell_on_the_carrier(draw):
    carrier, record = composed(draw, (entry("C1", "plate"), [100, 0], 0),
                               (entry("C2", "plate"), [200, 0], 180))
    assert sorted(cell.name for cell in carrier.each_cell()) == sorted(
        ["CARRIER", record["devices"][0]["cell"]])
    assert carrier.top_cell().child_instances() == 2


def test_two_drawings_of_one_request_are_the_same_bytes(draw):
    """A GDS time has whole seconds, so the drawings are more than one apart."""
    entries = entry("C1", "plate", w=10, l=5), entry("X1", "fickle", w=9)
    draw(*entries)
    first = (draw.out / "cells.gds").read_bytes()
    time.sleep(1.1)
    draw(*entries, name="again.gds")
    assert (draw.out / "again.gds").read_bytes() == first
    draw(entry("C1", "plate", w=11, l=5), entries[1], name="other.gds")
    assert (draw.out / "other.gds").read_bytes() != first


def test_the_record_is_plain_json(draw):
    record = draw(entry("C1", "plate"))
    assert len(record["devices"]) == 1
    assert json.loads(json.dumps(record, allow_nan=False)) == record


def started(tmp_path, entries, root=FIXTURE):
    """The script as another tool starts it: exit code, answer, and the layout's path."""
    request, answer, gds = (tmp_path / name for name in ("request.json", "answer.json", "c.gds"))
    request.write_text(json.dumps({"package_root": str(root), "library": LIBRARY,
                                   "entries": entries}), encoding="utf-8")
    ran = subprocess.run([sys.executable, carrier_devices.__file__, str(request),
                          "--gds", str(gds), "--record", str(answer)],
                         cwd=tmp_path, capture_output=True, text=True)
    assert ran.stdout == ""
    return ran, json.loads(answer.read_text(encoding="utf-8")), gds


def test_the_script_answers_as_the_function_does(tmp_path, draw):
    entries = [entry("C1", "plate", w=10, l=5), entry("L1", "coil")]
    ran, answer, gds = started(tmp_path, entries)
    assert (ran.returncode, ran.stderr) == (0, "")
    assert answer == dict(draw(*entries), error=None)
    assert gds.read_bytes() == (draw.out / "cells.gds").read_bytes()


def test_the_script_states_a_refusal_in_its_answer(tmp_path):
    ran, answer, gds = started(tmp_path, [entry("C1", "plate"), entry("X1", "fickle", w=1)])
    text = 'Entry "X1": the cell "Fickle" draws nothing for w 1 um.'
    assert (ran.returncode, ran.stderr) == (1, text + "\n")
    assert answer == {"devices": [], "error": {"kind": "cell_empty", "fault": "entry",
                                               "entry": "X1", "message": text, "log": ""}}
    assert not gds.exists()


def test_the_script_hands_over_what_a_dead_process_had_printed(tmp_path, package):
    (package.root / LIBRARY["module"]).write_text(
        "import os\nos.write(2, b'out of paper\\n')\nos._exit(7)\n", encoding="utf-8")
    # While the library loads, what it prints is kept for the refusal of a
    # load that fails, so a process that dies there leaves it in that file.
    _, answer, _ = started(tmp_path, [entry("C1", "plate")], package.root)
    assert (answer["error"]["kind"], answer["error"]["fault"]) == ("process_died", "process")
    assert answer["error"]["log"] == "out of paper\n"
