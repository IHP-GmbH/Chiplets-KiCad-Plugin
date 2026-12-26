# SPDX-License-Identifier: GPL-3.0-or-later
"""The via rules an export draws with, read from the interposer PDK.

One reader for every number the export takes from the PDK's DRC rules: the
size, space and enclosure of each via, the wider space large Via4 arrays need
(rule V4.b1), and the metal spaces the notch heal and the seal ring check use.
The file is the one the PDK's own decks read, so what is drawn and what is
checked cannot differ.

The export has no values of its own. A file or a value that is missing is
refused (ViaRulesRefused); nothing is guessed.

Standard library only.
"""

import json
import math
from pathlib import Path
from typing import Dict, NamedTuple, Optional, Tuple

#: The decks' rule values, under the root of OpenIntM4TM2. The technology
#: package does not name this file, so its place is stated here, once.
RULES_PATH = ("libs.tech", "klayout", "tech", "drc", "rule_decks",
              "interposer_tech_default.json")

#: The rule group of each cut layer.
KIND_OF_CUT = {"Via4": "Vn", "TopVia1": "TV1", "TopVia2": "TV2"}

#: The file's keys for (cut size, space, enclosure) of each group.
_VIA_KEYS = {"Vn": ("Vn_a", "Vn_b", "Vn_c1"),
             "TV1": ("TV1_a", "TV1_b", "TV1_d"),
             "TV2": ("TV2_a", "TV2_b", "TV2_d")}
#: The wider space, and the cuts per side above which it applies.
_LARGE_KEYS = ("Vn_b1", "Vn_b1_nr")
_METAL_KEYS = ("Mn_b", "TM1_b", "TM2_b")


class ViaRulesRefused(Exception):
    """The PDK's via rules cannot be read, so no via can be drawn."""


class ViaRule(NamedTuple):
    """One rule group, in um."""

    size: float
    space: float
    enclosure: float


class ViaRules(NamedTuple):
    """Every rule value the export draws with, lengths in um."""

    vias: Dict[str, ViaRule]
    #: Vn_b1: the space between Via4 cuts in one direction of a large array.
    large_space: float
    #: Vn_b1_nr: an array with more cuts than this on each side is large.
    large_above: float
    #: Minimum space of each metal group, by its key in the file.
    metal_space: Dict[str, float]

    def is_large(self, kind: str, k: int) -> bool:
        """Whether a k x k array of ``kind`` needs the wider space."""
        return kind == "Vn" and k > self.large_above

    def spaces(self, kind: str, k: int) -> Tuple[float, float]:
        """The space between the cuts of a k x k array, in x and in y. The
        wider one goes in x, where SG13G2's via_stack cell puts it."""
        space = self.vias[kind].space
        return (self.large_space if self.is_large(kind, k) else space, space)


def _is_positive(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def read_via_rules(pdk_root: Optional[str],
                   path: Optional[str] = None) -> ViaRules:
    """The rules from ``path``, else from the PDK at ``pdk_root``;
    ViaRulesRefused when they are not all there."""
    if path is None:
        if not pdk_root:
            raise ViaRulesRefused(
                "The interposer PDK was not found, so the via sizes and spaces "
                "are not known. Set INTERPOSER_PDK_ROOT to the root folder of "
                "the PDK.")
        path = str(Path(pdk_root).joinpath(*RULES_PATH))
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise ViaRulesRefused("Cannot read the via rules in %s: %s."
                              % (path, getattr(exc, "strerror", None) or exc)) from exc
    values = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(values, dict):
        values = {}
    needed = [key for keys in _VIA_KEYS.values() for key in keys]
    needed += _LARGE_KEYS + _METAL_KEYS
    bad = [key for key in needed if not _is_positive(values.get(key))]
    if bad:
        raise ViaRulesRefused(
            "%s has no valid value for %s. The export needs them to draw vias "
            "and has no values of its own." % (path, ", ".join(bad)))
    large_space, large_above = (values[key] for key in _LARGE_KEYS)
    return ViaRules(
        vias={kind: ViaRule(*(values[key] for key in keys))
              for kind, keys in _VIA_KEYS.items()},
        large_space=large_space, large_above=large_above,
        metal_space={key: float(values[key]) for key in _METAL_KEYS})
