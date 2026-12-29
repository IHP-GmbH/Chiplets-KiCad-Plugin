# SPDX-License-Identifier: GPL-3.0-or-later
"""What the export draws a carrier other than IntM4TM2 with, read from its
technology package.

The metals, the cuts between them and their rules come from the package's
routing file (its default variant), the layer numbers from the layer sheet of
the run, the outline and pad mark layers from the package's default wire-bond
profile, the metal under a landing pad from its stack file. IntM4TM2
(CARRIER_TECHNOLOGY) is drawn with the export's own tables and the rule file of
its decks (via_rules), and nothing here is read for it.

Everything a drawing needs is checked here, before anything is drawn: a cut or
a metal that is missing later would leave a layout without its vias.
"""

import json
import math
from typing import Dict, List, NamedTuple, Optional, Tuple

try:
    from .layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from .via_rules import ViaRule, ViaRules
except ImportError:  # Standalone worker script.
    from layer_map import CARRIER_TECHNOLOGY, CarrierPackageRefused
    from via_rules import ViaRule, ViaRules


class CarrierTables(NamedTuple):
    technology: str
    metals: List[str]                         # from the bottom up
    via_layers: Dict[Tuple[str, str], str]    # (metal below, above): cut
    via_rules: ViaRules                       # one kind per cut
    #: cut: how far the metal below and the metal above reach past it
    enclosures: Dict[str, Tuple[float, float]]
    outline: Tuple[int, int]
    pad_mark: Tuple[int, int]
    pad_metal: Tuple[int, int]                # under every landing pad
    grid_nm: int                              # every vertex drawn is on it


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

    external = package.manifest.get("external") or {}
    if not external.get("default_profile"):
        raise ValueError("no external.default_profile, whose gds_layers name the "
                         "outline and the pad mark")
    marks = _read(package, "external", "wire_bond", "profiles",
                  external["default_profile"])["gds_layers"]
    outline, pad_mark = (layer_map.get_layer(*marks[key].split("."))
                         for key in ("boundary", "pad_mark"))
    return CarrierTables(
        technology=package.id, metals=metals, via_layers=via_layers,
        enclosures=enclosures,
        via_rules=ViaRules(vias, large_space=0.0, large_above=0.0, metal_space={
            metal["emitter_name"]: _length(metal, "min_spacing_um", metal["emitter_name"])
            for metal in routing["routing_layers"]}),
        outline=outline, pad_mark=pad_mark,
        pad_metal=layer_map.get_layer(metals[-1]),
        grid_nm=_grid_nm(routing["identity"]))
