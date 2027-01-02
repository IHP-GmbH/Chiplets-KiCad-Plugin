# SPDX-License-Identifier: GPL-3.0-or-later
"""The devices of a carrier as packaging-flow device-geometry drew them.

The export places the cells of that drawing as they are and draws none itself.
:func:`read` holds the record of the drawing against the cells file, the
carrier package and the design before the export writes anything. Each refusal
is a :class:`RecordRefused`, whose text says what to do.
"""

import hashlib
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

try:
    from . import carrier_devices, layer_map
    from .carrier_entries import carrier_components, carrier_ids
    from .die_outline_gds import ASSEMBLY_DBU
except ImportError:  # run as a script beside its modules
    import carrier_devices
    import layer_map
    from carrier_entries import carrier_components, carrier_ids
    from die_outline_gds import ASSEMBLY_DBU

RECORD_FORMAT, RECORD_VERSION = "packaging_flow.device_geometry", 1
AGAIN = "Run packaging-flow device-geometry again with --cells-out"

NOT_GIVEN = ("{chiplet} has devices on the carrier ({ids}). Give the export their drawing with "
             "--carrier-devices and --carrier-cells; packaging-flow device-geometry writes both "
             "files.")
UNREADABLE = "{record} is not a device-geometry record this export can read: {reason}."
HOLDS_ERROR = ("{record} holds an error, not drawn devices: {error}. Correct it, then run "
               "packaging-flow device-geometry again with --cells-out.")
NO_CELLS = "{record} holds no drawn cells. " + AGAIN + "."
OTHER_CELLS = ("{gds} is not the file that was written together with {record}. " + AGAIN
               + ", and give the export both files of that run.")
OTHER_PACKAGE = ("{record} was drawn with another carrier package, or another version of it, than "
                 "the one this export uses ({folder}). " + AGAIN + ".")
OTHER_DEVICES = ("The devices on the carrier in {chiplet} are not those in {record}: {id} {how}. "
                 + AGAIN + " on the current file.")
LISTED_TWICE = ("{chiplet} lists the device {id} more than once. Give each device its own id, then "
                "run packaging-flow device-geometry again with --cells-out.")
NO_POSITION = ("The device {id} on the carrier has no position. Give it one (at: x and y) in the "
               ".chiplet file.")
OFF_GRID = ("The device {id} on the carrier, at {x}, {y} um, would have corners off the "
            "manufacturing grid of {grid} um. The nearest position on the grid is {nx}, {ny} um.")

#: Two lengths closer than this, in um, are one: a coordinate that a tool
#: computed carries float noise.
SAME_UM = 1e-9
#: KLayout's coordinates have 32 bits; a sum of two within these still fits.
MOST_UM, MOST_DBU = 10**6, 2**30


class RecordRefused(ValueError):
    """The record, the cells or the design do not fit; nothing may be drawn."""


class Drawing(NamedTuple):
    """The drawn cells as a KLayout layout, and of each device the id, the
    name of its cell and the KLayout transformation that places it; and
    {device: {terminal: (metal, its shapes where the device is placed)}}."""
    layout: Any
    placed: List[Tuple[str, str, Any]]
    terminals: Dict[str, Dict[str, Tuple[str, Any]]]


def not_given(design, design_path) -> Optional[str]:
    """The refusal of a ``design`` with carrier devices when the export has no
    drawing of them; None when it has no such device."""
    ids = carrier_ids(design)
    return NOT_GIVEN.format(chiplet=design_path, ids=", ".join(ids)) if ids else None


