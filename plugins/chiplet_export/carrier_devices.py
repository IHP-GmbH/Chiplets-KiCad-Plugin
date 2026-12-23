# SPDX-License-Identifier: GPL-3.0-or-later
"""The cells of the devices a source places on its carrier, and their geometry.

:func:`device_cells` draws each device entry with the cell library of the
carrier's technology package and reads from the drawn cell everything else
that needs its shape: extent, terminals, the polygons of each layer. No device
and no technology is named here; the package's ``carrier_devices`` rows name
the library, the cell, the parameters and the terminals.

The drawing runs in a child process (this file, started as a script), so that
the package's library shares no module, no KLayout folder and no registered
name with the caller. Whether a value is one the device takes is judged by the
package's own check, which the caller runs first.

All coordinates are integers in database units, in the cell's own frame.
:func:`placement` puts that frame on the carrier.
"""

import argparse
import contextlib
import hashlib
import importlib
import inspect
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

if __package__:
    from .layer_map import PACKAGE_MANIFEST, CarrierPackage, CarrierPackageRefused, LayerMap
else:
    from layer_map import PACKAGE_MANIFEST, CarrierPackage, CarrierPackageRefused, LayerMap

#: How long the drawing of all entries may take, in seconds.
TIMEOUT_S = 120
#: What the caller's environment may not decide about the cells. Without
#: PYTHONSAFEPATH the process finds this file's own folder by itself.
_NOT_PASSED_ON = ("KLAYOUT_PATH", "KLAYOUT_HOME", "KLAYOUT_LYP_FILE",
                  "PYTHONPATH", "PYTHONHOME", "PYTHONSAFEPATH")
#: How this file is started as the drawing process, and where that keeps what
#: the cell library prints.
DRAW, SAID = "--draw", "said.txt"
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


#: What is at fault for each kind of refusal: the source entry, the carrier
#: package, or the drawing process.
FAULTS = {
    **dict.fromkeys(("unknown_device", "unknown_param", "not_a_number", "not_whole",
                     "cell_failed", "cell_empty"), "entry"),
    **dict.fromkeys(("grid", "package_file", "fixed_and_settable", "no_pin_layer", "no_cell",
                     "library_not_loaded", "library_not_registered", "library_outside",
                     "param_not_in_cell", "param_ignored", "no_pin", "shared_pin"), "package"),
    **dict.fromkeys(("process_died", "process_hung"), "process"),
}


class DeviceRefused(ValueError):
    """The devices cannot be drawn. ``kind`` is one fixed word for each cause
    and ``fault`` what :data:`FAULTS` blames for it, so that a caller never
    reads the sentence. ``message`` is the sentence without the entry. ``entry`` is the id of the
    source entry that was being drawn, None when it was none. ``log`` is what
    a drawing process that did not answer had printed."""

    def __init__(self, kind, message, entry=None, log=""):
        super().__init__(message)
        self.kind, self.fault = kind, FAULTS[kind]
        self.message, self.entry, self.log = message, entry, log

    def __str__(self):
        return self.message if self.entry is None else 'Entry "%s": %s' % (self.entry, self.message)


