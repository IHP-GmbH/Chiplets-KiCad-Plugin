# SPDX-License-Identifier: GPL-3.0-or-later
"""A carrier drawn from its own technology package: metals, vias, pads."""

import json
import os
import re
from types import SimpleNamespace

import klayout.db as db
import pytest
import yaml

from chiplet_export import carrier_pads, carrier_tables, landing_check
from chiplet_export import hyp_to_gds as h
from chiplet_export.carrier_profile import FabParamsRefused
from chiplet_export.layer_map import CarrierPackageRefused, LayerMap, read_carrier_package
from chiplet_export.vendor.package_rules.technology_package_stated import Landing

from .conftest import write_carrier_package

LAYERS = {"LOW": 10, "CUT": 11, "HIGH": 12, "OPEN": 20, "EDGE": 30, "NOTE": 31}
VIA = {"name": "v1", "emitter_name": "CUT", "connects": ["m1", "m2"],
       "min_cut_width_um": 2.0, "min_cut_spacing_um": 2.0,
       "enclosure_bottom_um": 0.5, "enclosure_top_um": 1.0}


def _kit(tmp_path, *, ident="made_up", profile=True, vias=(VIA,), space=1.0,
         stack=("LOW", "HIGH"), grid=0.005, drop=(), stated=None):
    """The package of a made-up carrier: two metals, one cut. ``drop`` names
    member files to leave out; ``stated`` makes it a package of 2.0 with these keys."""
    manifest = write_carrier_package(tmp_path, ident=ident, lyp="kit.lyp",
                                     stack="stack.json")
    (tmp_path / "stack.json").write_text(json.dumps(
        {"beol": {"metals": [{"name": name} for name in stack],
                  "attachment_surface_z_um": 5.0}}))
    (tmp_path / "kit.lyp").write_text("<layer-properties>" + "".join(
        "<properties><name>%s.drawing</name><source>%d/0</source></properties>" % item
        for item in LAYERS.items()) + "</layer-properties>")
    (tmp_path / "routing.json").write_text(json.dumps({
        "identity": {"manufacturing_grid_um": grid},
        "routing_layers": [
            {"abstract_name": "m1", "emitter_name": "LOW", "min_spacing_um": space},
            {"abstract_name": "m2", "emitter_name": "HIGH", "min_spacing_um": 1.5}],
        "vias": list(vias)}))
    (tmp_path / "profile.json").write_text(json.dumps(
        {"gds_layers": {"boundary": "EDGE.drawing", "pad_mark": "NOTE.drawing"}}))
    data = json.loads(manifest.read_text())
    data["routing"] = {"default_variant": "base", "variants": {"base": {"path": "routing.json"}}}
    if profile:
        data["external"] = {"default_profile": "p",
                            "wire_bond": {"profiles": {"p": "profile.json"}}}
    if stated is not None:
        data.update({"schema_version": "2.0", "assembly_rules": "adk", **stated})
    manifest.write_text(json.dumps(data))
    for name in drop:
        (tmp_path / name).unlink()
    return read_carrier_package(tmp_path), LayerMap(str(tmp_path / "kit.lyp"))


def test_the_tables_are_the_packages(tmp_path):
    tables = carrier_tables.read(*_kit(tmp_path))
    assert (tables.technology, tables.metals) == ("made_up", ["LOW", "HIGH"])
    assert tables.via_layers == {("LOW", "HIGH"): "CUT"}
    assert tables.enclosures == {"CUT": (0.5, 1.0)}
    assert tuple(tables.via_rules.vias["CUT"]) == (2.0, 2.0, 1.0)
    assert (tables.outline, tables.pad_mark, tables.pad_metal) == ((30, 0), (31, 0), (12, 0))
    assert tables.grid_nm == 5


