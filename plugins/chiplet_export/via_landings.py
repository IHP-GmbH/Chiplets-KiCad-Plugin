# SPDX-License-Identifier: GPL-3.0-or-later
"""The metal each via draws, held against the metal of every other net.

KiCad checks the pad the board shows. The export draws another one: the cut
array is rounded up to whole cuts, so its landing can be larger, and a via
stack has metal on every layer between its ends. Where that metal touches
another net the two merge into one polygon, which no space rule of a DRC deck
can report. So every landing is checked here, on the geometry about to be
written, against the tracks, the pads and the other landings.

Only the basic minimum space is checked; the wider space of wide metal is left
to the deck. No layer and no rule is named here: the caller gives both.
"""

from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

import klayout.db as db

#: <board>_via_check.json. Readers match both exactly.
REPORT_SCHEMA = "adk-via-check"
REPORT_VERSION = "1.1.0"


class ViaLandingRefused(Exception):
    """A via's metal touches another net, or is too close to it."""


class Landing(NamedTuple):
    """One via as drawn."""

    net: str
    x_um: float
    y_um: float
    #: Width and height of its pad on the board.
    pad_um: Tuple[float, float]
    #: Its metal per layer name, in database units, where it is drawn.
    metal: Dict[str, db.Region]


class Checked(NamedTuple):
    """What a check that refused nothing covered, and what it left open."""

    vias: int = 0
    #: Landings that join metal without a net to other such metal.
    unjudged: Tuple[Landing, ...] = ()
    #: Layers for which the technology states no minimum space.
    space_not_stated: Tuple[str, ...] = ()
    #: Centres, in um, of the pads whose net nothing names (see named_pads).
    unnamed_pads: Tuple[Tuple[float, float], ...] = ()

    def report(self, kind: str, judged_sha256: str, layout_sha256: str,
               board_check: dict) -> dict:
        """The machine-readable report. It holds no time and no path, so equal
        exports give equal bytes; the hashes tell a file left behind.

        ``board_check`` is what board_file.Compared.report() gave."""
        not_judged = [
            {"reason": reason, "count": len(places),
             "first": {"x_um": round(places[0][0], 6),
                       "y_um": round(places[0][1], 6)}}
            for reason, places in (
                ("metal_without_net", [(one.x_um, one.y_um)
                                       for one in self.unjudged]),
                ("pad_not_named", self.unnamed_pads))
            if places] + board_check["not_judged"]
        return {"schema": REPORT_SCHEMA, "version": REPORT_VERSION,
                "judged": {"kind": kind, "sha256": judged_sha256},
                "layout": {"sha256": layout_sha256},
                "vias_checked": self.vias, "not_judged": not_judged,
                "space_not_stated": list(self.space_not_stated),
                "board_file": board_check["board_file"]}


def named_pads(pads: db.Region,
               *markers) -> Tuple[Dict[str, db.Region], db.Region]:
    """The pads of one layer per net, and those without one.

    ``pads`` is the metal that is neither a track nor a via. Each of
    ``markers`` is {net: what marks its pads}, as db.Texts or db.Region, the
    surest first: a piece belongs to the nets of the first one that meets it.
    A piece that none meets is held against nothing.
    """
    found: Dict[str, db.Region] = {}
    rest = pads.merged()
    for nets in markers:
        named = db.Region()
        for net, marker in nets.items():
            pieces = rest.interacting(marker)
            if not pieces.is_empty():
                found[net] = found.get(net, db.Region()) + pieces
                named += pieces
        rest -= named
    return found, rest


def gap(metal: db.Region, other: db.Region, limit: int) -> Optional[int]:
    """How far apart two regions are: 0 where they touch, None from ``limit``
    on (all in database units; with a limit of 0 only a touch counts)."""
    if not (metal.sized(1) & other).is_empty():
        return 0
    pairs = metal.separation_check(other, limit, False, db.Metrics.Euclidian) if limit else None
    if pairs is None or pairs.is_empty():
        return None
    # distance() rounds, and the check is strict.
    return min(limit - 1, *(pair.distance() for pair in pairs.each()))


