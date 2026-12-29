# SPDX-License-Identifier: GPL-3.0-or-later
"""What the .chiplet calls its interposer: the technology id, the adapter of the
assembly check, and the layer sheet.

The interposer package in use says all three, and they are decided here. A user can give
the adapter in the board's text variable INTERPOSER_ADAPTER, the option --interposer-adapter
or a .chiplet handed to the worker, and the layer sheet in the board's INTERPOSER_LYP, in the
environment, in the export dialog, in the worker's --lyp, in that .chiplet or in the system
file. What they say against the package is refused before a layout is written. Without a
package the names are IntM4TM2's, as in the exporter in C++, which knows no package.

IntM4TM2's packages of 1.x are the one exception (``package_decides``), and it ends with
their version.
"""

import os
from pathlib import Path
from typing import NamedTuple

if __package__:
    from .layer_map import PACKAGE_MANIFEST, CarrierPackageRefused, LayerMapError
    from .layer_map import expand_path_vars, is_other_carrier, technology_of
    from .writers.connection_stacks import validate_adapter_id
else:
    from layer_map import PACKAGE_MANIFEST, CarrierPackageRefused, LayerMapError
    from layer_map import expand_path_vars, is_other_carrier, technology_of
    from writers.connection_stacks import validate_adapter_id

#: The adapter when neither the source nor a package names one, as in the exporter in C++.
DEFAULT_ADAPTER = "intm4tm2"

ADAPTER_VAR = "INTERPOSER_ADAPTER"
ADAPTER_OPTION = "--interposer-adapter"
ADAPTER_OF_CHIPLET = ".chiplet"
LAYER_SHEET_VAR = "INTERPOSER_LYP"

#: The ways a user can give a layer sheet: the text variable of the board, the variable of
#: the environment, the file for the export itself (the dialog's field, --lyp), and the
#: interposer's entry under technologies in the system file (--system-chiplet) or in a
#: .chiplet handed to the worker.
SHEET_OF_BOARD, SHEET_OF_ENVIRONMENT, SHEET_OF_EXPORT, SHEET_OF_SYSTEM, SHEET_OF_CHIPLET = (
    "board", "environment", "export", "system", "chiplet")

_OF_THE_BOARD = "A text variable of the board cannot be used: "
_OTHER_INTERPOSER = ("If the %s is for another interposer, set INTERPOSER_PDK_ROOT to the "
                     "package of that one instead.\nThen export again.")

_WRITE_AGAIN = "Write the .chiplet again with this package."

#: For each way to give an adapter: what it says, what to correct, and what holds the
#: design. The routed export needs the option, so its words do not say to leave it out.
_ADAPTER_WORDS = {
    ADAPTER_VAR: (_OF_THE_BOARD + ADAPTER_VAR + " is %s",
                  "Remove the variable, or set it to {own}.", "board"),
    ADAPTER_OPTION: (ADAPTER_OPTION + " is %s", "Set the option to {own}.", "design"),
    ADAPTER_OF_CHIPLET: ("The .chiplet names the adapter %s",
                         _WRITE_AGAIN, "design"),
}

_SHEET_VARIABLE = (
    "%s names the layer file {given}, and the interposer package {id} ({root}) has its own, "
    "{own}. %s Remove the variable: the export then uses the package's file. "
    + _OTHER_INTERPOSER % "board")

#: For each way to give a layer sheet, the refusal of another than the package's.
_SHEET_REFUSALS = {
    SHEET_OF_BOARD: _SHEET_VARIABLE % (
        _OF_THE_BOARD + LAYER_SHEET_VAR,
        "The .chiplet could show this interposer with the layers of another."),
    SHEET_OF_ENVIRONMENT: _SHEET_VARIABLE % (
        LAYER_SHEET_VAR + " of the environment",
        "The layers of another interposer do not fit this one."),
    SHEET_OF_EXPORT: (
        "The layer file {given} is not the one of the interposer package {id} ({root}), {own}. "
        "The layout takes its layer numbers from this file, so pads and wires could be drawn "
        "on other layers. Use the file of the package. " + _OTHER_INTERPOSER % "design"),
    SHEET_OF_SYSTEM: (
        "The system file names the layer file {given} for its interposer, and the interposer "
        "package {id} ({root}) has its own, {own}. The .chiplet could show this interposer "
        "with the layers of another. In the system file, name the package's file in the entry {id} "
        "under technologies, or remove layer_properties from it. "
        + _OTHER_INTERPOSER % "design"),
    SHEET_OF_CHIPLET: (
        "The .chiplet names the layer file {given} for its interposer, and the interposer "
        "package {id} ({root}) has its own, {own}. A viewer could show this interposer with "
        "the layers of another. " + _WRITE_AGAIN + " " + _OTHER_INTERPOSER % "design"),
}


