# SPDX-License-Identifier: GPL-3.0-or-later
"""What the export draws a carrier other than IntM4TM2 with, read from its
technology package.

The metals, the cuts between them and their rules come from the package's
routing file (its default variant), the layer numbers from the layer sheet of
the run, the outline's layer from the manifest (for a package of 1.x from the
default wire-bond profile), the pad mark's from that profile, and the metal under
a landing pad from its stack file. IntM4TM2 (CARRIER_TECHNOLOGY) is drawn with
the export's own tables and the rule file of its decks (via_rules); of its package
only the outline's layer is read here, and compared.

Everything a drawing needs is checked here, before anything is drawn: a cut or
a metal that is missing later would leave a layout without its vias.
"""

import json
import math
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

try:
    from .layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from .vendor.package_rules.technology_package_landings import Landing
    from .via_rules import ViaRule, ViaRules
except ImportError:  # Standalone worker script.
    from layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from vendor.package_rules.technology_package_landings import Landing
    from via_rules import ViaRule, ViaRules


class CarrierTables(NamedTuple):
    technology: str
    metals: List[str]                         # from the bottom up
    via_layers: Dict[Tuple[str, str], str]    # (metal below, above): cut
    via_rules: ViaRules                       # one kind per cut
    #: cut: how far the metal below and the metal above reach past it
    enclosures: Dict[str, Tuple[float, float]]
    outline: Tuple[int, int]
    pad_mark: Optional[Tuple[int, int]]       # None: a carrier without wire-bond pads
    pad_metal: Tuple[int, int]                # under every landing pad
    grid_nm: int                              # every vertex drawn is on it
    #: method: the shapes its landing has (Landing), or None where the package
    #: is of 1.x; CarrierPackageRefused for a method the package does not list
    landing: Callable[[str], Optional[Landing]]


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
    """The tables of ``package``, or None for IntM4TM2, which the export draws
    with its own; CarrierPackageRefused when something is missing."""
    if package.id == CARRIER_TECHNOLOGY:
        return None
    if "routing" not in package.manifest:
        raise CarrierPackageRefused(
            "CARRIER_UNSUPPORTED_TECHNOLOGY",
            "the technology package %r under %s names no routing file, so the "
            "export does not know its metals and vias. Add the routing block to "
            "its technology.json." % (package.id, package.root))
    try:
        return _tables(package, layer_map)
    except CarrierPackageRefused:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CarrierPackageRefused(
            "PACKAGE_SCHEMA_INVALID", "the technology package under %s does not "
            "give what the export draws with: %s" % (package.root, exc)) from exc


def _length(entry, key, where, least_open=True):
    """``entry[key]`` in um: a finite number above 0, or from 0 on."""
    value = entry[key]
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or (least_open and value == 0)):
        raise ValueError("%s.%s is %r, not a length" % (where, key, value))
    return float(value)


def _names(entries, what):
    """The layer names of ``entries``, each once."""
    names = [entry["emitter_name"] for entry in entries]
    if len(set(names)) != len(names):
        raise ValueError("its routing file names a %s layer twice (%s)"
                         % (what, ", ".join(names)))
    return names


def _grid_nm(identity):
    """The manufacturing grid in nm, the unit the export draws in."""
    grid = 1000 * _length(identity, "manufacturing_grid_um", "identity")
    if round(grid) < 1 or not math.isclose(grid, round(grid), rel_tol=1e-9):
        raise ValueError("identity.manufacturing_grid_um is %r, not a whole number "
                         "of nm" % identity["manufacturing_grid_um"])
    return round(grid)


