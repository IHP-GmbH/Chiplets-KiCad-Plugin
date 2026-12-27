# SPDX-License-Identifier: GPL-3.0-or-later
"""What the export draws a carrier with, read from its technology package.

The metals, the cuts between them and their rules come from the package's
routing file (its default variant), the layer numbers from its layer sheet,
the outline and pad mark layers from its default wire-bond profile. A package
without a routing file is drawn with the export's own tables, which are
CARRIER_TECHNOLOGY's, and is refused when it is another technology.
"""

import json
from typing import Dict, List, NamedTuple, Optional, Tuple

try:
    from .layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from .via_rules import KIND_OF_CUT, ViaRule, ViaRules
except ImportError:  # Standalone worker script.
    from layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from via_rules import KIND_OF_CUT, ViaRule, ViaRules


class CarrierTables(NamedTuple):
    technology: str
    metals: List[str]                         # from the bottom up
    via_layers: Dict[Tuple[str, str], str]    # (metal below, above): cut
    #: Every cut is one SG13G2's via_stack cell draws. Then that cell is used
    #: and the carrier's rule file is required (via_rules.RULES_PATH).
    via_stack: bool
    via_rules: ViaRules                       # one kind per cut
    #: cut: how far the metal below and the metal above reach past it
    enclosures: Dict[str, Tuple[float, float]]
    outline: Optional[Tuple[int, int]]
    pad_mark: Optional[Tuple[int, int]]


def _read(package, *keys):
    path = package.member(*keys)
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        raise CarrierPackageRefused(
            "PACKAGE_SCHEMA_INVALID", "%s is not a JSON file the export can "
            "read: %s" % (path, exc)) from None


def read(package, layer_map) -> Optional[CarrierTables]:
    """The tables of ``package``, or None when the export's own are its tables;
    CarrierPackageRefused when one is missing."""
    if "routing" not in package.manifest:
        if package.id == CARRIER_TECHNOLOGY:
            return None
        raise CarrierPackageRefused(
            "CARRIER_UNSUPPORTED_TECHNOLOGY",
            "the technology package %r under %s names no routing file, so the "
            "export does not know its metals and vias. Add the routing block to "
            "its technology.json." % (package.id, package.root))
    try:
        return _tables(package, layer_map)
    except (KeyError, TypeError, ValueError) as exc:
        raise CarrierPackageRefused(
            "PACKAGE_SCHEMA_INVALID", "the technology package under %s does not "
            "give what the export draws with: %s" % (package.root, exc)) from exc


def _tables(package, layer_map) -> CarrierTables:
    variant = package.manifest["routing"]["default_variant"]
    routing = _read(package, "routing", "variants", variant, "path")
    name = {metal["abstract_name"]: metal["emitter_name"]
            for metal in routing["routing_layers"]}
    via_layers, vias, enclosures = {}, {}, {}
    for via in routing["vias"]:
        cut = via["emitter_name"]
        via_layers[tuple(name[metal] for metal in via["connects"])] = cut
        enclosures[cut] = (via["enclosure_bottom_um"], via["enclosure_top_um"])
        # The routed geometry has one landing for both metals, the larger.
        vias[cut] = ViaRule(via["min_cut_width_um"], via["min_cut_spacing_um"],
                            max(enclosures[cut]))
    via_stack = set(vias) <= set(KIND_OF_CUT)

    marks = {}
    external = package.manifest.get("external") or {}
    if external.get("default_profile"):
        layers = _read(package, "external", "wire_bond", "profiles",
                       external["default_profile"])["gds_layers"]
        marks = {key: layer_map.get_layer(*layers[key].split("."))
                 for key in ("boundary", "pad_mark")}
    elif not via_stack:
        raise ValueError("no external.default_profile, whose gds_layers name the "
                         "outline and the pad mark")
    return CarrierTables(
        technology=package.id, metals=list(name.values()), via_layers=via_layers,
        via_stack=via_stack, enclosures=enclosures,
        via_rules=ViaRules(vias, large_space=0.0, large_above=0.0, metal_space={
            metal["emitter_name"]: float(metal["min_spacing_um"])
            for metal in routing["routing_layers"]}),
        outline=marks.get("boundary"), pad_mark=marks.get("pad_mark"))