@pytest.mark.parametrize("profile, pad_mark", [(True, (31, 0)), (False, None)])
def test_a_package_of_2_names_its_outline_itself(tmp_path, profile, pad_mark):
    """The wire-bond profile names an outline too, and is not asked for it, even when the
    sheet does not have it; a carrier without wire-bond pads has no profile and no pad mark."""
    kit = _kit(tmp_path, profile=profile, stated={"outline_layer": "NOTE"})
    if profile:
        (tmp_path / "profile.json").write_text(json.dumps(
            {"gds_layers": {"boundary": "GONE.drawing", "pad_mark": "NOTE.drawing"}}))
    tables = carrier_tables.read(*kit)
    assert (tables.outline, tables.pad_mark) == ((31, 0), pad_mark)


def test_an_outline_layer_the_sheet_does_not_have_is_refused(tmp_path):
    with pytest.raises(CarrierPackageRefused) as refused:
        carrier_tables.read(*_kit(tmp_path, stated={"outline_layer": "ABSENT"}))
    assert str(refused.value) == (
        "PACKAGE_LAYER_UNKNOWN: The interposer package made_up names ABSENT as its "
        "outline_layer, and the layer sheet %s has no such layer. Correct outline_layer in the "
        "package, or the sheet. Nothing was written." % (tmp_path / "kit.lyp"))


def test_an_outline_layer_is_a_name_without_a_purpose_for_every_interposer(tmp_path):
    for ident, call in (("made_up", carrier_tables.read),
                        ("intm4tm2", lambda *kit: carrier_tables.check_outline(*kit, (30, 0)))):
        with pytest.raises(CarrierPackageRefused, match="^PACKAGE_LAYER_UNKNOWN: .*EDGE.drawing"):
            call(*_kit(tmp_path / ident, ident=ident, stated={"outline_layer": "EDGE.drawing"}))


def test_the_outline_of_intm4tm2_is_on_the_layer_its_cells_read(tmp_path):
    package, sheet = _kit(tmp_path, ident="intm4tm2", stated={"outline_layer": "EDGE"})
    carrier_tables.check_outline(package, sheet, (30, 0))
    with pytest.raises(CarrierPackageRefused) as refused:
        carrier_tables.check_outline(package, sheet, (235, 0))
    assert str(refused.value) == (
        "PACKAGE_OUTLINE_LAYER: The interposer package intm4tm2 names EDGE (30/0) as the "
        "layer of its outline, but the cells of the PDK read the outline on 235/0. They "
        "must be the same layer: correct the one that is wrong. Nothing was written.")


def test_nothing_is_read_for_intm4tm2(tmp_path):
    """Its layouts are drawn with the export's own tables, so a routing file
    in its package, right or wrong, changes nothing."""
    package, sheet = _kit(tmp_path, ident="intm4tm2", profile=False, vias=())
    assert carrier_tables.read(package, sheet) is None


def _via(**changes):
    return ({**VIA, **changes},)


@pytest.mark.parametrize("kwargs, cause", [
    ({"profile": False}, "default_profile"),
    ({"vias": ({k: v for k, v in VIA.items() if k != "enclosure_top_um"},)}, "enclosure_top_um"),
    ({"vias": ()}, "vias between none"),
    ({"vias": _via(connects=["m2", "m1"])}, "vias between HIGH and LOW"),
    ({"vias": _via(emitter_name="ABSENT")}, "Layer 'ABSENT'"),
    ({"vias": _via(min_cut_width_um=0)}, "CUT.min_cut_width_um is 0"),
    ({"vias": _via(min_cut_spacing_um="2")}, "CUT.min_cut_spacing_um is '2'"),
    ({"vias": _via(enclosure_bottom_um=-0.5)}, "CUT.enclosure_bottom_um is -0.5"),
    ({"space": float("nan")}, "LOW.min_spacing_um is nan"),
    ({"stack": ("LOW", "HIGH", "CUT")}, "top metal is CUT in its stack file and HIGH in"),
    ({"vias": (VIA, VIA)}, r"names a via layer twice \(CUT, CUT\)"),
    ({"grid": 0.0005}, "manufacturing_grid_um is 0.0005, not a whole number of nm"),
    ({"grid": None}, "manufacturing_grid_um is None, not a length"),
])
def test_a_package_that_leaves_something_out_is_refused(tmp_path, kwargs, cause):
    with pytest.raises(CarrierPackageRefused, match="^PACKAGE_SCHEMA_INVALID: .*" + cause):
        carrier_tables.read(*_kit(tmp_path, **kwargs))


