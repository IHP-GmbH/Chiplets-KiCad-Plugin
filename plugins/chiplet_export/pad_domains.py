# SPDX-License-Identifier: GPL-3.0-or-later
"""Consume carrier-pad metadata without confusing it with die metal.

The original PinList is immutable provenance. Actual KiCad pads own net
membership; this reader checks their physical identity and produces the legacy
bump-generator input frame (footprint-local, mirrored once, nm, GDS Y up).
It never reads source paths or treats a recorded hash as verified file content.
"""

import json
import math
import re
import warnings

if __package__:
    from .board_snapshot import (
        SnapshotError, _properties, _require_simple_pad, pad_shape, with_article)
    from .carrier_profile import PAD_PARAMETERS, FabParamsRefused, method_fab_params
    from .vendor.package_rules.technology_package_landings import SHAPES
else:
    from board_snapshot import (
        SnapshotError, _properties, _require_simple_pad, pad_shape, with_article)
    from carrier_profile import PAD_PARAMETERS, FabParamsRefused, method_fab_params
    from vendor.package_rules.technology_package_landings import SHAPES


PROPERTY = "CHIPLET_PAD_DOMAINS"
#: The archive's two pad parameters by archive version, as interposer-pnr
#: writes them: version 2 (from interconnect methods 1.2 on) holds the neutral
#: names, version 1 the IntM4TM2 ones. An archive never holds both.
PAD_PARAMETER_KEYS = {1: tuple(old for _new, old, _words in PAD_PARAMETERS),
                      2: tuple(new for new, _old, _words in PAD_PARAMETERS)}
#: The board path's refusal of an archive without a KiCad layer (a version 2
#: archive of a technology package with no KiCad view), as interposer-pnr's.
NO_KICAD_VIEW = ("%s: this technology package has no KiCad view (carrier.kicad_layer "
                 "is not set), so the KiCad board cannot be written. Add kicad_template "
                 "and a kicad_copper_layer for every routing layer.")
#: What a board calls a landing of each shape (board_snapshot.pad_shape).
BOARD_WORDS = {"square": "rect", "octagon": "octagon", "circle": "circle"}
_KICAD_COPPER = re.compile(r"(?:F|B|In[1-9][0-9]*)\.Cu")
POSITION_TOL_UM = 0.002  # 1 nm export/API quantization; not a design tolerance.
_NEWEST_PIN_LIST_MINOR = 2  # the newest PinList minor this reader knows


class PadDomainError(ValueError):
    """A marked footprint cannot be faithfully exported as carrier metal."""


def _object(value, label):
    if not isinstance(value, dict):
        raise PadDomainError("%s must be an object" % label)
    return value


