# SPDX-License-Identifier: GPL-3.0-or-later
"""Technology ids for the exported .chiplet, taken from the System .chiplet.

The board does not carry technology ids: the writers name a technology only
from a die's LYP path, and a board synthesized from a System document has
none. The System .chiplet the assembly was built from does name them, on
every component, so the finalizer takes them from there by component id:

- the interposer and every die of the exported document get the technology
  of the System component with the same id;
- ``technologies`` becomes the System's entries for exactly the ids bound,
  copied as written. Only the layer sheet of the interposer's entry follows
  the package in use (carrier_names.sheet_of_system): another file is
  refused, and where the package decides the names an entry that names none,
  or a System without the entry, gets the package's file.

Nothing is inferred for a die. No LYP is looked up, and an id the System does
not declare is refused rather than invented. A System component the exported
document does not have (a build that stopped before placing it) is ignored,
and so is a component that is a wire-bond pad (an --io-pads reference), which
the finalizer folds under the interposer and does not treat as a die.

The carrier must be the technology of the package INTERPOSER_PDK_ROOT holds: a
System whose interposer component names another one is refused, the cause led
by ``CARRIER_UNSUPPORTED_TECHNOLOGY``. The layers are drawn from that package,
so the export would otherwise draw one carrier and name another.

Every offender is collected before raising, so one run names them all.
"""

import copy

try:
    from . import carrier_names
    from .layer_map import CarrierPackageRefused, find_carrier_package, technology_of
except ImportError:  # Standalone worker script.
    import carrier_names
    from layer_map import CarrierPackageRefused, find_carrier_package, technology_of

#: Fields of a technology entry that hold a resource path.
PATH_FIELDS = ("layer_properties", "stackup")
#: Every field chiplet-spec's technology definition has at the vendored
#: reader's format; the definition is a closed set.
KNOWN_FIELDS = PATH_FIELDS + ("description", "dbu", "package_revision")


class TechnologyRefused(Exception):
    """The System .chiplet cannot supply the exported document's technologies.

    ``offenders`` is a list of (id, cause); the id is the component's, or the
    technology's for a problem in its catalog entry.
    """

    def __init__(self, offenders):
        self.offenders = list(offenders)
        super().__init__("; ".join("%s: %s" % item for item in self.offenders))

    def lines(self):
        return ["Technology refused: %s: %s" % item for item in self.offenders]


def plan(document, system, pads=(), folder=""):
    """Return (bindings, technologies) for ``document`` from ``system``.

    ``folder`` is the one the System file is in. ``bindings`` maps each
    component id of ``document``, other than the wire-bond pad references in
    ``pads``, to its technology id;
    ``technologies`` maps each bound id to a copy of the System's entry,
    sorted by id like the writers emit them. Raises TechnologyRefused.
    """
    by_id = {}
    duplicated = set()
    for component in system.get("components") or []:
        ident = component.get("id")
        if ident in by_id:
            duplicated.add(ident)
        by_id[ident] = component
    catalog = system.get("technologies") or {}

    package = find_carrier_package()
    carrier = technology_of(package)
    pads = set(pads)
    offenders = []
    bindings = {}
    for component in document.get("components") or []:
        ident = component.get("id")
        if ident in pads:
            continue
        source = by_id.get(ident)
        if source is None:
            offenders.append((ident, "no component of that id in the System "
                                     ".chiplet"))
            continue
        if ident in duplicated:
            offenders.append((ident, "more than one component of that id in "
                                     "the System .chiplet"))
            continue
        tech = source.get("technology")
        if not isinstance(tech, str) or not tech:
            offenders.append((ident, "its System component has no "
                                     "technology"))
            continue
        is_carrier = source.get("type") == "interposer"
        if tech not in catalog and not (
                is_carrier and tech == carrier
                and carrier_names.package_decides(package)):
            offenders.append((ident, "technology %r is not declared in the "
                                     "System's technologies" % tech))
            continue
        if is_carrier and tech != carrier:
            offenders.append((ident, "CARRIER_UNSUPPORTED_TECHNOLOGY: the "
                                     "carrier's technology is %r, but "
                                     "INTERPOSER_PDK_ROOT holds the package %r. "
                                     "Point INTERPOSER_PDK_ROOT to the package "
                                     "of %r, or name %r as the carrier's "
                                     "technology in the system file."
                                     % (tech, carrier, tech, carrier)
                              if package else
                              "CARRIER_UNSUPPORTED_TECHNOLOGY: the carrier's "
                              "technology is %r, and no interposer package was "
                              "found, so it is not known whether %s states its own "
                              "distances between dies. Set INTERPOSER_PDK_ROOT to "
                              "the package of %s." % (tech, tech, tech)))
            continue
        bindings[ident] = tech

    technologies = {}
    for tech in sorted(set(bindings.values())):
        entry = copy.deepcopy(catalog.get(tech))
        entry = {} if entry is None else entry
        if not isinstance(entry, dict):
            offenders.append((tech, "its System entry is not a mapping"))
            continue
        if tech == carrier:
            try:
                _name_carriers_sheet(entry, package, folder)
            except (carrier_names.NamesRefused, CarrierPackageRefused) as exc:
                offenders.append((tech, str(exc)))
                continue
        for field in PATH_FIELDS:
            value = entry.get(field)
            if value is None or value == "":
                continue
            if not isinstance(value, str) or not carrier_names.is_anchored(value):
                offenders.append((tech, "%s %r is a relative path, which "
                                        "cannot be anchored to the exported "
                                        ".chiplet" % (field, value)))
        technologies[tech] = entry

    if offenders:
        raise TechnologyRefused(offenders)
    return bindings, technologies


def _name_carriers_sheet(entry, package, folder):
    """Give the interposer's ``entry`` the layer sheet its .chiplet names."""
    given = entry.get("layer_properties") or ""
    if isinstance(given, str):
        sheet = carrier_names.sheet_of_system(given, package, folder=folder)
        if sheet and sheet != given:
            _put(entry, "layer_properties", sheet, ("description",))


def has_unknown_fields(technologies):
    """Whether an entry has a field that this plugin's format does not have."""
    return any(set(entry) - set(KNOWN_FIELDS) for entry in technologies.values())


def _put(mapping, key, value, after):
    """Set ``mapping[key]`` in place when present; otherwise insert it after
    the first key of ``after`` that the mapping has, or at the end."""
    if key in mapping:
        mapping[key] = value
        return
    anchor = next((k for k in after if k in mapping), None)
    if anchor is None:
        mapping[key] = value
        return
    items = list(mapping.items())
    mapping.clear()
    for k, v in items:
        mapping[k] = v
        if k == anchor:
            mapping[key] = value


def apply(document, bindings, technologies):
    """Write a plan from ``plan`` into ``document``, in place.

    Keys go where the writer puts them: ``technologies`` after
    ``interposer``, a component's ``technology`` after its ``anchor``.
    """
    _put(document, "technologies", technologies,
         ("interposer", "assembly", "format_version"))
    for component in document.get("components") or []:
        if component.get("id") in bindings:
            _put(component, "technology", bindings[component.get("id")],
                 ("anchor", "type", "id"))