def test_a_missing_member_keeps_its_own_refusal(tmp_path):
    with pytest.raises(CarrierPackageRefused, match="^PACKAGE_MEMBER_MISSING"):
        carrier_tables.read(*_kit(tmp_path, drop=["routing.json"]))


def test_each_metal_reaches_past_a_cut_by_its_own_enclosure(tmp_path):
    package, sheet = _kit(tmp_path)
    tables = carrier_tables.read(package, sheet)
    generator = h.GDSGenerator(sheet, "TOP", "METRIC", [], via_rules=tables.via_rules,
                               tables=tables)
    pad = 4.0 / generator.METER_TO_UM
    assert generator._create_simple_via(
        h.Via("N", 0.0, 0.0, 1), h.Padstack(1, pad / 2, ["HIGH", "LOW"], pad, pad))

    def side(layer):
        cell = generator.layout.top_cell()
        return cell.dbbox(generator.layout.layer(LAYERS[layer], 0)).width()

    assert (side("LOW"), side("CUT"), side("HIGH")) == (3.0, 2.0, 4.0)


class _Methods:
    """The interconnect manifest reader, for the one method "m"."""

    SUPPORTED_SCHEMA_VERSION = "1.2"

    def __init__(self, **changes):
        self.method = {
            "fab_anchor": "a", "body_diameter_um": 60.0,
            "pitch_rules": {"IXN_pitch": 80.0, "IXN_spacing": 20.0},
            "fab_params": {"passivation_opening_um": 40.0, "pad_metal_enclosure_um": 5.0,
                           "ubm_enclosure_um": 4.0},
            **changes}

    def load_manifest(self):
        return {"methods": {"m": self.method},
                "fab_anchors": {"a": {"layers": {"passiv": "20/0", "ubm": "21/0"}}}}

    def list_methods(self, _manifest=None):
        return ["m"]

    def get_method(self, name, _manifest=None):
        return {"m": self.method}[name]

    FabParamsRefused = FabParamsRefused

    def fab_params(self, _method, _manifest=None, where=None):
        if isinstance(self.method["fab_params"], Exception):
            raise self.method["fab_params"]
        return self.method["fab_params"]

    def pitch_rules(self, _method, _manifest=None):
        return self.method["pitch_rules"]

    def layers_3d(self, _method, _manifest=None):
        return [("ball", 50, 1)]


def _pads(landing=None, grid_nm=5):
    return carrier_pads.MethodPads(_Methods(), SimpleNamespace(
        pad_metal=(12, 0), grid_nm=grid_nm, landing=lambda _method: landing))


def _drawn(pads, enclosure=5.0):
    made = pads.CuPillarGenerator(enclosure_um=enclosure, bodies=[("ball", 50, 1)],
                                  passiv_opening_um=40.0, fab_anchor_id="a",
                                  **pads.method_kwargs("m"))
    assert made.add_device_bumps(
        "U1", [carrier_pads._Bump("U1", "P", 100.0, 200.0)], 60.0) == 1
    return made.layout, made.layout.cell("BUMPS_U1")


#: What the package states, None for a package of 1.x: the shape of the pad metal, of
#: the opening and of the anchor's other layer.
LANDINGS = [(None, "square", "square"),
            (Landing("square", "circle"), "square", "circle"),
            (Landing("octagon", "square"), "octagon", "square"),
            (Landing("circle", "octagon"), "circle", "octagon")]


@pytest.mark.parametrize("landing, metal, opening", LANDINGS)
def test_a_pad_is_drawn_from_its_method_and_the_package(landing, metal, opening):
    layout, cell = _drawn(_pads(landing))
    assert {layer: cell.dbbox(layout.layer(*layer)).width()
            for layer in ((12, 0), (20, 0), (21, 0), (50, 1))} == {
                (12, 0): 50.0, (20, 0): 40.0, (21, 0): 48.0, (50, 1): 60.0}
    assert cell.dbbox().center() == db.DPoint(100.0, 200.0)
    pad = layout.cell("BUMP_60um")
    assert {layer: landing_check.drawn_shape(pad.shapes(layout.layer(*layer)))
            for layer in ((12, 0), (20, 0), (21, 0))} == {
                (12, 0): metal, (20, 0): opening, (21, 0): opening}


