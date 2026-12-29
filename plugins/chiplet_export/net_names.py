# SPDX-License-Identifier: GPL-3.0-or-later
"""The design's net names, as texts on the carrier's metal.

An LVS of the carrier takes the name of a net from a text on its metal. With a
device on a net the pads and the device terminals get such texts, and they come
from the design's own files: the bumps file, the I/O pad manifest, the .chiplet
and the record of the drawn devices. Never from the wires. A wire on the wrong
pad would carry its name along, and the LVS would have nothing to find.

A design whose devices are on no net gets no text: see :func:`read`.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

try:
    from .carrier_entries import carrier_components
except ImportError:  # run as a script beside its modules
    from carrier_entries import carrier_components

#: The second one says the shape of a landing that is no circle, which gives no name.
BUMPS_FORMATS = ("interposer_pnr.bumps", "interposer_pnr.bumps_shaped")
BUMPS_VERSION = 1

#: <board>_net_names.json, written only with an export that wrote names.
REPORT_SCHEMA = "adk-net-names"
REPORT_VERSION = "1.0.0"

#: The devices the router can connect, interposer-pnr's CONNECTED_DEVICES.
CONNECTED_DEVICES = ("cap_cmim", "tfr")

#: The purpose of the layer sheet that the LVS reads net names from.
NAME_PURPOSE = "text"

NOT_GIVEN = ("{chiplet} has devices on the carrier with a terminal on a net ({ids}). Give the "
             "export the bumps file of the run with --bumps; interposer-pnr bumps writes it.")
OTHER_BUMPS = ("{bumps} is not the bumps file the routed geometry was written from (sha256 "
               "{found}, the document binds {bound}). Give the export the bumps file of the "
               "same run.")
UNREADABLE = "{bumps} is not a bumps file this export can read: {reason}."
OTHER_KIND = ("The net {net} ends on {device}, and the flow does not connect a device of the kind "
              "{kind} yet. Take the device off the net.")
TWO_NETS = "{device}.{terminal} is on net {one} and on net {other}. A terminal has one net."
NO_TERMINAL = ("The net {net} ends on {device}.{terminal}, and the record of the drawn devices "
               "holds no such terminal in a form this export can read. It holds: {has}.")
OTHER_METAL = ("{device}.{terminal} is on {design} in the design and on {drawn} in the record of "
               "the drawn devices.")
NO_LAYER = "The carrier package's layer sheet names no {layer}. The export needs it for net names."
UNKNOWN_NET = "The {what} is on net {net}, which {chiplet} does not have."
NO_POINT = "{device}.{terminal} has no point on the manufacturing grid to put its net name on."


class NamesRefused(ValueError):
    """The names cannot be written; nothing may be drawn."""


class Name(NamedTuple):
    """One text: the net's name in the design, the metal it lies on, the place
    in database units, and what it names (bump, io_pad or device_terminal)."""

    layer: str
    net: str
    x: int
    y: int
    kind: str


def _nets(design) -> List[Tuple[str, List[Dict[str, Any]]]]:
    """(name, connections) of each net. The names as text, as interposer-pnr
    writes them; an entry of another form connects nothing."""
    def entries(owner, key):
        found = owner.get(key) if isinstance(owner, dict) else None
        return [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []
    return [(str(net.get("name")), entries(net, "connections"))
            for net in entries(design.get("netlist"), "nets")]


class Wired(NamedTuple):
    """The devices with a terminal on a net, {device: {terminal: net}}, and the
    bumps of the design."""

    nets: Dict[str, Dict[str, str]]
    bumps: List[Dict[str, Any]]


def read(design, design_path, drawing, bumps_path, bumps_sha256) -> Optional[Wired]:
    """What the names are written from, checked before anything is drawn. None
    for a design without a device on a net: then no name is written and no
    device is held against the wires. ``drawing`` is carrier_record.Drawing."""
    bumps = read_bumps(bumps_path, bumps_sha256) if bumps_path else None
    kinds = {str(c.get("id")): c.get("device") for c in carrier_components(design)}
    nets: Dict[str, Dict[str, str]] = {}
    metals = {}
    for name, ends in _nets(design):
        for end in ends:
            device, terminal = str(end.get("component")), end.get("pin")
            if device not in kinds:
                continue
            other = nets.setdefault(device, {}).setdefault(terminal, name)
            if other != name:
                raise NamesRefused(TWO_NETS.format(device=device, terminal=terminal,
                                                   one=other, other=name))
            metals[device, terminal] = end.get("layer")
    if not nets:
        return None
    if bumps is None:
        raise NamesRefused(NOT_GIVEN.format(chiplet=design_path, ids=", ".join(sorted(nets))))
    for (device, terminal), layer in metals.items():
        net, held = nets[device][terminal], drawing.terminals[device]
        if kinds[device] not in CONNECTED_DEVICES:
            raise NamesRefused(OTHER_KIND.format(net=net, device=device, kind=kinds[device]))
        if terminal not in held:
            raise NamesRefused(NO_TERMINAL.format(net=net, device=device, terminal=terminal,
                                                  has=", ".join(sorted(held)) or "none"))
        if layer is not None and layer != held[terminal][0]:
            raise NamesRefused(OTHER_METAL.format(device=device, terminal=terminal, design=layer,
                                                  drawn=held[terminal][0]))
    return Wired(nets, bumps)


def read_bumps(path, bound_sha256) -> List[Dict[str, Any]]:
    """The bumps of the file at ``path``, which must be the one the routed
    geometry binds by ``bound_sha256``."""
    def unreadable(reason):
        return NamesRefused(UNREADABLE.format(bumps=path, reason=reason))

    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise unreadable(exc.strerror) from None
    found = hashlib.sha256(data).hexdigest()
    if found != bound_sha256:
        raise NamesRefused(OTHER_BUMPS.format(bumps=path, found=found, bound=bound_sha256))
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        raise unreadable("it is not JSON") from None
    if not isinstance(document, dict) or document.get("format") not in BUMPS_FORMATS:
        raise unreadable("its format is not %s" % " or ".join(BUMPS_FORMATS))
    if document.get("version") != BUMPS_VERSION:
        raise unreadable("it has version %s, and this export reads version %s"
                         % (document.get("version"), BUMPS_VERSION))
    bumps, seen = document.get("bumps"), set()
    if not isinstance(bumps, list):
        raise unreadable("it has no list of bumps")
    for bump in bumps:
        if not (isinstance(bump, dict) and isinstance(bump.get("net"), str) and bump["net"]
                and isinstance(bump.get("component"), str)
                and all(isinstance(bump.get(key), (int, float)) and not isinstance(bump[key], bool)
                        and abs(bump[key]) < 10**6 for key in ("x_um", "y_um"))):
            raise unreadable("a bump has no net, component or place")
        # A pad's name repeats on a rail; its index does not.
        pad = bump["component"], bump.get("pad_index")
        if not isinstance(pad[1], (int, str)):
            raise unreadable("a pad of %s has no index" % pad[0])
        if pad in seen:
            raise unreadable("the pad %s of %s is listed twice" % (pad[1], pad[0]))
        seen.add(pad)
    return bumps


def collect(design, design_path, wired, terminals, io_pads, top_metal, *, dbu,
            grid) -> List[Name]:
    """Every name to write, sorted, so that equal designs give equal files.

    ``io_pads`` are the pads as placed, ``top_metal`` the metal that bumps land
    on and pads are drawn on, ``dbu`` in um and ``grid`` in dbu."""
    known = {name for name, _ends in _nets(design)}

    def on_grid(um):
        return int(round(um / dbu / grid)) * grid

    def of_design(net, what):
        if net not in known:
            raise NamesRefused(UNKNOWN_NET.format(what=what, net=net, chiplet=design_path))
        return net

    names = [Name(top_metal, of_design(bump["net"], "pad %s of %s" % (bump["pad_index"],
                                                                      bump["component"])),
                  on_grid(bump["x_um"]), on_grid(bump["y_um"]), "bump") for bump in wired.bumps]
    for pad in io_pads:
        net = pad.get("net")
        # The manifest writes a pad without a net with an empty name, or "None".
        if not net or (net == "None" and net not in known):
            continue
        names.append(Name(top_metal, of_design(net, "I/O pad %s" % pad.get("ref")),
                          on_grid(pad["x_um"]), on_grid(pad["y_um"]), "io_pad"))
    for device, ends in wired.nets.items():
        for terminal, net in ends.items():
            layer, region = terminals[device][terminal]
            point = _point_on(region, grid)
            if point is None:
                raise NamesRefused(NO_POINT.format(device=device, terminal=terminal))
            names.append(Name(layer, net, point.x, point.y, "device_terminal"))
    return sorted(names)


def _point_on(region, grid):
    """A point of the grid inside ``region``: the middle of its first shape, or
    of the first piece of it whose middle lies inside."""
    for polygon in sorted(region.each(), key=lambda p: (p.bbox().left, p.bbox().bottom)):
        for part in [polygon, *polygon.decompose_trapezoids()]:
            middle = part.bbox().center()
            middle.x, middle.y = (v // grid * grid for v in (middle.x, middle.y))
            if polygon.inside(middle):
                return middle
    return None


def layers(layer_map, metals) -> Dict[str, Tuple[int, int]]:
    """{metal: the layer its net names go on}. Taken as the sheet states it: a
    metal without one is refused, for a name on another layer names nothing."""
    found = {}
    for metal in metals:
        layer = "%s:%s" % (metal, NAME_PURPOSE)
        if layer not in layer_map.layers:
            raise NamesRefused(NO_LAYER.format(layer=layer.replace(":", ".")))
        found[metal] = layer_map.layers[layer]
    return found


def report(names: List[Name], layout_sha256: str) -> Dict[str, Any]:
    """What was written, by metal and kind. It holds no time and no path."""
    counts: Dict[Tuple[str, str], int] = {}
    for name in names:
        counts[name.layer, name.kind] = counts.get((name.layer, name.kind), 0) + 1
    return {"schema": REPORT_SCHEMA, "version": REPORT_VERSION,
            "layout": {"sha256": layout_sha256},
            "nets": len({name.net for name in names}),
            "names": [{"layer": layer, "kind": kind, "count": count}
                      for (layer, kind), count in sorted(counts.items())]}
