# SPDX-License-Identifier: GPL-3.0-or-later
"""The drawn devices of a carrier in the exported layout.

The devices are drawn from tests/fixtures/device_package, the record is given
the keys packaging-flow device-geometry adds, and the worker runs in process on
the routed_t03 fixture, without its pads, whose cells need the interposer PDK.
What the export refuses, it refuses with no file left.
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

db = pytest.importorskip("klayout.db")
yaml = pytest.importorskip("yaml")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
for folder in (PLUGIN_ROOT, PLUGIN_ROOT.parent):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import hyp_to_gds as h  # noqa: E402
from chiplet_export import carrier_devices  # noqa: E402
from chiplet_export.pipeline.orchestrator import ExportOptions, build_cli_args  # noqa: E402

from .carrier_design import add_carrier_devices  # noqa: E402
from .routed_t03_stage import CHIPLET, stage  # noqa: E402
from .test_routed_export import _board, _cli, _routed_argv, no_kicad  # noqa: E402,F401
from .test_seal_ring import fake_ring  # noqa: E402,F401

LYP = str(Path(__file__).parent / "fixtures" / "intm4tm2_reference.lyp")
PACKAGE = Path(__file__).parent / "fixtures" / "device_package"
LIBRARY = {"module": "python/test_devices/__init__.py", "path": ["python/helpers"]}
MANIFEST = "libs.tech/adk/technology.json"
AGAIN = "Run packaging-flow device-geometry again with --cells-out"

#: Two devices of one kind with one value, one of another value, one turned.
DEVICES = [("C1", "plate", {"w": 10, "l": 5}, [600, 200], None),
           ("C2", "plate", {"w": 10, "l": 5}, [700, 200], 180),
           ("C3", "plate", {"w": 12, "l": 5}, [800, 200], 90),
           ("R1", "strip", {"w": 4, "l": 9}, [900, 200], 270)]


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def region(polygons):
    return db.Region([db.Polygon([db.Point(*p) for p in polygon]) for polygon in polygons])


class Case:
    """A design with devices, their record and cells, and the export of them."""

    def __init__(self, tmp_path, package, devices, drawn_from=PACKAGE, library=LIBRARY):
        self.folder, self.package = tmp_path, package
        self.cells, self.record = tmp_path / "cells.gds", tmp_path / "devices.json"
        self.design, self.layout = tmp_path / "design.chiplet", tmp_path / "layout"
        self.layout.mkdir()
        drawn = carrier_devices.device_cells(
            drawn_from, [{"id": d[0], "device": d[1], "params": d[2]} for d in devices],
            self.cells, library=library)
        for device, (_, _, _, at, rotation) in zip(drawn["devices"], devices):
            device["placement"] = {"at": at, "rotation": rotation}
        self.data = dict(
            drawn, format="packaging_flow.device_geometry", version=1, error=None,
            cells_sha256=sha256(self.cells) if devices else None,
            package_manifest_sha256=sha256(package / MANIFEST),
            # A run's record names no folder and no source: they are null.
            file="design.chiplet", source_sha256=None, package=None, cell_library=None)
        design = yaml.safe_load(CHIPLET.read_text())
        self.design_data = design
        self.placed = {}
        for ident, device, params, at, rotation in devices:
            self.placed[ident] = {
                "id": ident, "device": device, "params": dict(params),
                "position": {"x": at[0], "y": at[1], "z": 0.0}, "rotation": {"z": rotation or 0}}
        if devices:
            add_carrier_devices(design, list(self.placed.values()))

    def device(self, ident):
        return next(d for d in self.data["devices"] if d["id"] == ident)

    def run(self, given=True, edit=None, **options):
        self.record.write_text(self.data if isinstance(self.data, str) else json.dumps(self.data))
        self.design.write_text(yaml.safe_dump(self.design_data, sort_keys=False))
        target = self.folder / "out.chiplet"
        dies = dict(self.design_data, components=[
            c for c in self.design_data["components"] if c.get("type") != "carrier_macro"])
        target.write_text(yaml.safe_dump(dies, sort_keys=False))
        if given:
            options.update(carrier_devices_json=str(self.record), carrier_cells_gds=str(self.cells))
        ok = h.convert_hyp_to_gds(
            "", str(self.layout / "carrier.gds"), LYP,
            routed_geometry_path=str(stage(self.folder, edit)),
            chiplet_file_path=str(target), system_chiplet_path=str(self.design),
            die_outline_exempt=["U1", "U2"], **options)
        return ok

    def refused(self, capsys, text, **options):
        capsys.readouterr()
        assert self.run(**options) is False
        said = capsys.readouterr().err
        assert "ERROR: " + text in said.splitlines(), said
        assert list(self.layout.iterdir()) == []

    def read(self, name="carrier.gds"):
        layout = db.Layout()
        layout.read(str(self.layout / name))
        return layout


@pytest.fixture
def case(tmp_path, attach_frame_pdk):
    return lambda devices=DEVICES: Case(tmp_path, attach_frame_pdk, devices)


def held(layout, cell_name, pair, top="INTERPOSER"):
    """What the instances of ``cell_name`` alone show on ``pair``."""
    found = db.Region()
    index = layout.find_layer(*pair)
    for inst in layout.cell(top).each_inst():
        if inst.cell.name == cell_name and index is not None:
            found += db.Region(inst.cell.begin_shapes_rec(index)).transformed(inst.trans)
    return found


def test_each_device_lies_in_the_layout_as_it_was_drawn(case, capsys):
    made = case()
    assert made.run(), capsys.readouterr().err
    said = capsys.readouterr().out.splitlines()
    assert "Devices on the carrier: 4 placed (C1, C2, C3, R1)" in said
    assert ("  The exported .chiplet file lists the dies and pads, but not these devices. %s lists "
            "them."
            % made.design) in said
    assert "carrier_macro" not in (made.folder / "out.chiplet").read_text()
    layout, drawn = made.read(), db.Layout()
    drawn.read(str(made.cells))
    top = layout.top_cell().name
    expected = {}
    for device in made.data["devices"]:
        turn = carrier_devices.placement(
            device["centre_dbu"], [round(v * 1000) for v in device["placement"]["at"]],
            device["placement"]["rotation"] or 0)
        for info in drawn.layer_infos():
            shapes = db.Region(drawn.cell(device["cell"]).begin_shapes_rec(
                drawn.layer(info))).transformed(turn)
            key = device["cell"], (info.layer, info.datatype)
            expected[key] = expected.get(key, db.Region()) + shapes
    assert any(not shapes.is_empty() for shapes in expected.values())
    for (cell, pair), shapes in expected.items():
        assert (held(layout, cell, pair, top) ^ shapes).is_empty(), (cell, pair)
    for cell in {device["cell"] for device in made.data["devices"]}:
        texts = [sorted((t.string, t.x, t.y) for i in l.layer_indexes()
                        for t in db.Texts(l.cell(cell).begin_shapes_rec(i)).each())
                 for l in (drawn, layout)]
        assert texts[0] == texts[1] != []


def test_a_cell_name_a_die_uses_too_changes_neither(case, capsys, monkeypatch):
    """The complete layout reads the dies beside the devices."""
    made = case()
    name = made.device("C1")["cell"]
    layouts = []
    imported = h.GDSGenerator.add_device

    def with_the_name(self, device, *args, **kwargs):
        path = Path(kwargs.get("gds_path") or device.gds_file)
        if not path.is_absolute():
            path = made.folder / "run/a/b/c/pnr" / path
        if path.is_file() and path not in layouts:
            die = db.Layout()
            die.read(str(path))
            other = die.create_cell(name)
            other.shapes(die.layer(30, 0)).insert(db.Box(0, 0, 777, 777))
            die.top_cells()[0].insert(db.CellInstArray(other.cell_index(), db.Trans()))
            die.write(str(path))
            layouts.append(path)
        return imported(self, device, *args, **kwargs)

    monkeypatch.setattr(h.GDSGenerator, "add_device", with_the_name)
    assert made.run(with_chiplets=True,
                    complete_output_path=str(made.layout / "complete.gds")), capsys.readouterr().err
    assert layouts, "no die was changed"
    alone, complete = made.read(), made.read("complete.gds")
    top = alone.top_cell().name
    for pair in ((10, 0), (20, 0), (30, 0)):
        assert (held(alone, name, pair, top) ^ held(complete, name, pair, top)).is_empty()
    # A flipped die is flattened, so its box is found by its size.
    boxes = [cell.name for cell in complete.each_cell()
             for shape in cell.shapes(complete.layer(30, 0)).each()
             if (shape.bbox().width(), shape.bbox().height()) == (777, 777)]
    assert boxes and name not in boxes


def test_the_export_leaves_a_device_that_it_would_change_in_its_own_metal(case, capsys):
    """A notch the heal fills in a track, and vertices the snap moves, stay as
    they are in a device; a patch keeps the spacing to it as well."""
    generator = h.GDSGenerator(h.LayerMap(LYP), "TOP", via_rules=h._read_via_rules(None))
    layout = generator.layout
    (pair, rule) = sorted(generator.METAL_SPACE_RULES.items())[-1]
    space = round(generator.via_rules.metal_space[rule] / layout.dbu)

    def notched(cell, x):
        shapes = cell.shapes(cell.layout().layer(*pair))
        for box in (db.Box(x, 0, x + 20001, 20000), db.Box(x, 20000, x + 5000, 20000 + space // 2),
                    db.Box(x, 20000 + space // 2, x + 20001, 60000)):
            shapes.insert(box)

    def metal(cell):
        return db.Region(cell.begin_shapes_rec(cell.layout().layer(*pair)))

    notched(generator.top_cell, 0)
    # A second track, whose notch opens beside the device.
    notched(generator.top_cell, 200000 - 20001 - space // 2)
    cells = db.Layout()
    device = cells.create_cell("DEVICE")
    notched(device, 0)
    before = metal(device)
    generator.add_carrier_devices(h._carrier_record.Drawing(cells, [
        ("L1", "DEVICE", db.Trans(200000, 0))], {"L1": {}}))
    generator._snap_layout_to_grid()
    generator._heal_notches()
    assert (before ^ metal(layout.cell("DEVICE"))).is_empty()
    heal = layout.cell("TOP_NOTCH_HEAL")
    assert heal is not None, "the heal closed no notch, so this shows nothing"
    near = db.Region(before.bbox().moved(200000, 0)).sized(space)
    assert (metal(heal) & near).is_empty()


def test_the_seal_ring_check_sees_a_device(case, capsys, fake_ring):
    made = case()
    drawn = db.Layout()
    drawn.read(str(made.cells))
    metal = drawn.layer(*sorted(h.GDSGenerator.METAL_SPACE_RULES)[-1])
    drawn.cell(made.device("C1")["cell"]).shapes(metal).insert(
        db.Box(*made.device("C1")["extent_dbu"]))
    drawn.write(str(made.cells))
    made.data["cells_sha256"] = sha256(made.cells)
    move(made, "C1", 20, 200)
    made.refused(capsys, "seal ring refused: fabricated geometry crowds the seal ring",
                 seal_ring=True)
    move(made, "C1", 600, 200)
    assert made.run(seal_ring=True), capsys.readouterr().err


@pytest.mark.parametrize("change, says", [
    (lambda c: c.data.update(format="other"),
     "{r} is not a device-geometry record this export can read: its format is not "
     "packaging_flow.device_geometry."),
    (lambda c: c.data.update(version=2),
     "{r} is not a device-geometry record this export can read: it has version 2, and this "
     "export reads version 1."),
    (lambda c: c.data.pop("package_manifest_sha256"),
     "{r} is not a device-geometry record this export can read: it has no "
     "package_manifest_sha256."),
    (lambda c: c.device("C1").pop("centre_dbu"),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "centre_dbu."),
    (lambda c: c.device("C1")["placement"].update(rotation=45),
     "{r} is not a device-geometry record this export can read: the device C1 is turned by 45 "
     "degrees; only 0, 90, 180 and 270 are possible."),
    (lambda c: c.device("C1").update(cell="other"),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "cell."),
    (lambda c: c.device("C1").update(cell=c.device("R1")["cell"]),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "cell."),
    (lambda c: c.device("C1").update(cell=None),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "cell."),
    (lambda c: c.device("C1").update(centre_dbu=[10**20, 0]),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "centre_dbu."),
    (lambda c: move(c, "C1", 10**400, 0),
     "{r} is not a device-geometry record this export can read: the device C1 has no usable "
     "placement."),
    (lambda c: c.data.update(dbu_um=0.005),
     "{r} is not a device-geometry record this export can read: its database unit is 0.005 um, "
     "the carrier's 0.001 um."),
    (lambda c: c.data.update(cells_sha256=None), "{r} holds no drawn cells. " + AGAIN + "."),
    (lambda c: c.data.update(error={"message": "The cell failed."}, devices=[]),
     "{r} holds an error, not drawn devices: The cell failed. Correct it, then run "
     "packaging-flow device-geometry again with --cells-out."),
    (lambda c: c.cells.write_bytes(c.cells.read_bytes() + b"\0"),
     "{g} is not the file that was written together with {r}. " + AGAIN
     + ", and give the export both files of that run."),
    (lambda c: c.data.update(package_manifest_sha256="0" * 64),
     "{r} was drawn with another carrier package, or another version of it, than the one this "
     "export uses ({p}). " + AGAIN + "."),
    (lambda c: c.data["devices"].pop(0), "{o} C1 is only in the .chiplet file. {a}"),
    (lambda c: c.design_data["components"].remove(c.placed["R1"]),
     "{o} R1 is only in the record. {a}"),
    (lambda c: c.placed["C1"].update(device="strip"), "{o} C1 is another device. {a}"),
    (lambda c: c.placed["C2"]["params"].update(w=11), "{o} C2 has another value of w. {a}"),
    (lambda c: c.placed["C2"]["params"].pop("l"), "{o} C2 has another value of l. {a}"),
    (lambda c: c.placed["C2"]["position"].update(x=700.005), "{o} C2 is at another position. {a}"),
    (lambda c: c.placed["C3"]["rotation"].update(z=270), "{o} C3 is turned differently. {a}"),
    (lambda c: c.placed["C3"].update(rotation=90), "{o} C3 is turned differently. {a}"),
    (lambda c: c.design_data["components"].append(dict(c.placed["C1"])),
     "{d} lists the device C1 more than once. Give each device its own id, then run "
     "packaging-flow device-geometry again with --cells-out."),
    (lambda c: c.placed["C1"].update(position=[600, 200]),
     "The device C1 on the carrier has no position. Give it one (at: x and y) in the .chiplet "
     "file."),
    (lambda c: c.placed["C1"].pop("position"),
     "The device C1 on the carrier has no position. Give it one (at: x and y) in the .chiplet "
     "file."),
])
def test_what_does_not_fit_is_refused_and_leaves_no_file(case, capsys, change, says):
    made = case()
    change(made)
    made.refused(capsys, says.format(
        r=made.record, g=made.cells, d=made.design, p=made.package, a=AGAIN + " on the current file.",
        o="The devices on the carrier in %s are not those in %s:" % (made.design, made.record)))


def test_a_record_that_is_not_json_is_refused(case, capsys):
    made = case()
    made.data = "{"
    made.refused(capsys, "%s is not a device-geometry record this export can read: it is not "
                         "JSON." % made.record)


def move(made, ident, x, y):
    made.device(ident)["placement"]["at"] = [x, y]
    made.placed[ident]["position"].update(x=x, y=y)


def test_a_corner_off_the_grid_is_refused_with_a_position_that_passes(case, capsys):
    made = case()
    move(made, "C1", 600.002, 200.0)
    made.refused(capsys, "The device C1 on the carrier, at 600.002, 200 um, would have corners "
                         "off the manufacturing grid of 0.005 um. The nearest position on the "
                         "grid is 600, 200 um.")
    move(made, "C1", 600, 200)
    assert made.run(), capsys.readouterr().err


def test_a_position_with_float_noise_is_the_one_it_means(case, capsys):
    made = case()
    move(made, "C1", 600.1 + 0.2, 200)
    assert made.data["devices"][0]["placement"]["at"][0] != 600.3
    assert made.run(), capsys.readouterr().err
    noisy = without_times(made)
    move(made, "C1", 600.3, 200)
    assert made.run() and without_times(made) == noisy


def test_a_turned_device_is_judged_by_its_corners(case, capsys):
    """The drawing rounds a centre to the grid. With one that is not on it, a
    position on the grid puts the corners of the device off it, and the turn
    says which way the next position lies."""
    made = case([("R1", "strip", {"w": 4, "l": 9.01}, [900, 200], 90)])
    made.device("R1")["centre_dbu"] = [-2004, 4503]
    made.refused(capsys, "The device R1 on the carrier, at 900, 200 um, would have corners off "
                         "the manufacturing grid of 0.005 um. The nearest position on the grid "
                         "is 900.002, 200.001 um.")
    move(made, "R1", 900.002, 200.001)
    assert made.run(), capsys.readouterr().err
    layout = made.read()
    (placed,) = [inst for inst in layout.top_cell().each_inst()
                 if inst.cell.name == made.device("R1")["cell"]]
    box = placed.bbox()
    assert [v % 5 for v in (box.left, box.bottom, box.right, box.top)] == [0, 0, 0, 0]


def without_times(made):
    """The bytes of the exported layout, but for the time each cell states."""
    options = db.SaveLayoutOptions()
    options.gds2_write_timestamps = False
    path = made.folder / "without_times.gds"
    made.read().write(str(path), options)
    return path.read_bytes()


def test_without_devices_the_layout_is_the_one_from_before(case, capsys):
    made = case([])
    assert made.run(given=False)
    before = without_times(made)
    made.data.update(package_manifest_sha256=None)
    assert made.run()
    assert without_times(made) == before
    assert "Devices on the carrier" not in capsys.readouterr().out


def test_without_the_options_the_export_asks_for_the_drawing(case, capsys):
    made = case()
    made.refused(capsys, "%s has devices on the carrier (C1, C2, C3, R1). Give the export their "
                         "drawing with --carrier-devices and --carrier-cells; packaging-flow "
                         "device-geometry writes both files." % made.design, given=False)


def test_the_worker_is_given_both_files_only_when_asked():
    off = build_cli_args("w.py", "in.hyp", "demo", ExportOptions(output_dir="/out"))
    on = build_cli_args("w.py", "in.hyp", "demo", ExportOptions(
        output_dir="/out", carrier_devices_json="/r.json", carrier_cells_gds="/c.gds"))
    assert on == off + ["--carrier-devices", "/r.json", "--carrier-cells", "/c.gds"]


@pytest.mark.parametrize("flag", ["--carrier-devices", "--carrier-cells"])
def test_one_option_without_the_other_is_a_usage_error(tmp_path, no_kicad, capsys, flag):
    with pytest.raises(SystemExit) as stopped:
        _cli().main(_routed_argv(tmp_path, extra=(flag, "x")))
    assert stopped.value.code == 2
    assert ("--carrier-devices and --carrier-cells are given together or not at all"
            in capsys.readouterr().err)


def test_the_options_belong_to_the_routed_path(tmp_path, no_kicad, capsys):
    with pytest.raises(SystemExit) as stopped:
        _cli().main(["--board", str(_board(tmp_path)), "--output-dir", str(tmp_path / "out"),
                     "--carrier-devices", "r", "--carrier-cells", "c"])
    assert stopped.value.code == 2
    assert ("--carrier-devices and --carrier-cells only with --routed-geometry"
            in capsys.readouterr().err)


def test_a_missing_file_is_named(tmp_path, no_kicad, capsys):
    there = tmp_path / "there"
    there.write_text("{}")
    for record, cells, says in (("absent", there, "carrier devices record not found: absent"),
                                (there, "absent", "carrier cells file not found: absent")):
        assert _cli().main(_routed_argv(tmp_path, extra=(
            "--carrier-devices", str(record), "--carrier-cells", str(cells)))) == 2
        assert says in capsys.readouterr().err