def test_a_landing_whose_half_is_off_the_grid_is_refused():
    with pytest.raises(ValueError) as refused:
        _drawn(_pads(Landing("square", "circle")), enclosure=5.0025)
    assert str(refused.value) == (
        "The landing of m is 50.005 um wide, and half of that is not on the manufacturing "
        "grid of 0.005 um. Give a width whose half is on the grid.")


@pytest.mark.parametrize("drawn", carrier_pads.pad_shapes.SHAPES)
@pytest.mark.parametrize("stated", carrier_pads.pad_shapes.SHAPES)
def test_a_pad_cell_is_held_to_the_packages_shapes(stated, drawn):
    """Every wrong pair of shapes is told apart, on the metal and on the opening."""
    layout, _cell = _drawn(_pads(Landing(drawn, "square")))
    package = SimpleNamespace(id="kit", landing=lambda _m: Landing(stated, "square"))
    swapped = SimpleNamespace(id="kit", landing=lambda _m: Landing("square", stated))
    if stated == drawn:
        landing_check.check(package, "m", layout, (12, 0), [(20, 0), (21, 0)])
        landing_check.check(swapped, "m", layout, (20, 0), [(12, 0)])
        return
    for kit, metal, openings, what in ((package, (12, 0), [(20, 0)], "pad metal"),
                                       (swapped, (20, 0), [(12, 0)], "passivation opening")):
        with pytest.raises(CarrierPackageRefused) as refused:
            landing_check.check(kit, "m", layout, metal, openings)
        assert str(refused.value) == (
            'PACKAGE_LANDINGS: The interposer package kit states "%s" for the %s of m, but '
            "the pad cell of the PDK draws %s %s on layer %d/%d.%s Correct attach.landings in "
            "the package, or the pad cell. Nothing was written."
            % ((stated, what, "an" if drawn == "octagon" else "a", drawn)
               + ((*metal, "") if what == "pad metal" else (
                   *openings[0], " The key holds for every layer of the pad but the metal."))))


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("empty, what", [((12, 0), "pad metal"), ((21, 0), "passivation opening")])
def test_a_pad_cell_that_draws_nothing_on_a_stated_layer_is_refused(empty, what, known):
    """With the layer known to the layout or not, and beside an opening that is drawn."""
    layout, _cell = _drawn(_pads(Landing("circle", "circle")))
    package = SimpleNamespace(id="kit", landing=lambda _m: Landing("circle", "circle"))
    landing_check.check(package, "m", layout, (12, 0), [(20, 0), (21, 0)])
    (layout.clear_layer if known else layout.delete_layer)(layout.find_layer(*empty))
    with pytest.raises(CarrierPackageRefused) as refused:
        landing_check.check(package, "m", layout, (12, 0), [(20, 0), (21, 0)])
    assert str(refused.value) == (
        'PACKAGE_LANDINGS: The interposer package kit states "circle" for the %s of m, but the '
        "pad cell of the PDK draws nothing on layer %d/0. Nothing was written. Correct the pad "
        "cell, or what the package states." % (what, empty[0]))


@pytest.mark.parametrize("box", [db.Box(0, 0, 100, 90), db.Box(0, 0, 0, 0)])
def test_a_shape_with_another_name_has_none(box):
    assert landing_check.drawn_shape([db.Polygon(box)]) is None


def test_the_space_of_two_pads_is_between_their_openings():
    params = carrier_pads._Params()
    params.min_spacing_um = 20.0
    bumps = [carrier_pads._Bump("U1", name, at, at) for name, at in (("A", 0.0), ("B", 50.0))]
    passed = {}
    for params.opening_shape in carrier_pads.pad_shapes.SHAPES:
        passed[params.opening_shape] = carrier_pads._Validator(params).validate(
            bumps, 40.0, 5.0).passed
    # On the diagonal: the squares' corners are 14.1 um apart, the round ones' sides 30.7.
    assert passed == {"square": False, "octagon": True, "circle": True}