class NamesRefused(ValueError):
    """The interposer cannot be named: a variable, an option or a file says another than the
    package in use, or the package does not say its adapter. The message is whole: it says
    what to correct."""


class Stated(NamedTuple):
    """What an export's source says of its interposer, "" for nothing."""
    adapter: str = ""
    layer_sheet: str = ""
    #: Where the source has the adapter from, a key of _ADAPTER_WORDS.
    adapter_from: str = ADAPTER_VAR


class Names(NamedTuple):
    """The interposer's names as the .chiplet writes them."""
    technology: str
    adapter: str
    #: The path of the layer sheet, "" when nothing names one.
    layer_sheet: str
    #: The log's line on an adapter in use that the package states otherwise, or "".
    note: str = ""

    @property
    def technologies(self):
        """{technology id: layer sheet}, empty without a sheet."""
        return {self.technology: self.layer_sheet} if self.layer_sheet else {}


def resolve(package, stated=Stated(), *, adapter_option="", sheet_given="", folder="", env=None):
    """The Names of the interposer whose ``package`` is in use, or None for no package.

    ``adapter_option`` is --interposer-adapter, ``sheet_given`` the file given to the export
    itself, ``folder`` the one the .chiplet goes to, where a relative path in it starts, and
    ``env`` the environment (None: this process's). Raises NamesRefused for a value that
    contradicts the package, and CarrierPackageRefused for a package that does not name what
    is needed.
    """
    check_adapter(ADAPTER_OPTION, adapter_option, package)
    check_adapter(stated.adapter_from, stated.adapter, package)
    env = os.environ if env is None else env
    for way, value in ((SHEET_OF_BOARD, _from(folder, stated.layer_sheet, env)),
                       (SHEET_OF_ENVIRONMENT, env.get(LAYER_SHEET_VAR)),
                       (SHEET_OF_EXPORT, sheet_given)):
        check_layer_sheet(way, value, package, env)
    adapter = stated.adapter or _packages_adapter(package) or DEFAULT_ADAPTER
    return Names(
        technology=technology_of(package), adapter=adapter,
        layer_sheet=_written_sheet(package, stated.layer_sheet),
        note=_note(adapter, package) if stated.adapter_from == ADAPTER_VAR else "")


def sheet_of_system(value, package, *, folder=""):
    """The layer sheet the .chiplet names, "" for none, when the system file, which is in
    ``folder``, names ``value`` for its interposer. Refuses (NamesRefused) another than the
    package's, as ``resolve`` does for the other ways."""
    check_layer_sheet(SHEET_OF_SYSTEM, _from(folder, value, os.environ), package)
    # The .chiplet goes to another folder, where a relative path would start elsewhere.
    if package is not None and value and not is_anchored(value):
        return package.layer_sheet_reference()
    return _written_sheet(package, value)


def is_anchored(path):
    """Whether ``path`` means the same from every folder: it is absolute, or starts at an
    environment variable."""
    return os.path.isabs(path) or path.startswith("${")


