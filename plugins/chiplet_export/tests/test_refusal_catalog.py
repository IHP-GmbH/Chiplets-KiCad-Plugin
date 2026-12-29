# SPDX-License-Identifier: GPL-3.0-or-later
"""The refusal-id catalog, ``refusals.json``, against the ids the source names.

The documentation builds its table of the export's refusal ids from the catalog,
so the catalog has to hold exactly the ids the code can put in front of a
reader. The source is read, not imported. An id is found four ways:

* the message id given to a ``...Refused(...)`` call, as its first argument or
  as ``message_id=``, spelled there or held by a module-level name;
* the id ``"%s: ..." % (id, ...)`` puts at the front of a message;
* an id followed by ``": "`` anywhere in a string, f-string pieces included;
* the pair ``(id, reason)`` a function returns, as the format library's copied
  rules do.

Docstrings do not count. An id built by concatenation (``"PACKAGE_X" + ": "``)
is not seen; write it as one of the forms above. A raised id with no row fails
here, and so does a row nothing raises.

A row with no ``meaning`` takes its wording from chiplet-spec's package
validator, so its id must be one that validator names at the pin this repo
vendors chiplet-spec at.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from .conftest import chiplet_spec_pin, spec_blob, spec_root

EXPORT = Path(__file__).resolve().parents[1]
CATALOG = EXPORT / "refusals.json"
SPEC_IDS_FILE = "reference/python/chiplet_format_io/technology_package.py"
ID = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
IN_TEXT = re.compile(r"(?<![A-Za-z0-9_])(%s): " % ID.pattern)


def _docstrings(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _module_strings(tree):
    """Module-level ``NAME = "..."`` assignments."""
    names = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = node.value.value
    return names


def _callee(call):
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def ids_in_source(text):
    """The refusal ids one module's source names."""
    tree = ast.parse(text)
    docs = _docstrings(tree)
    names = _module_strings(tree)

    def as_id(node):
        if isinstance(node, ast.Name):
            value = names.get(node.id)
        elif isinstance(node, ast.Constant):
            value = node.value
        else:
            return None
        return value if isinstance(value, str) and ID.fullmatch(value) else None

    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _callee(node).endswith(
                ("Refused", "TechnologyPackageError")):
            given = node.args[:1] + [k.value for k in node.keywords
                                     if k.arg == "message_id"]
            found |= {i for i in map(as_id, given) if i}
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) \
                and isinstance(node.left, ast.Constant) \
                and isinstance(node.left.value, str) \
                and node.left.value.startswith("%s: ") \
                and isinstance(node.right, ast.Tuple) and node.right.elts:
            first = as_id(node.right.elts[0])
            if first:
                found.add(first)
        elif isinstance(node, ast.Return) and node.value is not None:
            found |= {i for pair in ast.walk(node.value)
                      if isinstance(pair, ast.Tuple) and len(pair.elts) == 2
                      for i in [as_id(pair.elts[0])] if i}
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and id(node) not in docs:
            found |= set(IN_TEXT.findall(node.value))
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
    expected = {"format", "version", "scope", "readers", "refusals"}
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
        elif not set(row) <= {"id", "meaning"}:
            errors.append("%s: keys %s" % (row["id"], sorted(row)))
        elif "meaning" in row and not (isinstance(row["meaning"], str)
                                       and row["meaning"].strip()):
            errors.append("%s: empty meaning" % row["id"])
    return errors


def spec_message_ids(source):
    """The keys of chiplet-spec's ``MESSAGE_IDS`` in the validator's source."""
    for node in ast.parse(source).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == "MESSAGE_IDS":
            return {key.value for key in node.value.keys}
    raise AssertionError("no MESSAGE_IDS in %s" % SPEC_IDS_FILE)


def test_the_catalog_has_its_shape():
    assert catalog_errors(load_catalog()) == []


def test_the_catalog_holds_exactly_the_ids_the_source_names():
    catalog = {row["id"] for row in load_catalog()["refusals"]}
    named = source_ids()
    assert sorted(named - catalog) == [], "raised, with no row"
    assert sorted(catalog - named) == [], "a row nothing raises"


def test_rows_without_meaning_are_worded_by_chiplet_spec_at_the_pin():
    root = spec_root()
    if root is None:
        pytest.skip("no chiplet-spec checkout")
    # The package's own faults are worded where the vendored package rules come from.
    commit, _, _ = chiplet_spec_pin(EXPORT / "vendor" / "package_rules.SOURCE")
    worded = spec_message_ids(spec_blob(root, commit, SPEC_IDS_FILE).decode())
    borrowed = {row["id"] for row in load_catalog()["refusals"] if "meaning" not in row}
    assert sorted(borrowed - worded) == []


@pytest.mark.parametrize("text, expected", [
    ('raise CarrierPackageRefused("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('raise layer_map.CarrierPackageRefused("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('raise OtherRefused("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('raise CarrierPackageRefused(message_id="PACKAGE_X", text="t")', {"PACKAGE_X"}),
    ('X = "PACKAGE_X"\nraise CarrierPackageRefused(X, "t")', {"PACKAGE_X"}),
    ('raise TrackEndRefused("%s: %s" % ("PACKAGE_X", t))', {"PACKAGE_X"}),
    ('raise FabParamsRefused("PACKAGE_X: method m")', {"PACKAGE_X"}),
    ('raise E(f"{where}: PACKAGE_X: the file")', {"PACKAGE_X"}),
    ('offenders.append((i, "CARRIER_X: the " + t))', {"CARRIER_X"}),
    ('def f():\n    return None, ("PACKAGE_X", "t")', {"PACKAGE_X"}),
    ('def f():\n    return "INTERPOSER_PDK_ROOT"', set()),
    ('def f():\n    """DIE_OUTLINE_LAYER: a field."""', set()),
    ('os.environ.get("INTERPOSER_PDK_ROOT")', set()),
    ('raise CarrierPackageRefused(name, "t")', set()),
    ('print("ERROR: track ends refused")', set()),
    ('print("see MY_PACKAGE_X:y")', set()),
])
def test_the_census_reads_raises_not_names(text, expected):
    assert ids_in_source(text) == expected


def _unsorted(data):
    data["refusals"].reverse()


def _empty_meaning(data):
    next(r for r in data["refusals"] if "meaning" in r)["meaning"] = " "


def _extra_row_key(data):
    data["refusals"][0]["owner"] = "chiplet-spec"


def _extra_top_key(data):
    data["tool"] = "chiplet-export"


def _duplicate(data):
    data["refusals"].insert(0, dict(data["refusals"][0]))


@pytest.mark.parametrize("break_it", [_unsorted, _empty_meaning, _extra_row_key,
                                      _extra_top_key, _duplicate])
def test_a_broken_catalog_is_seen(break_it):
    data = load_catalog()
    break_it(data)
    assert catalog_errors(data) != []