def read(record_path, gds_path, design, design_path, package) -> Optional[Drawing]:
    """The drawing at ``record_path`` and ``gds_path``, held against
    ``design``, the .chiplet read from ``design_path``, and ``package``, the
    carrier package the export uses. None when neither has a device; then
    there is no cells file."""
    def unreadable(reason):
        return RecordRefused(UNREADABLE.format(record=record_path, reason=reason))

    import klayout.db as db

    record = _document(record_path, unreadable)
    devices = record["devices"]
    _compare(design, design_path, devices, record_path)
    if not devices:
        return None
    if record["cells_sha256"] is None:
        raise RecordRefused(NO_CELLS.format(record=record_path))
    if record["cells_sha256"] != _sha256(gds_path):
        raise RecordRefused(OTHER_CELLS.format(gds=gds_path, record=record_path))
    manifest = Path(package.root).joinpath(*layer_map.PACKAGE_MANIFEST)
    if record["package_manifest_sha256"] != _sha256(manifest):
        raise RecordRefused(OTHER_PACKAGE.format(record=record_path, folder=package.root))
    if abs(record["dbu_um"] - float(ASSEMBLY_DBU)) > SAME_UM:
        raise unreadable("its database unit is %s um, the carrier's %s um"
                         % (_plain(record["dbu_um"]), ASSEMBLY_DBU))
    layout = db.Layout()
    layout.read(str(gds_path))
    placed = []
    for device in devices:
        name = device.get("cell")
        cell = layout.cell(name) if isinstance(name, str) else None
        if cell is None or _extent(cell) != device["extent_dbu"]:
            raise unreadable("the device %s has no usable cell" % device["id"])
        placed.append((device["id"], name, _placement(device, record["grid_dbu"])))
    terminals = {device["id"]: _terminals(device, turn)
                 for device, (_, _, turn) in zip(devices, placed)}
    return Drawing(layout, placed, terminals)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _number(value):
    """A length in um. What is not finite is not below the limit either."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and abs(value) < MOST_UM)


def _whole(value, count):
    return (isinstance(value, list) and len(value) == count
            and all(isinstance(v, int) and not isinstance(v, bool) and abs(v) < MOST_DBU
                    for v in value))


def _document(path, unreadable):
    """The record at ``path``, its form checked as far as it is used here."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise unreadable(exc.strerror) from None
    except (ValueError, RecursionError):
        raise unreadable("it is not JSON") from None
    if not isinstance(record, dict) or record.get("format") != RECORD_FORMAT:
        raise unreadable("its format is not %s" % RECORD_FORMAT)
    if record.get("version") != RECORD_VERSION:
        raise unreadable("it has version %s, and this export reads version %d"
                         % (record.get("version"), RECORD_VERSION))
    error = record.get("error")
    if error is not None:
        said = error.get("message") if isinstance(error, dict) else error
        raise RecordRefused(HOLDS_ERROR.format(record=path, error=str(said).rstrip(". \n")))
    for key in ("cells_sha256", "package_manifest_sha256"):
        if key not in record:
            raise unreadable("it has no %s" % key)
    devices = record.get("devices")
    if not isinstance(devices, list):
        raise unreadable("it has no list of devices")
    if devices and not (_number(record.get("dbu_um")) and record["dbu_um"] > 0):
        raise unreadable("it has no dbu_um")
    if devices and not (_whole([record.get("grid_dbu")], 1) and record["grid_dbu"] > 0):
        raise unreadable("it has no grid_dbu")
    seen = set()
    for device in devices:
        ident = device.get("id") if isinstance(device, dict) else None
        if not isinstance(ident, str):
            raise unreadable("a device has no id")
        if ident in seen:
            raise unreadable("%s is listed more than once" % ident)
        seen.add(ident)
        placed = device.get("placement")
        for key, good in (
                ("device", isinstance(device.get("device"), str)),
                ("params", isinstance(device.get("params"), dict)),
                ("extent_dbu", _whole(device.get("extent_dbu"), 4)),
                ("centre_dbu", _whole(device.get("centre_dbu"), 2)),
                ("placement", isinstance(placed, dict) and _at_or_none(placed.get("at")))):
            if not good:
                raise unreadable("the device %s has no usable %s" % (ident, key))
        if (placed.get("rotation") or 0) not in carrier_devices.TURNS:
            raise unreadable("the device %s is turned by %s degrees; only 0, 90, 180 and 270 "
                             "are possible" % (ident, placed["rotation"]))
    return record


def _at_or_none(value):
    return value is None or (isinstance(value, list) and len(value) == 2
                             and all(map(_number, value)))


