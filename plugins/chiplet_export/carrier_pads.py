# SPDX-License-Identifier: GPL-3.0-or-later
"""Landing pads for a carrier whose PDK ships no pad generator of its own.

Has the interface the export uses of IntM4TM2's bump_mirror, and draws each pad
as squares from the bump method: the opening, the pad metal around it and every
other layer of the method's fab anchor, each at the enclosure ``fab_params``
gives as ``<layer>_enclosure_um``. The bump body is a circle. Pads are drawn
where the die has them; none is moved.
"""

import json
import math
from typing import NamedTuple

import klayout.db as db

try:
    from .carrier_profile import FabParamsRefused, method_fab_params
except ImportError:  # Standalone worker script.
    from carrier_profile import FabParamsRefused, method_fab_params

OPENING = "passiv"  # the anchor layer that is the opening


class _Pin(NamedTuple):
    name: str
    x_um: float
    y_um: float


class _Bump(NamedTuple):
    device_ref: str
    pin_name: str
    global_x_um: float
    global_y_um: float


class _Anchor(NamedTuple):
    pcell: str = "square pad"
    cell_prefix: str = "BUMP"
    table_6_1: bool = False


class _Params:
    min_pitch_um = min_spacing_um = diameter_um = min_enclosure_um = 0.0

    @classmethod
    def load(cls, fab_anchor_id=None):
        return cls()

    def to_dict(self):
        return dict(vars(self))


class _Result(NamedTuple):
    rule: str
    severity: str
    message: str


class _Report:
    def __init__(self, params, results, checks):
        self.params, self.results = params, results
        self.passed = not results
        self.summary = {"error": len(results), "warning": 0, "info": 0,
                        "total": checks}

    def to_dict(self):
        return {"passed": self.passed, "params": self.params.to_dict(),
                "results": [r._asdict() for r in self.results],
                "summary": self.summary}


class _Validator:
    """Pitch and space of every pair of pads; the opening is a square."""

    def __init__(self, params):
        self.params = params

    def validate(self, bumps, opening_um, _enclosure_um, max_detail=None):
        results, checks = [], 0
        for i, a in enumerate(bumps):
            for b in bumps[i + 1:]:
                dx = abs(a.global_x_um - b.global_x_um)
                dy = abs(a.global_y_um - b.global_y_um)
                space = math.hypot(max(dx - opening_um, 0), max(dy - opening_um, 0))
                for rule, value, least in (
                        ("IXN_pitch", math.hypot(dx, dy), self.params.min_pitch_um),
                        ("IXN_spacing", space, self.params.min_spacing_um)):
                    checks += 1
                    if value < least - 1e-6:
                        results.append(_Result(rule, "error", "%s and %s: %.3f um, the "
                                               "method asks for %g" % (a.pin_name, b.pin_name,
                                                                       value, least)))
        return _Report(self.params, results, checks)


def _enclosure_key(layer):
    return layer + "_enclosure_um"


def _pair(text):
    layer, datatype = text.split("/")
    return int(layer), int(datatype)


class MethodPads:
    """The pads of the methods in ``interconnect`` (the manifest's reader), on
    the carrier's top metal ``pad_metal``, a (layer, datatype) pair."""

    DrcParams, DrcValidator = _Params, _Validator
    CUPILLAR_TABLE_6_1 = {}
    draws_squares = True

    def __init__(self, interconnect, pad_metal):
        self.interconnect, self.pad_metal = interconnect, pad_metal

    def fab_anchor(self, _anchor):
        return _Anchor()

    def fab_anchor_openings(self, anchor):
        anchors = self.interconnect.load_manifest().get("fab_anchors") or {}
        layers = (anchors.get(anchor) or {}).get("layers") or {}
        if OPENING not in layers:
            raise ValueError("fab anchor %r names no %s layer" % (anchor, OPENING))
        return {name: _pair(pair) for name, pair in layers.items()}

    def method_kwargs(self, method):
        """What _Generator takes for ``method``. ValueError when the method
        leaves out a number: without both pitch rules the pad check would pass
        whatever the pads are."""
        manifest = self.interconnect.load_manifest()
        entry = self.interconnect.get_method(method)
        rules = entry.get("pitch_rules") or {}
        for rule in ("IXN_pitch", "IXN_spacing"):
            if rules.get(rule) is None:
                raise ValueError("the method gives no pitch_rules.%s" % rule)
        try:
            fab_params = method_fab_params(method, manifest["methods"],
                                           reader=self.interconnect)
        except FabParamsRefused as exc:
            raise ValueError(str(exc)) from exc
        for name in self.fab_anchor_openings(entry["fab_anchor"]):
            if name == OPENING:
                continue
            key = _enclosure_key(name)
            if key not in fab_params:
                raise ValueError("the method gives no fab_params.%s for the %s layer "
                                 "of its fab anchor" % (key, name))
            reach = fab_params[key]
            if type(reach) not in (int, float) or not math.isfinite(reach) or reach < 0:
                raise ValueError("fab_params.%s is %r, not a length" % (key, reach))
        return {"fab_params": fab_params}

    @staticmethod
    def load_pin_lists(items):
        lists = {}
        for item in items:
            ref, path = item.split("=", 1)
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            dbu = data.get("dbu_um", 0.001)  # gds_to_kicad's own lists are in nm
            lists[ref] = [_Pin(pin["name"], pin["center_x_dbu"] * dbu,
                               pin["center_y_dbu"] * dbu) for pin in data["pins"]]
        return lists

    @staticmethod
    def compute_bump_locations(pin_lists, positions):
        bumps = []
        for ref, pins in pin_lists.items():
            at = positions[ref]
            turn = db.DCplxTrans(1.0, at["rotation"], False, at["x"], at["y"])
            for pin in pins:
                point = turn * db.DPoint(pin.x_um, pin.y_um)
                bumps.append(_Bump(ref, pin.name, point.x, point.y))
        return bumps

    @staticmethod
    def auto_resolve_collisions(bumps, _params, _opening_um):
        return bumps, {"moved_count": 0}

    def CuPillarGenerator(self, **kwargs):
        return _Generator(self, **kwargs)


class _Generator:
    def __init__(self, pads, *, enclosure_um, bodies, passiv_opening_um,
                 fab_anchor_id, fab_params):
        self.bodies = bodies
        openings = pads.fab_anchor_openings(fab_anchor_id)
        self.squares = [(pads.pad_metal, passiv_opening_um + 2 * enclosure_um),
                        (openings.pop(OPENING), passiv_opening_um)]
        for name, pair in openings.items():
            self.squares.append(
                (pair, passiv_opening_um + 2 * fab_params[_enclosure_key(name)]))
        self.layout = db.Layout()
        self.layout.dbu = 0.001

    def add_device_bumps(self, ref, bumps, body_diameter_um):
        pad = self.layout.create_cell("BUMP_%gum" % body_diameter_um)
        for pair, side in self.squares:
            pad.shapes(self.layout.layer(*pair)).insert(
                db.DBox(-side / 2, -side / 2, side / 2, side / 2))
        radius = body_diameter_um / 2.0
        for _name, layer, datatype in self.bodies:
            pad.shapes(self.layout.layer(layer, datatype)).insert(
                db.DPolygon.ellipse(db.DBox(-radius, -radius, radius, radius), 256))
        group = self.layout.create_cell("BUMPS_%s" % ref)
        for bump in bumps:
            group.insert(db.DCellInstArray(pad, db.DTrans(
                db.DVector(bump.global_x_um, bump.global_y_um))))
        return len(bumps)