def _text(landing: Landing, layer: str, other: str, distance: int,
          space_um: Optional[float], dbu: float) -> str:
    box = landing.metal[layer].bbox()
    size = (box.width() * dbu, box.height() * dbu)
    larger = any(drawn > pad + dbu / 2
                 for drawn, pad in zip(size, landing.pad_um))
    where = ("In the layout, the via of net %s at (%.3f, %.3f) um "
             % (landing.net, landing.x_um, landing.y_um))
    if not distance:
        what = "touches net %s on %s." % (other, layer)
    else:
        what = ("is %.3f um from net %s on %s, and the interposer PDK asks for "
                "at least %g um." % (distance * dbu, other, layer, space_um))
    return (where + what + " Its metal there is %.3f x %.3f um%s. Move the "
            "track or pad of %s away, or use a smaller via."
            % (size + (", larger than its pad on the board" if larger else "",
                       other)))


def check(landings: List[Landing], metal: Dict[Tuple[str, str], db.Region],
          dbu: float, space_um: Callable[[str], Optional[float]], *,
          technology: str, notice: Callable[[str], None],
          no_net: Optional[str] = None) -> Checked:
    """Refuse (ViaLandingRefused) a landing that touches another net's metal
    or is closer to it than the layer's minimum space.

    ``metal`` is the tracks and pads per (layer, net). ``space_um`` gives a
    layer's minimum space, or None where the technology states none: then only
    a touch is refused, and ``notice`` says so once for the layer. Every fault
    is listed, one per via, layer and other net, and two landings once.

    ``no_net`` is the name that stands for copper without a net. Such copper
    is refused against a net like any other, but not against its like: the
    landings that touch some are returned as not judged.

    Cost: per layer, one interaction search over all metal of the layer.
    """
    layers = sorted({layer for landing in landings for layer in landing.metal})
    faults = []
    unjudged = set()
    space_not_stated = []
    for layer in layers:
        space = space_um(layer)
        if space is None:
            space_not_stated.append(layer)
            notice("The technology %s states no minimum space for %s. The "
                   "export checked that no via touches another net there. It "
                   "did not check the space between them." % (technology, layer))
        limit = 0 if space is None else int(round(space / dbu))
        here = [(index, landing) for index, landing in enumerate(landings)
                if layer in landing.metal]
        # Every net's metal as shapes of one container, its net as property,
        # so one box search finds the few that are near a landing.
        shapes = db.Shapes()
        owners: List[Tuple[str, Optional[int]]] = []

        def add(region, owner):
            owners.append(owner)
            for polygon in region.each():
                shapes.insert(polygon, len(owners) - 1)
        for (name, net), region in sorted(metal.items(), key=lambda kv: kv[0]):
            if name == layer:
                add(region.merged(), (net, None))
        for index, landing in here:
            add(landing.metal[layer].merged(), (landing.net, index))

        for index, landing in here:
            own = landing.metal[layer].merged()
            reach = own.bbox().enlarged(limit + 1, limit + 1)
            near: Dict[Tuple[str, Optional[int]], db.Region] = {}
            for shape in shapes.each_touching(reach):
                net, other = owners[shape.prop_id]
                if net == landing.net == no_net and other != index and not (
                        own.sized(1) & db.Region(shape.polygon)).is_empty():
                    unjudged.add(index)
                if net == landing.net or (other is not None and other < index):
                    continue
                near.setdefault((net, other), db.Region()).insert(shape.polygon)
            worst: Dict[str, int] = {}
            for (net, _other), region in sorted(
                    near.items(), key=lambda kv: (kv[0][0], kv[0][1] or -1)):
                distance = gap(own, region, limit)
                if distance is not None:
                    worst[net] = min(distance, worst.get(net, distance))
            for net, distance in sorted(worst.items()):
                faults.append(_text(landing, layer, net, distance, space, dbu))
    if faults:
        raise ViaLandingRefused("\n".join(faults))
    return Checked(len(landings), tuple(landings[i] for i in sorted(unjudged)),
                   tuple(space_not_stated))
