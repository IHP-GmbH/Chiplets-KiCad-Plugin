# SPDX-License-Identifier: GPL-3.0-or-later
"""A carrier drawn from its own technology package: metals, vias, pads."""

import json

import klayout.db as db
import pytest

from chiplet_export import carrier_pads, carrier_tables
from chiplet_export import hyp_to_gds as h
from chiplet_export.layer_map import CarrierPackageRefused, LayerMap, read_carrier_package

from .conftest import FIXTURE_PDK_ROOT, write_carrier_package

LAYERS = {"LOW": 10, "CUT": 11, "HIGH": 12, "OPEN": 20, "EDGE": 30, "NOTE": 31}
VIA = {"name": "v1", "emitter_name": "CUT", "connects": ["m1", "m2"],
       "min_cut_width_um": 2.0, "min_cut_spacing_um": 2.0,
       "enclosure_bottom_um": 0.5, "enclosure_top_um": 1.0}


def _kit(tmp_path, *, profile=True, via=VIA):
    """The package of a made-up carrier: two metals, one cut."""
    manifest = write_carrier_package(tmp_path, ident="made_up", lyp="kit.lyp")
    (tmp_path / "kit.lyp").write_text("<layer-properties>" + "".join(
        "<properties><name>%s.drawing</name><source>%d/0</source></properties>" % item
        for item in LAYERS.items()) + "</layer-properties>")
    (tmp_path / "routing.json").write_text(json.dumps({
        "routing_layers": [
            {"abstract_name": "m1", "emitter_name": "LOW", "min_spacing_um": 1.0},
            {"abstract_name": "m2", "emitter_name": "HIGH", "min_spacing_um": 1.5}],
        "vias": [via]}))
    (tmp_path / "profile.json").write_text(json.dumps(
        {"gds_layers": {"boundary": "EDGE.drawing", "pad_mark": "NOTE.drawing"}}))
    data = json.loads(manifest.read_text())
    data["routing"] = {"default_variant": "base", "variants": {"base": {"path": "routing.json"}}}
    if profile:
        data["external"] = {"default_profile": "p",
                            "wire_bond": {"profiles": {"p": "profile.json"}}}
    manifest.write_text(json.dumps(data))
    return read_carrier_package(tmp_path), LayerMap(str(tmp_path / "kit.lyp"))


def test_the_tables_are_the_packages(tmp_path):
    tables = carrier_tables.read(*_kit(tmp_path))
    assert (tables.technology, tables.metals) == ("made_up", ["LOW", "HIGH"])
    assert tables.via_layers == {("LOW", "HIGH"): "CUT"}
    assert tables.enclosures == {"CUT": (0.5, 1.0)}
    assert tuple(tables.via_rules.vias["CUT"]) == (2.0, 2.0, 1.0)
    assert (tables.outline, tables.pad_mark, tables.via_stack) == ((30, 0), (31, 0), False)


def test_the_reference_package_keeps_its_via_cell():
    package = read_carrier_package(FIXTURE_PDK_ROOT)
    tables = carrier_tables.read(package, _Sheet())
    assert tables.via_stack and tables.technology == "intm4tm2"
    assert tables.via_layers == h.GDSGenerator.VIA_LAYERS


class _Sheet:
    """Any layer by name; the reference package's sheet is not in the fixture."""

    @staticmethod
    def get_layer(name, _purpose="drawing"):
        return (235, 0) if name == "prBoundary" else (1, 0)


@pytest.mark.parametrize("kwargs, cause", [
    ({"profile": False}, "default_profile"),
    ({"via": {k: v for k, v in VIA.items() if k != "enclosure_top_um"}}, "enclosure_top_um"),
])
def test_a_package_that_leaves_something_out_is_refused(tmp_path, kwargs, cause):
    with pytest.raises(CarrierPackageRefused, match="^PACKAGE_SCHEMA_INVALID: .*" + cause):
        carrier_tables.read(*_kit(tmp_path, **kwargs))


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
    """The interconnect manifest reader, for one method."""

    params = {"passiv_opening_um": 40.0, "ubm_enclosure_um": 4.0}

    @staticmethod
    def load_manifest():
        return {"fab_anchors": {"a": {"layers": {"passiv": "20/0", "ubm": "21/0"}}}}

    def fab_params(self, _method):
        return self.params


def test_a_pad_is_drawn_from_its_method():
    pads = carrier_pads.MethodPads(_Methods(), (12, 0))
    made = pads.CuPillarGenerator(enclosure_um=5.0, bodies=[("ball", 50, 1)],
                                  passiv_opening_um=40.0, fab_anchor_id="a",
                                  **pads.method_kwargs("m"))
    assert made.add_device_bumps(
        "U1", [carrier_pads._Bump("U1", "P", 100.0, 200.0)], 60.0) == 1
    cell = made.layout.cell("BUMPS_U1")
    assert {layer: cell.dbbox(made.layout.layer(*layer)).width()
            for layer in ((12, 0), (20, 0), (21, 0), (50, 1))} == {
                (12, 0): 50.0, (20, 0): 40.0, (21, 0): 48.0, (50, 1): 60.0}
    assert cell.dbbox().center() == db.DPoint(100.0, 200.0)


def test_an_anchor_layer_without_an_enclosure_is_refused():
    pads = carrier_pads.MethodPads(_Methods(), (12, 0))
    with pytest.raises(ValueError, match=r"fab_params\.ubm_enclosure_um"):
        pads.CuPillarGenerator(enclosure_um=5.0, bodies=[], passiv_opening_um=40.0,
                               fab_anchor_id="a", fab_params={})
