# SPDX-License-Identifier: GPL-3.0-or-later
"""chiplet-spec's rules on what a technology package states, for the export.

The modules here are copies (``package_rules.SOURCE``, VENDORED.md) of files of
``chiplet_format_io``. That package needs PyYAML, which KiCad's Python does not have, so
the copies cannot be imported from it there. This file gives them the four names they take
from it, with the version policy as far as a package needs it.
"""


class ChipletFormatError(ValueError):
    """A document is malformed or unsupported."""


class ContractVersionError(ChipletFormatError):
    """A document states a version this export cannot read."""


def _parse_contract_version(value):
    """``(major, minor)`` of a ``"MAJOR.MINOR"`` or ``"MAJOR.MINOR.PATCH"``
    string of ASCII digits, or None."""
    parts = value.split(".") if isinstance(value, str) else ()
    if len(parts) not in (2, 3) or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1])


def check_contract_version(value, supported, *, name, on_warn=None):
    """``value`` as "MAJOR.MINOR" when its major is one of ``supported``; a newer minor is
    read as the newest known, and ``on_warn`` is told so in the library's words.
    ContractVersionError for any other value."""
    parsed = _parse_contract_version(value)
    newest = {_parse_contract_version(entry)[0]: entry for entry in supported}
    if parsed is None or parsed[0] not in newest:
        raise ContractVersionError(
            "%s is version %r; this export reads technology-package %s"
            % (name, value, " and ".join("%d.x" % major for major in newest)))
    known = newest[parsed[0]]
    if on_warn is not None and parsed > _parse_contract_version(known):
        on_warn("%s: version %r is newer than the supported %r (same major %d); reading it as "
                "%r and ignoring unknown additions" % (name, value, known, parsed[0], known))
    return "%d.%d" % parsed
