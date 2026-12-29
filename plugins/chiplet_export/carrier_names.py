# SPDX-License-Identifier: GPL-3.0-or-later
"""What the .chiplet calls its interposer: the technology id, the adapter of the
assembly check, and the layer sheet.

The interposer package in use says all three. A board may repeat them in its text
variables INTERPOSER_ADAPTER and INTERPOSER_LYP, and a command line in the option
--interposer-adapter; what they say against the package is refused here, before the export
writes anything. Without a package the names are
IntM4TM2's, as in the exporter in C++, which knows no package.
"""

import os
from pathlib import Path

if __package__:
    from .layer_map import (
        CARRIER_TECHNOLOGY, CarrierPackageRefused, LayerMapError, expand_path_vars)
    from .writers.connection_stacks import validate_adapter_id
    from .writers.intermediate_chiplet import DEFAULT_INTERPOSER_ADAPTER, INTERPOSER_TECH_ID
else:
    from layer_map import (
        CARRIER_TECHNOLOGY, CarrierPackageRefused, LayerMapError, expand_path_vars)
    from writers.connection_stacks import validate_adapter_id
    from writers.intermediate_chiplet import DEFAULT_INTERPOSER_ADAPTER, INTERPOSER_TECH_ID

ADAPTER_VAR = "INTERPOSER_ADAPTER"
ADAPTER_OPTION = "--interposer-adapter"
LAYER_SHEET_VAR = "INTERPOSER_LYP"

_OF_THE_BOARD = "A text variable of the board cannot be used: "
_OTHER_INTERPOSER = ("If the %s is for another interposer, set INTERPOSER_PDK_ROOT to the "
                     "package of that one instead.\nThen export again.")


class NamesRefused(ValueError):
    """A variable or an option names another interposer than the package in use. The message
    is whole: it says what to correct."""


def technology(package):
    """The interposer's technology id."""
    return INTERPOSER_TECH_ID if package is None else package.id


def adapter(variable, package):
    """The id of the interposer adapter: ``variable``, the board's INTERPOSER_ADAPTER or "",
    else what ``package`` states, else IntM4TM2's. NamesRefused for a variable that differs
    from the adapter a package of 2.0 or later states; ValueError for a malformed one."""
    validate_adapter_id(variable, "%s text variable" % ADAPTER_VAR)
    _hold_to_the_package(_OF_THE_BOARD + ADAPTER_VAR, variable, package,
                         "Remove the variable, or set it to %s.", "board")
    return variable or _stated_adapter(package) or DEFAULT_INTERPOSER_ADAPTER


def check_adapter_option(value, package):
    """Refuse (NamesRefused) ``value``, the option --interposer-adapter or "", when it differs
    from the adapter a package of 2.0 or later states. The routed export needs the option, so
    the words do not say to leave it out."""
    _hold_to_the_package(ADAPTER_OPTION, value, package,
                         "Set the option to %s.", "design")


def _hold_to_the_package(name, value, package, correction, input_kind):
    stated = _stated_adapter(package)
    if not (value and stated and value != stated and package.major >= 2):
        return
    raise NamesRefused(
        "%s is %s, and the interposer package %s (%s) states the adapter %s. The assembly "
        "check takes its layers from the adapter, so it would check for another interposer. "
        "%s %s" % (name, value, package.id, package.root, stated,
                   correction % stated, _OTHER_INTERPOSER % input_kind))


def adapter_note(used, package):
    """The log's line on an adapter in use that a package of 1.x states otherwise, or ""."""
    stated = _stated_adapter(package)
    if not stated or used == stated:
        return ""
    return ("The interposer adapter is %s, from the board's text variable %s. The interposer "
            "package %s (%s) states %s. The board's value is used, because the package is of "
            "schema_version %s. With a package of 2.0 or later such a board is refused."
            % (used, ADAPTER_VAR, package.id, package.root, stated,
               package.manifest["schema_version"]))


def check_layer_sheet(package, board_value, env=None):
    """Refuse (NamesRefused) an INTERPOSER_LYP, of the board or of the environment ``env``
    (None: this process's), that names another file than the layer sheet of ``package``. The
    files are compared by content. IntM4TM2, and an export without a package, keep the file
    the variable names."""
    if package is None or package.id == CARRIER_TECHNOLOGY:
        return
    env = os.environ if env is None else env
    for value, of_the_board in ((board_value, True), (env.get(LAYER_SHEET_VAR), False)):
        if not value:
            continue
        own = package.member("layer_properties", "lyp")
        given = _expanded(value, env)
        if _same_content(given, own):
            continue
        raise NamesRefused(
            "%s names the layer file %s, and the interposer package %s (%s) has its own, %s. %s "
            "Remove the variable: the export then uses the package's file. %s"
            % (_OF_THE_BOARD + LAYER_SHEET_VAR if of_the_board else
               "%s of the environment" % LAYER_SHEET_VAR,
               given, package.id, package.root, own,
               "The .chiplet would show this interposer with the layers of another."
               if of_the_board else "The layers of another interposer do not fit this one.",
               _OTHER_INTERPOSER % "board"))


def _stated_adapter(package):
    stated = package.interposer_adapter if package is not None else None
    if stated:
        try:
            validate_adapter_id(stated, "adapters.interposer of the technology package under %s"
                                % package.root)
        except ValueError as exc:
            raise CarrierPackageRefused("PACKAGE_SCHEMA_INVALID", str(exc)) from None
    return stated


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