def _tables(package, layer_map) -> CarrierTables:
    variant = package.manifest["routing"]["default_variant"]
    routing = _read(package, "routing", "variants", variant, "path")
    name = {metal["abstract_name"]: metal["emitter_name"]
            for metal in routing["routing_layers"]}
    metals = _names(routing["routing_layers"], "metal")
    _names(routing["vias"], "via")
    via_layers, vias, enclosures = {}, {}, {}
    for via in routing["vias"]:
        cut = via["emitter_name"]
        via_layers[tuple(name[metal] for metal in via["connects"])] = cut
        enclosures[cut] = tuple(_length(via, key, cut, least_open=False) for key in
                                ("enclosure_bottom_um", "enclosure_top_um"))
        # The routed geometry has one landing for both metals, the larger.
        vias[cut] = ViaRule(_length(via, "min_cut_width_um", cut),
                            _length(via, "min_cut_spacing_um", cut),
                            max(enclosures[cut]))
    if not metals or list(via_layers) != list(zip(metals, metals[1:])):
        raise ValueError(
            "its routing file has the metals %s and vias between %s. It needs the "
            "metals from the bottom up, and in the same order one via from each "
            "metal to the next, written (below, above)"
            % (", ".join(metals), ", ".join("%s and %s" % pair for pair in via_layers)
               or "none"))
    for layer in metals + list(vias):
        layer_map.get_layer(layer)
    if package.top_metal() != metals[-1]:
        raise ValueError("the top metal is %s in its stack file and %s in its routing file"
                         % (package.top_metal(), metals[-1]))

    outline, pad_mark = _marks(package, layer_map)
    return CarrierTables(
        technology=package.id, metals=metals, via_layers=via_layers,
        enclosures=enclosures,
        via_rules=ViaRules(vias, large_space=0.0, large_above=0.0, metal_space={
            metal["emitter_name"]: _length(metal, "min_spacing_um", metal["emitter_name"])
            for metal in routing["routing_layers"]}),
        outline=outline, pad_mark=pad_mark,
        pad_metal=layer_map.get_layer(metals[-1]),
        grid_nm=_grid_nm(routing["identity"]), landing=package.landing)


def _marks(package, layer_map):
    """The layers of the outline and of the wire-bond pad mark; None for the mark of a
    carrier that describes no wire-bond pads."""
    profile = (package.manifest.get("external") or {}).get("default_profile")
    if profile is None and package.outline_layer is None:
        raise ValueError("no external.default_profile, whose gds_layers name the "
                         "outline and the pad mark")
    marks = (_read(package, "external", "wire_bond", "profiles", profile)["gds_layers"]
             if profile else {})
    # A profile's names may have a purpose after a dot; the package's outline_layer has none.
    boundary, pad_mark = (layer_map.get_layer(*name.split(".")) if name else None
                          for name in (marks.get("boundary"), marks.get("pad_mark")))
    outline = _stated_outline(package, layer_map) or boundary
    if outline is None:
        raise KeyError("boundary")
    return outline, pad_mark


def _stated_outline(package, layer_map):
    """The layer that the package's outline_layer names; None for a package of 1.x, which
    states none."""
    if package.outline_layer is None:
        return None
    try:
        return layer_map.get_layer(package.outline_layer)
    except KeyError:
        raise CarrierPackageRefused(
            "PACKAGE_LAYER_UNKNOWN",
            "The interposer package %s names %s as its outline_layer, and the layer sheet %s has "
            "no such layer. Correct outline_layer in the package, or the sheet. Nothing was "
            "written." % (package.id, package.outline_layer, layer_map.lyp_path)) from None


def check_outline(package, layer_map, drawn):
    """Refuse a package of IntM4TM2 whose outline is on another layer than ``drawn``,
    the one the PDK's own fill and seal ring read. A package of 1.x states none."""
    stated = _stated_outline(package, layer_map)
    if stated not in (None, drawn):
        raise CarrierPackageRefused(
            "PACKAGE_OUTLINE_LAYER",
            "The interposer package %s names %s (%d/%d) as the layer of its outline, but the "
            "cells of the PDK read the outline on %d/%d. They must be the same layer: correct "
            "the one that is wrong. Nothing was written."
            % ((package.id, package.outline_layer) + stated + drawn))