def _compare(design, design_path, devices, record_path):
    """Refuse a design whose carrier devices are not the drawn ones."""
    components = carrier_components(design)
    ids = carrier_ids(design)
    placed = dict(zip(ids, components))
    drawn = {device["id"]: device for device in devices}

    def refuse(ident, how):
        raise RecordRefused(OTHER_DEVICES.format(chiplet=design_path, record=record_path,
                                                 id=ident, how=how))

    for ident in ids:
        if ids.count(ident) > 1:
            raise RecordRefused(LISTED_TWICE.format(chiplet=design_path, id=ident))
        if ident not in drawn:
            refuse(ident, "is only in the .chiplet file")
    for ident in drawn:
        if ident not in placed:
            refuse(ident, "is only in the record")
    for ident, component in placed.items():
        device = drawn[ident]
        if component.get("device") != device["device"]:
            refuse(ident, "is another device")
        # Both state every parameter, the package's defaults filled in.
        params = _mapping(component.get("params"))
        for name in sorted({*params, *device["params"]}):
            if (name not in params or name not in device["params"]
                    or params[name] != device["params"][name]):
                refuse(ident, "has another value of %s" % name)
        position = _mapping(component.get("position"))
        here = [position.get("x"), position.get("y")]
        if not all(map(_number, here)):
            raise RecordRefused(NO_POSITION.format(id=ident))
        at = device["placement"].get("at")
        if at is None or any(abs(a - b) > SAME_UM for a, b in zip(at, here)):
            refuse(ident, "is at another position")
        turn = component.get("rotation") or {}
        if not isinstance(turn, dict) or (turn.get("z") or 0) != (
                device["placement"].get("rotation") or 0):
            refuse(ident, "is turned differently")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _extent(cell):
    """The box of a cell's shapes, as the record states it: texts left out."""
    import klayout.db as db
    box = db.Box()
    for index in cell.layout().layer_indexes():
        box += db.Region(cell.begin_shapes_rec(index)).bbox()
    return [box.left, box.bottom, box.right, box.top]


def _outlines(polygons):
    return isinstance(polygons, list) and all(
        isinstance(polygon, list) and len(polygon) > 2
        and all(_whole(point, 2) for point in polygon) for polygon in polygons)


def _terminals(device, turn):
    """The terminals of a device, turned and moved with it. One the record
    states in no usable form is left out; who needs it refuses."""
    import klayout.db as db
    found = {}
    for name, drawn in _mapping(device.get("terminals")).items():
        layer, polygons = (_mapping(drawn).get(key) for key in ("layer", "polygons_dbu"))
        if isinstance(layer, str) and polygons and _outlines(polygons):
            region = db.Region([db.Polygon([db.Point(*point) for point in polygon])
                                for polygon in polygons])
            found[name] = layer, region.transformed(turn)
    return found


def _plain(value):
    """``value`` in full, without an exponent or zeros at its end."""
    return format(Decimal(str(value)).normalize(), "f")


def _placement(device, grid):
    """The transformation that places a device; refused when its drawn corners
    are not on the grid. The corner is judged and not the position: turned by
    90 degrees, a device whose sides differ by an odd number of grid steps has
    its corners elsewhere."""
    import klayout.db as db
    centre, at = device["centre_dbu"], device["placement"]["at"]
    rotation = device["placement"].get("rotation") or 0
    low = carrier_devices.placement(centre, (0, 0), rotation).trans(
        db.Box(*device["extent_dbu"])).p1
    near = []
    for value, corner in zip(at, (low.x, low.y)):
        steps = (Decimal(repr(value)) / ASSEMBLY_DBU + corner) / grid
        near.append(int(steps.to_integral_value(ROUND_HALF_UP)) * grid - corner)
    if any(abs(float(n * ASSEMBLY_DBU) - value) > SAME_UM for n, value in zip(near, at)):
        raise RecordRefused(OFF_GRID.format(
            id=device["id"], x=_plain(at[0]), y=_plain(at[1]),
            grid=_plain(grid * ASSEMBLY_DBU),
            nx=_plain(near[0] * ASSEMBLY_DBU), ny=_plain(near[1] * ASSEMBLY_DBU)))
    return carrier_devices.placement(centre, near, rotation)
