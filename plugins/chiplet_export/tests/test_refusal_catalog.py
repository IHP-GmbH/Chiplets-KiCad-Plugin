# SPDX-License-Identifier: GPL-3.0-or-later
"""The refusal-id catalog, ``refusals.json``, against the ids the source spells.

The documentation builds its table of the export's refusal ids from the catalog,
so the catalog has to hold exactly the ids the code can put in front of a
reader. The source is read, not imported: an id is the first argument of a
``CarrierPackageRefused(...)`` call, or a string constant that starts with
``ID: ``. A raised id with no row fails here, and so does a row nothing raises.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

EXPORT = Path(__file__).resolve().parents[1]
CATALOG = EXPORT / "refusals.json"
OWNERS = {"chiplet-spec", "chiplet_kicad_plugin"}
ID = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
PREFIX = re.compile(r"^(%s): " % ID.pattern)
RAISERS = {"CarrierPackageRefused"}


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _callee(call):
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)


def ids_in_source(text):
    """The refusal ids one module's source spells."""
    tree = ast.parse(text)
    docs = _docstrings(tree)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _callee(node) in RAISERS and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) \
                    and ID.fullmatch(first.value):
                found.add(first.value)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in docs:
            match = PREFIX.match(node.value)
            if match:
                found.add(match.group(1))
    return found


def source_ids(root=EXPORT):
    found = set()
    for path in sorted(root.rglob("*.py")):
        if "tests" in path.relative_to(root).parts:
            continue
        found |= ids_in_source(path.read_text(encoding="utf-8"))
    return found


def load_catalog(path=CATALOG):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def catalog_errors(data):
    """What is wrong with the catalog's shape; empty when nothing is."""
    errors = []
    expected = {"format", "version", "tool", "scope", "readers", "refusals"}
    if set(data) != expected:
        errors.append("top-level keys %s, not %s" % (sorted(data), sorted(expected)))
    if data.get("format") != "chiplet-export-refusals" or data.get("version") != 1:
        errors.append("format/version is %r/%r" % (data.get("format"), data.get("version")))
    rows = data.get("refusals")
    if not isinstance(rows, list) or not rows:
        return errors + ["refusals is not a non-empty list"]
    ids = [row.get("id") for row in rows if isinstance(row, dict)]
    if len(ids) != len(rows) or ids != sorted(set(ids)):
        errors.append("ids are not sorted and unique: %r" % ids)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) \
                or not ID.fullmatch(row["id"]):
            errors.append("row %r has no id" % (row,))
            continue
        if row.get("owner") not in OWNERS:
            errors.append("%s: owner %r" % (row["id"], row.get("owner")))
        own = row.get("owner") == "chiplet_kicad_plugin"
        keys = {"id", "owner", "meaning"} if own else {"id", "owner"}
        if set(row) != keys:
            errors.append("%s: keys %s, not %s" % (row["id"], sorted(row), sorted(keys)))
        elif own and not (isinstance(row["meaning"], str) and row["meaning"].strip()):
            errors.append("%s: empty meaning" % row["id"])
    return errors


def test_the_catalog_has_its_shape():
    assert catalog_errors(load_catalog()) == []


def test_the_catalog_holds_exactly_the_ids_the_source_spells():
    catalog = {row["id"] for row in load_catalog()["refusals"]}
    spelled = source_ids()
    assert sorted(spelled - catalog) == [], "raised, with no row"
    assert sorted(catalog - spelled) == [], "a row nothing raises"


@pytest.mark.parametrize("text, expected", [
    ('raise CarrierPackageRefused("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('raise layer_map.CarrierPackageRefused("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('raise FabParamsRefused("PACKAGE_Y: method m")', {"PACKAGE_Y"}),
    ('offenders.append((i, "CARRIER_Z: the " + t))', {"CARRIER_Z"}),
    ('def f():\n    """DIE_OUTLINE_LAYER: a field."""', set()),
    ('os.environ.get("INTERPOSER_PDK_ROOT")', set()),
    ('raise CarrierPackageRefused(name, "t")', set()),
    ('print("ERROR: track ends refused")', set()),
])
def test_the_census_reads_raises_not_names(text, expected):
    assert ids_in_source(text) == expected


@pytest.mark.parametrize("change", ["drop_row", "unsorted", "meaning_on_spec_row",
                                    "no_meaning_on_plugin_row", "unknown_owner"])
def test_a_broken_catalog_is_seen(change):
    data = load_catalog()
    rows = data["refusals"]
    spec = next(row for row in rows if row["owner"] == "chiplet-spec")
    own = next(row for row in rows if row["owner"] == "chiplet_kicad_plugin")
    if change == "drop_row":
        rows.remove(spec)
        assert {row["id"] for row in rows} != source_ids()
        return
    if change == "unsorted":
        rows.reverse()
    elif change == "meaning_on_spec_row":
        spec["meaning"] = "text"
    elif change == "no_meaning_on_plugin_row":
        del own["meaning"]
    elif change == "unknown_owner":
        spec["owner"] = "packaging-flow"
    assert catalog_errors(data) != []