def device_cells(package_root, entries, gds_path, *, library):
    """Draw ``entries`` and write their cells to ``gds_path``; returns the
    record of their geometry.

    An entry has an ``id``, a ``device`` and its ``params``. Entries that ask
    for the same drawing share one cell, named in the record's ``cell``.
    ``library`` says how the package's cells are loaded, until the package
    does: ``module``, the file whose import registers them, and ``path``, the
    folders that import needs, both relative to the package root.

    :class:`DeviceRefused` when any entry cannot be drawn; nothing is written
    then. No entry gives an empty list, and starts nothing.
    """
    root = Path(package_root)
    manifest = json.loads(root.joinpath(*PACKAGE_MANIFEST).read_text(encoding="utf-8"))
    package = CarrierPackage(str(root), manifest)
    grid_dbu = _grid_dbu(manifest)
    record = {"cell_library": None, "dbu_um": manifest["dbu_um"], "grid_dbu": grid_dbu,
              "devices": []}
    if entries:
        requests = [_request(manifest.get("carrier_devices", {}), entry) for entry in entries]
        drawn = _in_child(gds_path, {
            "root": str(root), "library": library, "requests": requests,
            "dbu_um": record["dbu_um"], "grid_dbu": record["grid_dbu"],
            "lyp": _layer_file(package, "lyp"), "lyt": _layer_file(package, "lyt")})
        record.update(drawn)
    record["geometry_sha256"] = _sha256([
        {"id": device["id"], "extent_dbu": device["extent_dbu"],
         "centre_dbu": device["centre_dbu"],
         "terminals": {name: [terminal["layer"], terminal["sha256"]]
                       for name, terminal in device["terminals"].items()},
         "layers": {name: [layer["box_dbu"], layer["sha256"]]
                    for name, layer in device["layers"].items()}}
        for device in sorted(record["devices"], key=lambda device: device["id"])])
    # A terminal states its shapes, so its hash only served the one of the record.
    for device in record["devices"]:
        for terminal in device["terminals"].values():
            del terminal["sha256"]
    return record


def placement(centre_dbu, at_dbu, rotation):
    """The KLayout transformation that puts a cell on the carrier: a turn by
    ``rotation`` degrees, counterclockwise, about its centre, then that point
    moved to ``at_dbu``."""
    import klayout.db as db
    return (db.Trans(rotation // 90, False, db.Vector(*at_dbu))
            * db.Trans(-db.Vector(*centre_dbu)))


def place_cells(parent, gds_path, devices):
    """Copy the cells of ``gds_path`` beside ``parent``, a KLayout cell, and
    place them in it. ``devices`` are the record's, each with a ``placement``:
    ``at`` in um and ``rotation``. The shapes are copied as they were drawn,
    so no cell library is asked again."""
    import klayout.db as db
    layout, drawn = parent.layout(), db.Layout()
    drawn.read(str(gds_path))
    if abs(drawn.dbu - layout.dbu) > 1e-9:
        raise ValueError("%s has the database unit %g um, the carrier %g um"
                         % (gds_path, drawn.dbu, layout.dbu))
    copies = {}
    for device in devices:
        name, place = device["cell"], device["placement"]
        at = [Decimal(repr(value)) / Decimal(repr(layout.dbu)) for value in place["at"]]
        if any(value != int(value) for value in at):
            raise ValueError("%s at %s um is between two database units" % (device["id"], place["at"]))
        if name not in copies:
            copies[name] = layout.create_cell(name)
            copies[name].copy_shapes(drawn.cell(name))
        parent.insert(db.CellInstArray(
            copies[name].cell_index(),
            placement(device["centre_dbu"], [int(value) for value in at], place["rotation"] or 0)))


def _layer_file(package, key):
    try:
        return package.member("layer_properties", key)
    except CarrierPackageRefused as refused:
        raise DeviceRefused("package_file", str(refused)) from None


def _grid_dbu(manifest):
    for key in ("dbu_um", "manufacturing_grid_um"):
        if manifest.get(key) is None:
            raise DeviceRefused("grid", "The carrier package does not state %s." % key)
    grid, dbu = (Decimal(str(manifest[key])) for key in ("manufacturing_grid_um", "dbu_um"))
    if grid <= 0 or grid % dbu:
        raise DeviceRefused(
            "grid",
            "The manufacturing grid %g um is not a whole number of database units (%g um)."
            % (grid, dbu))
    return int(grid / dbu)


def _request(rows, entry):
    """What the child draws for ``entry``: its row, and its parameters as the
    cell takes them."""
    ident, device, given = entry["id"], entry["device"], entry.get("params") or {}
    row = rows.get(device)
    if row is None:
        raise DeviceRefused(
            "unknown_device",
            'the carrier package has no device "%s". It has: %s.'
            % (device, ", ".join(sorted(rows)) or "none"), ident)
    fixed = row["pcell"].get("fixed", {})
    for name in row["params"]:
        if name in fixed:
            raise DeviceRefused(
                "fixed_and_settable",
                'The carrier package both fixes "%s" for the device "%s" and lets an entry set'
                ' it.' % (name, device))
    for name in given:
        if name not in row["params"]:
            raise DeviceRefused(
                "unknown_param",
                'the device "%s" has no parameter "%s". It has: %s.'
                % (device, name, ", ".join(sorted(row["params"])) or "none"), ident)
    params, args, said, others = {}, dict(fixed), [], {}
    for name, rule in row["params"].items():
        value = params[name] = given.get(name, rule["default"])
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value):
            raise DeviceRefused(
                "not_a_number",
                '"%s" must be a number, but is %s.' % (name, value), ident)
        if rule["unit"] == "count":
            if value != int(value):
                raise DeviceRefused(
                    "not_whole",
                    '"%s" must be a whole number, but is %s.' % (name, value), ident)
            value = args[name] = int(value)
            said.append("%s %d" % (name, value))
            tried = _within(rule, value, [value + 1, value - 1 if value > 1 else value + 2])
            others[name] = {"own": str(value), "unit": "",
                            "tried": [[other, str(other)] for other in tried]}
        else:
            # The cell reads a length as text with its unit, as the layout
            # tool's own dialog hands it over.
            value = Decimal(repr(value))
            args[name] = _length(value)
            said.append("%s %s um" % (name, _plain(value)))
            tried = _within(rule, value,
                            [value * 2, value / 2] if value else [Decimal(1), Decimal(2)])
            others[name] = {"own": _plain(value), "unit": " um",
                            "tried": [[_length(other), _plain(other)] for other in tried]}
    return {"id": ident, "device": device, "params": params, "args": args,
            "library": row["pcell"]["library"], "pcell": row["pcell"]["cell"],
            "size": ", ".join(said), "others": others,
            "terminals": {name: terminal["layer"] for name, terminal in row["terminals"].items()}}


