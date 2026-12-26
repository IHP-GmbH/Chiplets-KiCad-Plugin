# SPDX-License-Identifier: GPL-3.0-or-later
"""Carrier devices in an assembly: the one rule this plugin refuses them by.

A carrier device is an assembly component of type ``carrier_macro``. This
plugin draws none of them itself, and the reader takes a complete one silently, so
every place that reads an assembly refuses a file that carries one, rather than
drawing its carrier without them. The one exception is the System .chiplet of an
export that is given the drawn devices (carrier_record.py). The words are
chiplet-spec's, shared by every command that does not handle entries yet.

Importing this module imports nothing beyond the standard library, so the GUI
tier can import it too. The GUI has no YAML parser, so it runs this file with
the worker's interpreter (:func:`main`) and reads the ids back as JSON.
"""

import json
import sys

#: main's exit when FILE cannot be read as YAML. It answers nothing about carrier
#: devices; the export's own guards answer for such a file, force included.
UNREADABLE = 3

#: The component type a carrier device has in an assembly.
CARRIER_TYPE = "carrier_macro"

#: chiplet-spec's text for a command that does not handle entries yet.
NOT_HANDLED = ("{command}: this file has carrier entries ({ids}), which {command} does not handle "
               "yet; it refuses the file rather than leave them out")

#: The command the flow runs the finalizer as; chiplet_export_cli.py's prog.
FINALIZER = "chiplet-export"
#: The KiCad action's label, as KiCad's menu shows it; chiplet_export_action.py's name.
KICAD_EXPORT = "Chiplet Export"


def carrier_components(document):
    """The carrier device components of ``document``, in file order."""
    components = document.get("components") if isinstance(document, dict) else None
    if not isinstance(components, list):
        return []
    return [c for c in components if isinstance(c, dict) and c.get("type") == CARRIER_TYPE]


def carrier_ids(document):
    """The id of each carrier device component of ``document``, in file order."""
    return [str(c.get("id")) for c in carrier_components(document)]


class ReportError(ValueError):
    """main's output is not the report it prints."""


def parse_report(text):
    """The ids in main's output ``{"ids": [...]}``; ReportError otherwise."""
    try:
        ids = json.loads(text)["ids"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ReportError("printed %r" % text.strip()) from exc
    if not (isinstance(ids, list) and all(isinstance(i, str) for i in ids)):
        raise ReportError("printed %r" % text.strip())
    return ids


def refusal(ids, command):
    """The refusal for ``ids`` under ``command``, or None when there are none."""
    if not ids:
        return None
    return NOT_HANDLED.format(command=command, ids=", ".join(ids))


def main(argv=None):
    """``python carrier_entries.py FILE``: print ``{"ids": [...]}`` for FILE.

    Run by the GUI with the worker's interpreter. A file YAML cannot read exits
    :data:`UNREADABLE`; a usage error exits 2.
    """
    import yaml
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: carrier_entries.py FILE", file=sys.stderr)
        return 2
    try:
        with open(args[0], "r", encoding="utf-8") as handle:
            document = yaml.safe_load(handle)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        print("%s: %s" % (args[0], exc), file=sys.stderr)
        return UNREADABLE
    print(json.dumps({"ids": carrier_ids(document)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