@pytest.fixture
def kit(tmp_path, monkeypatch):
    """The made-up carrier as the interposer PDK in use, with its bump method."""
    root = tmp_path / "kit"
    root.mkdir()
    _kit(root)
    methods = _Methods()
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(root))
    monkeypatch.setattr(h, "_import_interconnect_manifest", lambda: methods)
    return root, methods


@pytest.mark.parametrize("changes, cause", [
    ({}, None),
    ({"pitch_rules": {"IXN_pitch": 80.0}}, "m: the method gives no pitch_rules.IXN_spacing"),
    ({"fab_params": {"passivation_opening_um": 40.0, "pad_metal_enclosure_um": 5.0}},
     "m: the method gives no fab_params.ubm_enclosure_um for the ubm layer of its fab anchor"),
    ({"fab_params": {"passivation_opening_um": 40.0, "pad_metal_enclosure_um": 5.0,
                     "ubm_enclosure_um": -30}}, "m: fab_params.ubm_enclosure_um is -30, not a length"),
    ({"fab_params": FabParamsRefused("two readings")}, "m: two readings"),
])
def test_the_method_list_says_what_an_export_cannot_draw(kit, changes, cause):
    kit[1].method.update(changes)
    assert h.connection_method_availability() == {"m": cause}


_HYP = """\
{VERSION=2.14}
{UNITS=METRIC LENGTH}
{BOARD "b"
  (PERIMETER_SEGMENT X1=0 Y1=0 X2=0.001 Y2=0)
  (PERIMETER_SEGMENT X1=0.001 Y1=0 X2=0.001 Y2=-0.001)
  (PERIMETER_SEGMENT X1=0.001 Y1=-0.001 X2=0 Y2=-0.001)
  (PERIMETER_SEGMENT X1=0 Y1=-0.001 X2=0 Y2=0)
}
{STACKUP
  (SIGNAL T=3.5e-05 P=0 C=1.724e-08 L="HIGH" M=COPPER)
  (SIGNAL T=3.5e-05 P=0 C=1.724e-08 L="LOW" M=COPPER)
}
{DEVICES
  (? REF="U1" L="HIGH" X=0.0005 Y=-0.0005 R=90.00 GDS_FILE="u1.gds")
}
{PADSTACK=1, 0.000002
  ("HIGH", 0, 0.000004, 0.000004, 0.0, M)
  ("LOW", 0, 0.000004, 0.000004, 0.0, M)
}
{NET="N"
  (SEG X1=0.0001 Y1=-0.0001 X2=0.0009 Y2=-0.0001 W=0.000004 L="HIGH")
  (SEG X1=0.0001 Y1=-0.0001 X2=0.0001 Y2=-0.0009 W=0.000004 L="LOW")
  (VIA X=0.0001 Y=-0.0001 P=1)
}
"""


def _export(tmp_path, root, method="m", hyp=_HYP, sheet=None, **kwargs):
    """The export of a board with one track on each metal, a via between them
    and a die turned by 90 degrees; (result, output folder)."""
    (tmp_path / "b.hyp").write_text(hyp)
    (tmp_path / "pins.json").write_text(json.dumps({
        "version": 1, "chiplet_name": "U1", "dbu_um": 0.001, "pins": [
            {"name": "p%d" % i, "type": "passive", "pad_index": i, "width_dbu": 60000.0,
             "height_dbu": 60000.0, "center_x_dbu": x * 1000.0, "center_y_dbu": 50000.0}
            for i, x in enumerate((-100.0, 100.0))]}))
    out = tmp_path / "out"
    out.mkdir()
    return h.convert_hyp_to_gds(
        hyp_path=str(tmp_path / "b.hyp"), output_path=str(out / "b.gds"),
        lyp_path=str(sheet or root / "kit.lyp"), pad_locations={"U1": str(tmp_path / "pins.json")},
        connection_type=method, **kwargs), out