def _plain(number):
    return format(number.normalize(), "f")


def _length(number):
    return _plain(number) + "u"


def _within(rule, value, others):
    """``others`` moved into the range the row allows, without ``value``;
    empty when the row allows only that one."""
    low, high = (None if rule.get(key) is None else Decimal(str(rule[key]))
                 for key in ("min", "max"))
    moved = []
    for other in others:
        if low is not None and other < low:
            other = low
        if high is not None and other > high:
            other = high
        other = type(value)(other)
        if other != value and other not in moved:
            moved.append(other)
    return moved


def _listed(values):
    *first, last = map(str, values)
    return "%s and %s" % (", ".join(first), last) if first else last


def _in_child(gds_path, job):
    """Run ``job`` in the drawing process; what it drew, or its refusal."""
    def failed(kind, how):
        printed = [file.read_text(encoding="utf-8", errors="replace")
                   for file in (work / "log.txt", work / SAID) if file.exists()]
        return DeviceRefused(kind, "The carrier devices could not be drawn: the drawing process "
                             "%s." % how, log="".join(printed))

    gds_path = Path(gds_path).absolute()
    with tempfile.TemporaryDirectory(prefix="carrier-devices-") as folder:
        work = Path(folder)
        job = dict(job, gds=str(work / "cells.gds"), answer=str(work / "answer.json"))
        (work / "job.json").write_text(json.dumps(job), encoding="utf-8")
        env = {name: value for name, value in os.environ.items()
               if name not in _NOT_PASSED_ON}
        env.update(KLAYOUT_HOME=str(work / "klayout"), TMPDIR=folder, PYTHONUTF8="1")
        with open(work / "log.txt", "wb") as printed:
            try:
                ran = subprocess.run([sys.executable, "-B", os.path.abspath(__file__),
                                      DRAW, str(work / "job.json")],
                                     stdin=subprocess.DEVNULL, stdout=printed,
                                     stderr=subprocess.STDOUT, env=env, timeout=TIMEOUT_S)
            except subprocess.TimeoutExpired:
                raise failed("process_hung", "did not end within %g s" % TIMEOUT_S) from None
        if ran.returncode != 0:
            raise failed("process_died", "ended with exit code %d" % ran.returncode)
        answer = json.loads((work / "answer.json").read_text(encoding="utf-8"))
        if "refused" in answer:
            raise DeviceRefused(**answer["refused"])
        gds_path.write_bytes((work / "cells.gds").read_bytes())
    return answer