def check_chiplet(chiplet, package, *, folder="", with_system=False):
    """Refuse (NamesRefused) a .chiplet handed to the worker, which lies in ``folder``, that
    says of its interposer another adapter, technology or layer sheet than ``package``. With
    a system file (``with_system``) the export takes the last two from there."""
    interposer = chiplet.get("interposer") or {}
    check_adapter(ADAPTER_OF_CHIPLET, interposer.get("adapter"), package)
    if with_system or package is None:
        return
    for component in chiplet.get("components") or ():
        named = component.get("technology")
        if component.get("type") == "interposer" and named not in (None, package.id):
            raise NamesRefused(
                "CARRIER_UNSUPPORTED_TECHNOLOGY: the .chiplet says the carrier's "
                "technology is %r, but INTERPOSER_PDK_ROOT holds the package %r. "
                "Give the system file with --system-chiplet, which names the "
                "technologies. Without one, export the .chiplet again with this "
                "package, or correct the technology of its component interposer."
                % (named, package.id))
    entry = (chiplet.get("technologies") or {}).get(package.id) or {}
    check_layer_sheet(SHEET_OF_CHIPLET,
                      _from(folder, entry.get("layer_properties"), os.environ), package)


def _written_sheet(package, stated):
    """The layer sheet the .chiplet names: the package's when it decides, else the one the
    board or the system file names, if any."""
    return package.layer_sheet_reference() if package_decides(package) else stated


def check_layer_sheet(way, value, package, env=None):
    """Refuse (NamesRefused) the layer sheet ``value``, given in ``way``, when it is not the
    one of ``package``. The files are compared by content. An export without a package takes
    any file."""
    if not value or package is None:
        return
    own = package.layer_sheet()
    given = _expanded(value, os.environ if env is None else env)
    if not _same_content(given, own):
        raise NamesRefused(_SHEET_REFUSALS[way].format(
            given=given, id=package.id, root=package.root, own=own))


def check_adapter(way, value, package):
    """Refuse (NamesRefused) the adapter ``value``, given in ``way``, when the package says
    the adapter and it is another; and a package that has to say it and does not."""
    own = _packages_adapter(package)
    if not value or value == own or not package_decides(package):
        return
    said, correction, input_kind = _ADAPTER_WORDS[way]
    raise NamesRefused(
        "%s, and the interposer package %s (%s) states the adapter %s. The assembly "
        "check takes its layers from the adapter, so it would check for another interposer. "
        "%s %s" % (said % value, package.id, package.root, own,
                   correction.format(own=own), _OTHER_INTERPOSER % input_kind))


def package_decides(package):
    """Whether the .chiplet's names are the ones ``package`` states, and no other. It is so
    for every interposer, but for IntM4TM2's packages of 1.x: their README lets a board name
    another adapter, and their .chiplet names a layer sheet only when the board or the system
    file does."""
    return package is not None and (package.major >= 2 or is_other_carrier(package))


def _note(used, package):
    own = _packages_adapter(package)
    if not own or used == own:
        return ""
    return ("The interposer adapter is %s, from the board's text variable %s. The interposer "
            "package %s (%s) states %s. The board's value is used, because the package is of "
            "schema_version %s. With a package of 2.0 or later such a board is refused."
            % (used, ADAPTER_VAR, package.id, package.root, own,
               package.manifest["schema_version"]))


def _packages_adapter(package):
    own = package.interposer_adapter if package is not None else None
    if own:
        try:
            validate_adapter_id(own, "adapters.interposer of the technology package under %s"
                                % package.root)
        except ValueError as exc:
            raise CarrierPackageRefused("PACKAGE_SCHEMA_INVALID", str(exc)) from None
    elif package_decides(package):
        raise NamesRefused(
            "The interposer package %s (%s) does not say which adapter the assembly check "
            "takes for it. The adapter gives the check its layers, and without a name the "
            "check would use the ones of IntM4TM2. State the id of its adapter as "
            "adapters.interposer in the package's %s, then export again."
            % (package.id, package.root, "/".join(PACKAGE_MANIFEST)))
    return own


def _from(folder, value, env):
    """The path ``value`` names, when a relative one starts at ``folder``. That folder need
    not exist yet, so what ".." leaves is resolved here and not when the file is opened."""
    path = _expanded(value, env)
    if not path or "${" in path or os.path.isabs(path):
        return path
    return os.path.realpath(os.path.join(folder, path))


def _expanded(value, env):
    """The path with its ${...} resolved, or as written when one cannot be."""
    try:
        return expand_path_vars(value, env=env)
    except LayerMapError:
        return value


def _same_content(given, own):
    try:
        return Path(given).read_bytes() == Path(own).read_bytes()
    except OSError:
        return False