def test_an_export_is_drawn_from_the_package(tmp_path, kit):
    done, out = _export(tmp_path, kit[0])
    assert done is True
    layout = db.Layout()
    layout.read(str(out / "b.gds"))
    drawn = {(info.layer, info.datatype): db.Region(
                 layout.top_cell().begin_shapes_rec(layout.layer(info))).merged()
             for info in layout.layer_infos()}
    assert set(drawn) >= {(10, 0), (11, 0), (12, 0), (20, 0), (21, 0), (30, 0), (50, 1)}
    # No number of IntM4TM2's own layers: its outline, metals, cuts and marks.
    assert max(layer for layer, _datatype in drawn) == 50
    assert drawn[30, 0].bbox().width() == 1000000
    assert drawn[11, 0].bbox() == db.Box(99000, -101000, 101000, -99000)
    # The pads turn with the die: (-100, 50) and (100, 50) seen from (500, -500).
    assert sorted((box.bbox().center().x, box.bbox().center().y, box.bbox().width())
                  for box in drawn[20, 0].each()) == [
                      (450000, -600000, 40000), (450000, -400000, 40000)]


STATED = {"outline_layer": "EDGE", "attach": {"side": "top", "methods": ["m"], "landings": {
    "m": {"pad_metal_shape": "octagon", "passivation_opening_shape": "circle"}}}}


def test_a_carrier_without_wire_bond_pads_is_drawn_with_the_shapes_it_states(tmp_path, kit):
    _kit(kit[0], profile=False, stated=STATED)
    done, out = _export(tmp_path, kit[0])
    assert done is True
    layout = db.Layout()
    layout.read(str(out / "b.gds"))
    pad = layout.cell("BUMP_60um")
    assert [landing_check.drawn_shape(pad.shapes(layout.layer(*layer)))
            for layer in ((12, 0), (20, 0), (21, 0))] == ["octagon", "circle", "circle"]
    assert layout.top_cell().dbbox(layout.layer(30, 0)).width() == 1000.0


def test_a_method_whose_dies_are_all_skipped_has_no_pad_to_check(tmp_path, kit, capsys):
    _kit(kit[0], profile=False, stated=STATED)
    done, _out = _export(tmp_path, kit[0], hyp=_HYP.replace('REF="U1"', 'REF="U2"'))
    said = capsys.readouterr()
    assert (done, said.err.count("PACKAGE_LANDINGS")) == (True, 0)
    assert "Device U1 not in HYP, skipping" in said.out


def test_a_method_the_package_does_not_list_is_refused(tmp_path, kit, capsys):
    attach = {**STATED["attach"], "methods": ["other"],
              "landings": {"other": STATED["attach"]["landings"]["m"]}}
    _kit(kit[0], stated={**STATED, "attach": attach})
    done, out = _export(tmp_path, kit[0])
    assert done is False and os.listdir(out) == []
    assert "does not list the attachment method m, so" in capsys.readouterr().err


def test_a_package_that_states_its_landings_takes_no_pads_of_somebody_else(tmp_path, kit, capsys):
    """Nobody would compare the shapes of --cupillar-gds with the stated ones."""
    pads = tmp_path / "pads.gds"
    pads.write_bytes(b"")
    _kit(kit[0], profile=False, stated=STATED)
    done, out = _export(tmp_path, kit[0], cupillar_gds_path=str(pads))
    assert done is False and os.listdir(out) == []
    assert ("--cupillar-gds brings pads of its own, and the interposer package made_up states "
            "the shape of every landing") in capsys.readouterr().err


def test_the_worker_takes_no_other_layer_sheet_than_the_packages(tmp_path, kit, capsys):
    """Given to the worker alone: the same names, and another number for the top metal."""
    other = tmp_path / "other.lyp"
    other.write_text((kit[0] / "kit.lyp").read_text().replace("12/0", "13/0"))
    done, out = _export(tmp_path, kit[0], sheet=other)
    assert done is False and os.listdir(out) == []
    assert ("The layer file %s is not the one of the interposer package made_up (%s), %s. "
            % (other, kit[0], kit[0] / "kit.lyp")) in capsys.readouterr().err