def _sha256(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# The drawing process: from here to _draw_job, everything runs only there.

def _child(job):
    """Draw every request of ``job`` and write the layout; the answer."""
    import klayout.db as db

    sheet = LayerMap(job["lyp"])
    names = {pair: "%s.%s" % tuple(key.split(":", 1))
             for key, pair in sheet.layers.items() if ":" in key}
    for request in job["requests"]:
        for terminal, layer in request["terminals"].items():
            if "%s:pin" % layer not in sheet.layers:
                raise DeviceRefused(
                    "no_pin_layer",
                    'The layer sheet %s has no layer "%s.pin", which the device "%s" needs for'
                    ' its terminal "%s".' % (job["lyp"], layer, request["device"], terminal))
    technology = db.Technology.technology_from_xml(Path(job["lyt"]).read_text(encoding="utf-8"))
    db.Technology.create_technology(technology.name).assign(technology)
    module = _load_library(job["root"], job["library"], Path(job["answer"]).with_name(SAID))

    out = db.Layout()
    out.dbu = job["dbu_um"]
    devices, files = [], set()
    for request in job["requests"]:
        library = _registered(module, job["root"], request)
        files.add(inspect.getfile(type(library)))
        name = "%s_%s" % (request["pcell"], _sha256([request["library"], request["args"]])[:12])
        layout, drawn = _draw(library, request, job)
        # What is wrong with the drawing itself is said first.
        geometry = _geometry(layout, drawn, request, sheet, names, job["grid_dbu"])
        if out.cell(name) is None:
            _check_followed(library, request, job, _shapes(layout, drawn))
            out.create_cell(name).copy_shapes(drawn)
        devices.append(dict({"id": request["id"], "device": request["device"],
                             "params": request["params"], "cell": name}, **geometry))
    options = db.SaveLayoutOptions()
    options.format = "GDS2"
    options.gds2_write_timestamps = False
    out.write(job["gds"], options)
    return {"cell_library": os.path.realpath(sorted(files)[0]), "devices": devices}


@contextlib.contextmanager
def _printed(path):
    """Everything this process prints meanwhile, compiled code included, in
    the list that is given; the list is filled at the end."""
    lines = []
    sys.stdout.flush()
    sys.stderr.flush()
    kept = os.dup(1), os.dup(2)
    with open(path, "w+b") as said:
        os.dup2(said.fileno(), 1)
        os.dup2(said.fileno(), 2)
        try:
            yield lines
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for number, descriptor in enumerate(kept, 1):
                os.dup2(descriptor, number)
                os.close(descriptor)
            said.seek(0)
            text = _COLOUR.sub("", said.read().decode("utf-8", "replace"))
            lines.extend(line.strip() for line in text.splitlines() if line.strip())


def _load_library(root, library, said):
    """Import the package's cell library, which registers it; its file."""
    module = Path(root) / library["module"]
    package = module.parent if module.name == "__init__.py" else module.with_suffix("")
    sys.path[0:0] = [str(package.parent)] + [str(Path(root) / folder)
                                             for folder in library["path"]]
    try:
        with _printed(said):
            importlib.import_module(package.name)
    except (Exception, SystemExit) as exc:
        raise DeviceRefused(
            "library_not_loaded",
            "The cell library %s cannot be loaded: %s: %s" % (module, type(exc).__name__, exc))
    return module


def _registered(module, root, request):
    """The registered library that ``request`` names, taken from the package
    itself and from nowhere else."""
    import klayout.db as db
    found = [library for library in map(db.Library.library_by_id, db.Library.library_ids())
             if library.name() == request["library"]]
    if not found:
        raise DeviceRefused(
            "library_not_registered",
            'The cell library %s was loaded, but it did not register the library "%s" that the'
            ' device "%s" names.' % (module, request["library"], request["device"]))
    library = found[-1]
    file = os.path.realpath(inspect.getfile(type(library)))
    if Path(os.path.realpath(root)) not in Path(file).parents:
        raise DeviceRefused(
            "library_outside",
            "The cell library in use is %s, which is outside the carrier package %s."
            % (file, root))
    declaration = library.layout().pcell_declaration(request["pcell"])
    if declaration is None:
        raise DeviceRefused(
            "no_cell",
            'The carrier package names the cell "%s" for the device "%s", and its library "%s"'
            ' has no such cell.' % (request["pcell"], request["device"], request["library"]))
    declared = {parameter.name for parameter in declaration.get_parameters()}
    for name in request["args"]:
        if name not in declared:
            raise DeviceRefused(
                "param_not_in_cell",
                'The carrier package gives the device "%s" the parameter "%s", which its cell '
                '"%s" does not have.' % (request["device"], name, request["pcell"]))
    return library


def _draw(library, request, job):
    """The cell of ``request`` with all its shapes, and the layout of its own
    that holds it, so that no entry sees another."""
    import klayout.db as db
    layout = db.Layout()
    layout.dbu = job["dbu_um"]
    layout.technology_name = library.technology
    with _printed(Path(job["answer"]).with_name(SAID)) as lines:
        cell = layout.create_cell(request["pcell"], request["library"], request["args"])
    # A cell that fails while it draws is handed back as far as it got. What
    # KLayout and the cell libraries print is the only sign of it.
    error = next((number for number, line in enumerate(lines) if line.startswith("ERROR")), None)
    if error is not None or cell is None:
        says = ""
        if error is not None:
            line = lines[error][len("ERROR"):].lstrip(": ")
            says = " The cell library says: " + (
                lines[-1] if line.startswith("Traceback") else line)
        raise DeviceRefused(
            "cell_failed",
            'the cell "%s" stopped with an error for %s.%s'
            % (request["pcell"], request["size"], says), request["id"])
    cell.flatten(-1, True)
    return layout, cell


def _shapes(layout, cell):
    """What a drawn cell shows on each layer, for a comparison."""
    import klayout.db as db
    merged = {str(layout.get_info(index)): db.Region(cell.begin_shapes_rec(index)).merged()
              for index in layout.layer_indexes()}
    return {name: sorted(map(str, shapes.each())) for name, shapes in merged.items()
            if not shapes.is_empty()}


def _check_followed(library, request, job, shapes):
    """Refuse a cell that draws ``shapes`` whatever one of its parameters says.

    A cell may set its own size until another argument tells it not to, and it
    reports the size it was asked for all the same, so only another drawing
    shows it. Two other values are tried, one larger and one smaller: at a
    limit the cell may stand still in one direction. A parameter with only one
    allowed value is passed over. A value the cell refuses shows nothing: the
    other one decides, and when the cell refuses both it cannot be told, which
    is never called ignoring."""
    for name, other in request["others"].items():
        alike = []
        for value, shown in other["tried"]:
            changed = dict(request, args=dict(request["args"], **{name: value}))
            try:
                drawn = _shapes(*_draw(library, changed, job))
            except DeviceRefused:
                continue
            if drawn != shapes:
                alike = []
                break
            alike.append(shown)
        if alike:
            values = _listed(sorted([other["own"]] + alike, key=Decimal)) + other["unit"]
            raise DeviceRefused(
                "param_ignored",
                'The device "%s" does not follow its parameter "%s": its cell "%s" draws the '
                'same shapes for %s %s. In the carrier package, add to pcell.fixed of "%s" the '
                'cell argument that makes the cell use "%s", or correct the cell.'
                % (request["device"], name, request["pcell"], name, values,
                   request["device"], name))


def _geometry(layout, cell, request, sheet, names, grid):
    """Extent, centre, terminals and layers of a drawn cell."""
    import klayout.db as db
    extent, layers, merged, texts = db.Box(), {}, {}, []
    for index in layout.layer_indexes():
        shapes = db.Region(cell.begin_shapes_rec(index)).merged()
        texts.extend(db.Texts(cell.begin_shapes_rec(index)).each())
        if shapes.is_empty():
            continue
        info = layout.get_info(index)
        pair = (info.layer, info.datatype)
        merged[pair] = shapes
        extent += shapes.bbox()
        layers[names.get(pair, "%d/%d" % pair)] = dict(
            {"box_dbu": _box(shapes.bbox())}, **_polygons(shapes))
    if extent.empty():
        raise DeviceRefused(
            "cell_empty",
            'the cell "%s" draws nothing for %s.'
            % (request["pcell"], request["size"]), request["id"])

    terminals, owner = {}, {}
    for name, layer in request["terminals"].items():
        points = [db.Point(text.x, text.y) for text in texts if text.string == name]
        shapes = merged.get(sheet.layers["%s:pin" % layer], db.Region())
        pins = [polygon for polygon in shapes.each()
                if any(polygon.inside(point) for point in points)]
        if not pins:
            raise DeviceRefused(
                "no_pin",
                'the cell "%s" draws no pin for the terminal "%s". No shape on %s.pin holds '
                'the text "%s".' % (request["pcell"], name, layer, name), request["id"])
        for pin in pins:
            other = owner.setdefault((layer, str(pin)), name)
            if other != name:
                raise DeviceRefused(
                    "shared_pin",
                    'the cell "%s" draws one shape on %s.pin for two terminals, "%s" and "%s".'
                    % (request["pcell"], layer, *sorted((other, name))), request["id"])
        terminals[name] = dict({"layer": layer}, **_polygons(db.Region(pins)))
    return {"extent_dbu": _box(extent),
            "centre_dbu": [(low + high) // (2 * grid) * grid for low, high in
                           ((extent.left, extent.right), (extent.bottom, extent.top))],
            "terminals": terminals, "layers": layers}


def _box(box):
    return [box.left, box.bottom, box.right, box.top]


def _polygons(region):
    """``polygons_dbu`` and ``sha256`` of a merged region. A polygon there is
    one list of points, so one with a hole is given as pieces; the hash is
    taken before that cut, over each outline with its holes."""
    import klayout.db as db

    def points(contour):
        return [[point.x, point.y] for point in contour]

    whole, plain = [], []
    for polygon in region.each():
        whole.append([points(polygon.each_point_hull())]
                     + sorted(points(polygon.each_point_hole(number))
                              for number in range(polygon.holes())))
        # Triangles between the corners the polygon has: any other cut meets a
        # slanted edge between two database units, and rounds.
        pieces = polygon.delaunay().each() if polygon.holes() else [polygon]
        plain.extend(points(piece.each_point_hull()) for piece in pieces)
    return {"polygons_dbu": sorted(plain), "sha256": _sha256(sorted(whole))}


def _draw_job(job_path):
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    try:
        answer = _child(job)
    except DeviceRefused as refused:
        answer = {"refused": {"kind": refused.kind, "message": refused.message,
                              "entry": refused.entry}}
    Path(job["answer"]).write_text(json.dumps(answer), encoding="utf-8")


def main(argv=None):
    """The command line another tool starts, under a Python with KLayout's module."""
    parser = argparse.ArgumentParser(
        description="Draw a carrier's devices with its technology package's own cells.")
    parser.add_argument("request", help='JSON with "package_root", "library" and "entries", '
                                        "the arguments of device_cells")
    parser.add_argument("--gds", required=True, help="where the cells are written")
    parser.add_argument("--record", required=True,
                        help="where the record is written, or the refusal in its error")
    args = parser.parse_args(argv)
    request = json.loads(Path(args.request).read_text(encoding="utf-8"))
    try:
        record = dict(device_cells(request["package_root"], request["entries"], args.gds,
                                   library=request["library"]), error=None)
    except DeviceRefused as refused:
        print(refused, file=sys.stderr)
        record = {"devices": [], "error": {"kind": refused.kind, "fault": refused.fault,
                                           "entry": refused.entry, "message": str(refused),
                                           "log": refused.log}}
    Path(args.record).write_text(json.dumps(record, allow_nan=False), encoding="utf-8")
    return 0 if record["error"] is None else 1


if __name__ == "__main__":
    if sys.argv[1:2] == [DRAW]:
        _draw_job(sys.argv[2])
    else:
        sys.exit(main())