def _number(value, label, positive=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or (positive and value <= 0):
        raise PadDomainError("%s must be a finite%s number" %
                             (label, " positive" if positive else ""))
    return value


def _sha(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise PadDomainError("%s must be a SHA256 digest" % label)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PadDomainError("Duplicate metadata key %r" % key)
        result[key] = value
    return result


def _pin_list_version(value):
    # Same governed sidecar policy as chiplet-spec, with legacy integer 1.
    # Importing the reference reader here would require PyYAML in KiCad's GUI.
    if type(value) is int and value == 1:
        return
    match = re.fullmatch(r"([0-9]+)\.([0-9]+)(?:\.[0-9]+)?", value) if isinstance(value, str) else None
    if match is None or match[1].lstrip("0") != "1":
        raise PadDomainError("Unsupported source PinList version %r" % value)
    # Compared by digits first: int() refuses a very long digit string.
    minor = match[2].lstrip("0")
    if len(minor) > 1 or int(minor or "0") > _NEWEST_PIN_LIST_MINOR:
        warnings.warn("Pin list version %s is newer than 1.%d, the newest this reader "
                      "knows. It is read as 1.%d."
                      % (value, _NEWEST_PIN_LIST_MINOR, _NEWEST_PIN_LIST_MINOR),
                      UserWarning, stacklevel=3)


def _copper_layer(token, pcbnew):
    # Derive the enum from KiCad's canonical name; numeric layer IDs are not
    # stable across KiCad generations. Board aliases such as TopMetal2 are a
    # separate technology mapping, not a replacement for this canonical name.
    try:
        return getattr(pcbnew, token.replace(".", "_"))
    except AttributeError as exc:
        raise PadDomainError("KiCad does not expose copper layer %s" % token) from exc


def _die_dimensions(pin_list):
    """Unrotated physical die extents; courtyard/text are not geometry sources."""
    dbu = _number(pin_list.get("dbu_um"), "PinList.dbu_um", positive=True)
    bbox = _object(pin_list.get("die_bbox_dbu"), "PinList.die_bbox_dbu")
    values = {key: _number(bbox.get(key), "die_bbox_dbu." + key)
              for key in ("x_min", "y_min", "x_max", "y_max")}
    return tuple(_number((values[hi] - values[lo]) * dbu, "die " + axis, positive=True)
                 for lo, hi, axis in (("x_min", "x_max", "width"),
                                      ("y_min", "y_max", "height")))


def decode_domains(text, reference, method):
    """Validate the versioned contract; return the original parsed document."""
    try:
        doc = _object(json.loads(text, object_pairs_hook=_unique_object), PROPERTY)
    except (TypeError, json.JSONDecodeError) as exc:
        raise PadDomainError("Invalid %s JSON" % PROPERTY) from exc
    version = doc.get("version")
    if (doc.get("format") != "chiplet_kicad.pad_domains"
            or type(version) is not int or version not in PAD_PARAMETER_KEYS):
        raise PadDomainError("Unsupported carrier pad-domain format/version")
    if doc.get("component") != reference:
        raise PadDomainError("Carrier pad-domain component differs from reference")
    die = _object(doc.get("die"), "die")
    carrier = _object(doc.get("carrier"), "carrier")
    attachment = _object(doc.get("interconnect"), "interconnect")
    for domain in (die, carrier):
        if domain.get("frame") != "die_local_gds_y_up":
            raise PadDomainError("Unsupported pad-domain coordinate frame")
    _sha(die.get("pins_sha256"), "die.pins_sha256")
    _sha(carrier.get("tech_sha256"), "carrier.tech_sha256")
    _sha(attachment.get("manifest_sha256"), "interconnect.manifest_sha256")
    if not method or attachment.get("method") != method:
        raise PadDomainError("Carrier interconnect method differs from CONNECTION")
    # Which anchors can be drawn is the worker's check, against the manifest's
    # fab_anchors table and the pad cell it loads; here the anchor is held to
    # the selected manifest method (_check_method_source).
    if not isinstance(attachment.get("fab_anchor"), str) or not attachment["fab_anchor"]:
        raise PadDomainError("interconnect.fab_anchor must be a nonempty string")
    opening, enclosure = PAD_PARAMETER_KEYS[version]
    for other, keys in PAD_PARAMETER_KEYS.items():
        for key in keys:
            if other != version and key in attachment:
                # interposer-pnr's text, word for word (its pad_domains.py).
                raise PadDomainError("%s: interconnect.%s is not a key of pad domain version %d"
                                     % (reference, key, version))
    for key in ("body_diameter_um", opening, enclosure):
        _number(attachment.get(key), "interconnect." + key, positive=True)
    diameter = _number(carrier.get("diameter_um"), "carrier.diameter_um", True)
    expected = attachment[opening] + 2 * attachment[enclosure]
    if not math.isfinite(expected) or not math.isclose(diameter, expected, rel_tol=0, abs_tol=1e-9):
        raise PadDomainError("Carrier diameter differs from the explicit fabrication profile")
    if carrier.get("shape") not in SHAPES:
        # interposer-pnr's text, word for word (its pad_domains.py).
        raise PadDomainError("%s: carrier.shape is %r; it has to be one of %s"
                             % (reference, carrier.get("shape"), ", ".join(SHAPES)))
    if version == 1:
        # Version 1 is a circle on TopMetal2 only and always names its KiCad
        # layer: a declared supported profile, not a generic layer translation.
        layer_ok = (carrier["shape"] == "circle" and carrier.get("layer") == "TopMetal2"
                    and "kicad_layer" in carrier)
    else:
        # Version 2 names the technology's own metal, held by the physical
        # check (check_carrier_layer); without a KiCad view it has no
        # kicad_layer, which only the board path needs (carrier_kicad_layer).
        layer_ok = isinstance(carrier.get("layer"), str) and bool(carrier["layer"])
    kicad_layer = carrier.get("kicad_layer")
    if (not layer_ok
            or ("kicad_layer" in carrier and (not isinstance(kicad_layer, str)
                                              or _KICAD_COPPER.fullmatch(kicad_layer) is None))):
        raise PadDomainError("Unsupported carrier shape/layer profile")
    pin_list = _object(die.get("pin_list"), "die.pin_list")
    _pin_list_version(pin_list.get("version"))
    _number(pin_list.get("dbu_um"), "PinList.dbu_um", positive=True)
    _die_dimensions(pin_list)
    pins = pin_list.get("pins")
    if not isinstance(pins, list) or not pins:
        raise PadDomainError("Source PinList must contain physical pins")
    by_index = {}
    for pin in pins:
        pin = _object(pin, "pin")
        index = pin.get("pad_index")
        if type(index) is not int or index < 0 or index in by_index:
            raise PadDomainError("Source physical pad_index must be unique nonnegative integers")
        if not isinstance(pin.get("name"), str):
            raise PadDomainError("Source pin name must be a string")
        for key in ("center_x_dbu", "center_y_dbu", "width_dbu", "height_dbu"):
            _number(pin.get(key), "pin." + key, positive=key in ("width_dbu", "height_dbu"))
        if pin.get("polygon_points_dbu") is not None:
            polygon = pin["polygon_points_dbu"]
            if not isinstance(polygon, list) or len(polygon) < 3:
                raise PadDomainError("Source pin polygon requires at least three points")
            for point in polygon:
                if not isinstance(point, list) or len(point) != 2:
                    raise PadDomainError("Source polygon point must have two coordinates")
                for value in point:
                    _number(value, "polygon coordinate")
        by_index[index] = pin
    bindings = doc.get("attachments")
    if not isinstance(bindings, list) or len(bindings) != len(pins):
        raise PadDomainError("Attachments must cover every source physical pin")
    seen = set()
    for binding in bindings:
        binding = _object(binding, "attachment")
        index = binding.get("pad_index")
        if (type(index) is not int or index not in by_index or index in seen
                or binding.get("pad_number") != by_index[index]["name"]):
            raise PadDomainError("Attachments are not a name-preserving physical-pin bijection")
        seen.add(index)
    return doc


def carrier_kicad_layer(doc, reference):
    """The KiCad copper layer a decoded archive lands on, for the board path;
    PadDomainError naming ``reference`` when it has none."""
    if "kicad_layer" not in doc["carrier"]:
        raise PadDomainError(NO_KICAD_VIEW % reference)
    return doc["carrier"]["kicad_layer"]


def archived_die_dimensions(footprint):
    """Marked die dimensions in um, or None for the historical courtyard path.

    No layout source is opened and no editable artwork is consulted. The
    immutable export receipt remains responsible for detecting record changes.
    """
    try:
        props = _properties(footprint)
    except SnapshotError as exc:
        raise PadDomainError(str(exc)) from exc
    if PROPERTY not in props:
        return None
    doc = decode_domains(props[PROPERTY], footprint.GetReference(), props.get("CONNECTION"))
    return _die_dimensions(doc["die"]["pin_list"])


def archive_die_dimensions(archive, reference, method):
    """archived_die_dimensions from the archive alone, as archive_pin_list
    takes it."""
    if not isinstance(archive, str):
        archive = json.dumps(archive)
    return _die_dimensions(decode_domains(archive, reference, method)["die"]["pin_list"])


def _check_method_source(doc, method_specs):
    """Hold a decoded archive's interconnect to the selected manifest method.
    The manifest's pad parameters are method_fab_params' reading, under the
    1.2 names; the archive's are named by its own version (PAD_PARAMETER_KEYS)."""
    attachment = doc["interconnect"]
    method = attachment["method"]
    source = _object(method_specs.get(method), "selected manifest method " + method)
    _object(source.get("fab_params"), "selected manifest fab_params")
    try:
        fab = method_fab_params(method, method_specs)
    except FabParamsRefused as exc:
        raise PadDomainError(str(exc)) from exc
    expected = {"fab_anchor": source.get("fab_anchor"),
                "body_diameter_um": source.get("body_diameter_um")}
    for key, manifest_key in zip(PAD_PARAMETER_KEYS[doc["version"]], PAD_PARAMETER_KEYS[2]):
        expected[key] = fab[manifest_key]
    for key, value in expected.items():
        if key != "fab_anchor":
            _number(value, "selected manifest " + key, positive=True)
        if attachment[key] != value:
            raise PadDomainError("Carrier metadata %s differs from selected manifest; "
                                 "regenerate the board" % key)


def _pads_by_name(footprint, pcbnew):
    """Read each SWIG position once; never scan pads of unrelated terminals."""
    result = {}
    for pad in footprint.Pads():
        local = pad.GetFPRelativePosition()
        px = _number(local.x / (pcbnew.PCB_IU_PER_MM / 1000.0), "pad local X")
        py = _number(-local.y / (pcbnew.PCB_IU_PER_MM / 1000.0), "pad local Y")
        result.setdefault(str(pad.GetNumber()), []).append((pad, px, py))
    return result


def _bump_pin(pin, mx, dbu):
    """One source pin in the bump reader's frame: footprint-local, mirrored
    by ``mx``, in fixed nm."""
    # The bump reader uses fixed nm, not PinList.dbu_um. Convert only
    # known geometry fields; do not copy unknown geometry in a new frame.
    converted = {key: pin[key] for key in ("name", "type", "role", "direction",
                                           "side", "pad_index")
                 if key in pin}
    converted.setdefault("type", "passive")
    scale = dbu / 0.001
    for key in ("center_x_dbu", "center_y_dbu", "width_dbu", "height_dbu"):
        converted[key] = pin[key] * scale * (mx if key == "center_x_dbu" else 1)
        _number(converted[key], "normalized " + key)
    if pin.get("polygon_points_dbu") is not None:
        converted["polygon_points_dbu"] = [[mx * a * scale, b * scale]
                                           for a, b in pin["polygon_points_dbu"]]
        for point in converted["polygon_points_dbu"]:
            for value in point:
                _number(value, "normalized polygon coordinate")
    return converted


def _bump_sidecar(ref, pins):
    return {"version": 1, "chiplet_name": ref, "dbu_um": 0.001, "pins": pins}


def archive_pin_list(archive, reference, method, orientation, method_specs=None):
    """The bump sidecar footprint_pin_list writes, from the archive alone.

    ``archive`` is the CHIPLET_PAD_DOMAINS text, or its parsed object, as a
    document carries it. With no footprint there are no pads to hold the
    archive against: footprint_pin_list does that on a board. Raises
    PadDomainError for an archive decode_domains refuses, an orientation
    outside flip_chip and face_up, or, given ``method_specs``, an attachment
    that differs from the selected manifest method (as footprint_pin_list).
    """
    if not isinstance(archive, str):
        archive = json.dumps(archive)
    doc = decode_domains(archive, reference, method)
    if method_specs is not None:
        _check_method_source(doc, method_specs)
    if orientation not in ("flip_chip", "face_up"):
        raise PadDomainError("Carrier footprint requires canonical ORIENTATION")
    mx = -1 if orientation == "flip_chip" else 1
    source = doc["die"]["pin_list"]
    try:
        return _bump_sidecar(reference, [_bump_pin(pin, mx, source["dbu_um"])
                                         for pin in source["pins"]])
    except (TypeError, ValueError, OverflowError) as exc:
        if isinstance(exc, PadDomainError):
            raise
        raise PadDomainError("Cannot convert the archived pin list: %s" % exc) from exc


def footprint_pin_list(footprint, pcbnew, method_specs=None):
    """Return a checked bump sidecar, or None for an unmarked legacy footprint."""
    try:
        props = _properties(footprint)
        if PROPERTY not in props:
            return None
        ref = footprint.GetReference()
        if not props.get("GDS_FILE"):
            raise PadDomainError("Carrier pad-domain footprint requires GDS_FILE")
        doc = decode_domains(props[PROPERTY], ref, props.get("CONNECTION"))
        if method_specs is not None:
            _check_method_source(doc, method_specs)
        orientation = props.get("ORIENTATION")
        if orientation not in ("flip_chip", "face_up"):
            raise PadDomainError("Carrier footprint requires canonical ORIENTATION")
        mx = -1 if orientation == "flip_chip" else 1
        source = doc["die"]["pin_list"]
        dbu = source["dbu_um"]
        copper_layer = _copper_layer(carrier_kicad_layer(doc, ref), pcbnew)
        by_name = _pads_by_name(footprint, pcbnew)
        if sum(map(len, by_name.values())) != len(source["pins"]):
            raise PadDomainError("Carrier pad count differs from original PinList")
        pins = []
        for pin in source["pins"]:
            x, y = mx * pin["center_x_dbu"] * dbu, pin["center_y_dbu"] * dbu
            candidates = by_name.get(pin["name"], [])
            matched = [row for row in candidates
                       if abs(row[1] - x) <= POSITION_TOL_UM
                       and abs(row[2] - y) <= POSITION_TOL_UM]
            if len(matched) != 1:
                raise PadDomainError("Physical pin %s/%s has no unique rigid carrier pad" %
                                     (ref, pin["pad_index"]))
            pad = matched[0][0]
            _require_simple_pad(pad, ref, pin["name"], pcbnew)
            diameter_iu = doc["carrier"]["diameter_um"] * (pcbnew.PCB_IU_PER_MM / 1000.0)
            if (pad_shape(pad, pcbnew) != BOARD_WORDS[doc["carrier"]["shape"]]
                    or set(pad.GetLayerSet().Seq()) != {copper_layer}
                    or abs(pad.GetSizeX() - diameter_iu) > 1.0
                    or abs(pad.GetSizeY() - diameter_iu) > 1.0):
                raise PadDomainError("Physical pin %s/%s no longer has its carrier landing geometry" %
                                     (ref, pin["pad_index"]))
            candidates.remove(matched[0])
            pins.append(_bump_pin(pin, mx, dbu))
        return _bump_sidecar(ref, pins)
    except PadDomainError:
        raise
    except (SnapshotError, AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise PadDomainError("Cannot inspect carrier pad-domain geometry: %s" % exc) from exc


def check_carrier_layer(carrier, actual_name, layer_map):
    """Refuse a carrier whose landing layer is not the layer it names.

    ``actual_name`` is the name the assembly gives the layer the carrier
    lands on (the board's name for its ``kicad_layer``, or the routed
    document's top metal); it must map, through ``layer_map``, to the layer
    ``carrier.layer`` names.
    """
    token = carrier.get("kicad_layer", carrier["layer"])
    if not isinstance(actual_name, str) or not actual_name:
        raise PadDomainError("Cannot inspect the current board layer name for " + token)
    actual = layer_map.get_layer(actual_name)
    expected = layer_map.get_layer(carrier["layer"])
    if actual != expected:
        raise PadDomainError(
            "%s board layer %r maps to %s, but carrier.layer %r maps to %s"
            % (token, actual_name, actual, carrier["layer"], expected))


def check_landing_shape(doc, package):
    """Refuse a record of any version whose pad has another shape than ``package`` states
    for its method: the router kept its distances from the one, and the layout draws the
    other. A package of 1.x states none, and every record written with one says circle.
    A record of version 1 is always a circle on IntM4TM2, and needs no package (None);
    CarrierPackageRefused for any later one without a package."""
    from .layer_map import required
    if package is None and doc["version"] == 1:
        return
    package = required(package)
    drawn = doc["carrier"]["shape"]
    landing = package.landing(doc["interconnect"]["method"])
    if drawn == ("circle" if landing is None else landing.pad_metal_shape):
        return
    if landing is None:
        difference = (". The interposer package %s, of schema_version %s, states no shape, "
                      "and then every landing is a circle"
                      % (package.id, package.manifest["schema_version"]))
    else:
        difference = " and %s in the interposer package %s" % (
            with_article(landing.pad_metal_shape), package.id)
    raise PadDomainError(
        "the landing is %s in the pad record%s. "
        "Write the footprint again with this package, or give the package the footprint was "
        "made for. Nothing was written." % (with_article(drawn), difference))


def validate_board_pad_domains(board, method_specs, *, load_layer_map, load_package):
    """Validate marked footprints and return their authoritative method map.

    An unmarked board remains legacy and is not declared carrier-qualified.
    Detecting wholesale metadata removal requires the upstream export receipt.
    Load the selected worker LYP lazily: unmarked exports do not acquire a new
    dependency, while marked exports cannot skip the physical layer check.
    The shape of every record is held to the one the carrier package states
    (``load_package``, called at each record, so it keeps the package it found;
    None where there is none). A version 2 record names no metal of its own, so its carrier.layer
    is held to the top metal of the package's stack, compared through the LYP;
    version 1 holds TopMetal2 in decode_domains.
    """
    from .layer_map import LayerMapError, required

    methods = {}
    layer_map = top_metal = None
    for footprint in board.Footprints():
        import pcbnew
        if footprint_pin_list(footprint, pcbnew, method_specs) is not None:
            reference = footprint.GetReference()
            if reference in methods:
                raise PadDomainError("Duplicate carrier-domain footprint reference %s" % reference)
            try:
                if layer_map is None:
                    layer_map = load_layer_map()
                domains = decode_domains(
                    _properties(footprint)[PROPERTY], reference,
                    footprint.GetFieldText("CONNECTION"))
                token = carrier_kicad_layer(domains, reference)
                check_carrier_layer(
                    domains["carrier"], board.GetLayerName(_copper_layer(token, pcbnew)),
                    layer_map)
                package = load_package()
                if domains["version"] == 2:
                    if top_metal is None:
                        top_metal = required(package).top_metal()
                    layer = domains["carrier"]["layer"]
                    if layer_map.get_layer(layer) != layer_map.get_layer(top_metal):
                        raise PadDomainError(
                            "carrier.layer is '%s', but the top metal of the board is '%s'. "
                            "Carrier pads land on the top metal only." % (layer, top_metal))
                check_landing_shape(domains, package)
            except (LayerMapError, KeyError, AttributeError, TypeError, OSError, RuntimeError,
                    PadDomainError) as exc:
                raise PadDomainError("%s carrier layer: %s" % (reference, exc)) from exc
            methods[reference] = footprint.GetFieldText("CONNECTION")
    return methods


def validate_export_pad_sources(methods, *, method_overrides, default_method,
                                pad_locations, cupillar_gds):
    """Refuse overrides that would make the worker ignore validated geometry.

    A nonempty method override map replaces (not supplements) the board map.
    Any explicit pin-location map disables automatic extraction for the whole
    board. These are the existing worker/orchestrator semantics, not a merge.
    """
    if not methods:
        return  # Historical boards keep their explicit-override semantics.
    if pad_locations or cupillar_gds:
        raise PadDomainError(
            "Carrier-domain footprints require board-derived pin locations; "
            "external pad_locations or cupillar_gds bypass their validated "
            "geometry. Remove the override, or regenerate the board from the "
            "intended attachment inputs before exporting.")
    if method_overrides:
        for reference, expected in methods.items():
            selected = method_overrides.get(reference, default_method)
            if selected != expected:
                raise PadDomainError(
                    "%s: selected export method %r differs from validated "
                    "carrier method %r. Remove the method override, or "
                    "regenerate the board with the intended attachment method."
                    % (reference, selected, expected))