def test_a_package_newer_than_the_export_is_read_with_a_warning(tmp_path, kit, capsys):
    _kit(kit[0], profile=False, stated={**STATED, "schema_version": "2.7"})
    done, _out = _export(tmp_path, kit[0])
    said = capsys.readouterr().err
    assert (done, said.count("version '2.7' is newer than the supported '2.0' (same major 2)")) \
        == (True, 1)


def _chiplet_of(path):
    path.write_text(yaml.safe_dump({
        "format_version": "1.0", "assembly": {"name": "t"}, "components": [
            {"id": "interposer", "type": "interposer",
             "dimensions": {"width": 1.0, "height": 1.0, "thickness": 100.0},
             "position": {"x": 0.0, "y": 0.0, "z": 0.0}}]}, sort_keys=False))
    return path


def _width(path):
    return yaml.safe_load(path.read_text())["components"][0]["dimensions"]["width"]


def test_an_export_sizes_the_chiplet_by_the_packages_outline(tmp_path, kit):
    chiplet = _chiplet_of(tmp_path / "d.chiplet")
    done, _out = _export(tmp_path, kit[0], method="", chiplet_file_path=str(chiplet))
    assert (done, _width(chiplet)) == (True, 1000.0)


def test_a_board_without_an_outline_is_told_of_the_packages_layer(tmp_path, kit, capsys):
    """A metal on 189/0, where old layouts of IntM4TM2 have their outline, is not one here."""
    sheet = kit[0] / "kit.lyp"
    sheet.write_text(sheet.read_text().replace(">%d/0<" % LAYERS["LOW"], ">189/0<"))
    chiplet = _chiplet_of(tmp_path / "d.chiplet")
    done, _out = _export(tmp_path, kit[0], method="", chiplet_file_path=str(chiplet),
                         hyp=re.sub(r"  \(PERIMETER_SEGMENT.*\n", "", _HYP))
    said = capsys.readouterr().err
    assert done is True
    assert "no outline on layer %d/0" % LAYERS["EDGE"] in said and "legacy" not in said


def test_the_chiplet_is_sized_by_the_outline_layer_it_is_given(tmp_path, kit, capsys):
    """Another carrier's 235/0 is not its outline, and its layouts have no older layer."""
    layout = db.Layout()
    top = layout.create_cell("TOP")
    for layer, width in (((30, 0), 1000.0), ((235, 0), 4000.0), ((189, 0), 5000.0)):
        top.shapes(layout.layer(*layer)).insert(db.DBox(0, 0, width, 1000.0))
    layout.write(str(tmp_path / "i.gds"))
    chiplet = tmp_path / "d.chiplet"

    def width(**layers):
        _chiplet_of(chiplet)
        assert h.update_chiplet_file(str(chiplet), str(tmp_path / "i.gds"), **layers) is True
        return _width(chiplet)

    assert (width(), width(outline_layer=(30, 0))) == (4000.0, 1000.0)
    capsys.readouterr()
    assert width(outline_layer=(12, 0), legacy_outline_layers=()) == 5000.0
    said = capsys.readouterr().err
    assert "no outline on layer 12/0" in said and "189/0" not in said


@pytest.mark.parametrize("option, kwargs", [
    ("--seal-ring", {"seal_ring": True}),
    ("--insert-metal-fill", {"insert_metal_fill": True}),
    ("--nofill-regions", {"nofill_regions_json": "regions.json"}),
])
def test_what_only_intm4tm2_has_is_refused(tmp_path, kit, capsys, monkeypatch, option, kwargs):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "regions.json").write_text(json.dumps({"regions": [{"layers": ["HIGH"]}]}))
    done, out = _export(tmp_path, kit[0], **kwargs)
    assert done is False and os.listdir(out) == []
    assert ("CARRIER_UNSUPPORTED_TECHNOLOGY: the export draws what %s asks for with "
            "IntM4TM2's cells and layers, and the interposer PDK in use is 'made_up'."
            % option) in capsys.readouterr().err


@pytest.mark.parametrize("asked, corner", [(None, 100000), (5, 100005), (1, 100004)])
def test_the_drawing_is_on_the_carriers_grid(tmp_path, monkeypatch, asked, corner):
    """The package's grid of 10 nm, unless --grid-nm asks for another."""
    root = tmp_path / "kit"
    root.mkdir()
    _kit(root, grid=0.01)
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(root))
    done, out = _export(tmp_path, root, method="", grid_nm=asked,
                        hyp=_HYP.replace("X=0.0001 Y=-0.0001 P", "X=0.000100004 Y=-0.0001 P"))
    assert done is True
    layout = db.Layout()
    layout.read(str(out / "b.gds"))
    assert layout.top_cell().bbox_per_layer(layout.layer(11, 0)).center().x == corner


@pytest.mark.parametrize("kwargs, refusal", [
    ({"hyp": _HYP.replace("LOW", "OPEN")},
     "CARRIER_UNSUPPORTED_TECHNOLOGY: the design has copper on OPEN, and the routing "
     "file of 'made_up' has the metals LOW, HIGH."),
    ({"tech_json_path": "absent.json"}, "the via rules of 'made_up' are read from its "
     "technology package. Export without --tech-json."),
    ({"annotate_boundaries": True, "boundary_viz_layer": (12, 0)},
     "--boundary-viz-layer 12/0 is a layer of 'made_up'."),
])
def test_what_does_not_fit_the_carrier_is_refused(tmp_path, kit, capsys, kwargs, refusal):
    done, out = _export(tmp_path, kit[0], **kwargs)
    assert done is False and os.listdir(out) == []
    assert refusal in capsys.readouterr().err


def test_a_pin_list_without_a_unit_is_in_nm(tmp_path):
    """gds_to_kicad's own lists carry no dbu_um."""
    path = tmp_path / "pins.json"
    path.write_text(json.dumps({"pins": [
        {"name": "p", "center_x_dbu": 1000, "center_y_dbu": -2000}]}))
    pins = carrier_pads.MethodPads.load_pin_lists(["U1=%s" % path])
    assert tuple(pins["U1"][0]) == ("p", 1.0, -2.0)


@pytest.mark.parametrize("technology, adapter, sheet, refusal", [
    ("made_up", "made_up", "kit/kit.lyp", None),
    ("made_up", "made_up", "../other.lyp", "The .chiplet names the layer file "),
    ("intm4tm2", "made_up", "", "the .chiplet says the carrier's technology is 'intm4tm2', "
     "but INTERPOSER_PDK_ROOT holds the package 'made_up'. Give the system file with "
     "--system-chiplet, which names the technologies. Without one, export the .chiplet again "
     "with this package, or correct the technology of its component interposer."),
    ("made_up", "intm4tm2", "", "The .chiplet names the adapter intm4tm2, and the interposer "
     "package made_up (%s) states the adapter made_up. The assembly check takes its layers "
     "from the adapter, so it would check for another interposer. Write the .chiplet again "
     "with this package. If the design is for another interposer, set INTERPOSER_PDK_ROOT to "
     "the package of that one instead.\nThen export again."),
])
def test_the_chiplet_must_name_the_carrier_in_use(tmp_path, kit, capsys, technology,
                                                  adapter, sheet, refusal):
    chiplet = tmp_path / "b.chiplet"
    chiplet.write_text(yaml.safe_dump({
        "format_version": "1.0", "assembly": {"name": "t"},
        "interposer": {"adapter": adapter},
        "technologies": {technology: {"layer_properties": os.path.join(
            os.path.relpath(kit[0], tmp_path), os.path.basename(sheet))
            if sheet.startswith("kit") else sheet}}, "components": [
        {"id": "interposer", "type": "interposer", "technology": technology,
         "dimensions": {"width": 1000.0, "height": 1000.0, "thickness": 100.0},
         "position": {"x": 0.0, "y": 0.0, "z": 0.0}}]}, sort_keys=False))
    before = chiplet.read_bytes()
    done, out = _export(tmp_path, kit[0], method="", chiplet_file_path=str(chiplet))
    error = capsys.readouterr().err
    assert done is (refusal is None), error
    if refusal:
        assert (refusal % kit[0] if "%s" in refusal else refusal if refusal.startswith("The")
                else "CARRIER_UNSUPPORTED_TECHNOLOGY: " + refusal) in error
        assert os.listdir(out) == [] and chiplet.read_bytes() == before
