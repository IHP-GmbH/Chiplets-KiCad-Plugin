# SPDX-License-Identifier: GPL-3.0-or-later
"""The export of a routed design loads no KiCad module, by the source.

The engine and the board code share files. That is harmless as long as only
board code imports KiCad's ``pcbnew`` or ``wx``. This test reads every import
of the package, in branches no other test runs too: only the files and the
functions named below may import KiCad, or a file that does.
test_routed_cli_tier_imports.py runs the command and sees what it really loads.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1]
KICAD = {"pcbnew", "_pcbnew", "wx"}

#: Files that run only under KiCad.
KICAD_FILES = {
    "chiplet_export_action.py", "dialog_chiplet_export.py", "fill_readback.py",
    "board_snapshot_cli.py", "writers/board_stackup.py", "writers/chiplet_writer.py",
    "writers/hyperlynx_writer.py"}
#: Functions that may import KiCad, in files that an export without a board
#: loads too.
ALLOWED_FUNCTIONS = {
    ("board_file.py", "loaded_pieces"), ("board_snapshot.py", "observe_board"),
    ("die_outline.py", "_classified"), ("pad_domains.py", "validate_board_pad_domains"),
    ("pipeline/discovery.py", "_expand_text_var"), ("chiplet_export_cli.py", "main"),
    ("__init__.py", "_import_action")}
#: The functions that load a module by a computed name or path. No import
#: statement shows what they load, so they are named here.
LOADS_BY_NAME = {
    ("pipeline/export_source.py", "_module"), ("hyp_to_gds.py", "_chiplet_merge"),
    ("carrier_devices.py", "_load_library")}
LOADERS = {"import_module", "__import__", "spec_from_file_location", "run_path", "run_module"}
#: Functions that load the board code, and the top-level names that may call them.
BOARD_LOADERS = {"_module": {"BoardSource", "_chiplet_writer"},
                 "_chiplet_writer": {"BoardSource"},
                 "_import_action": {"_loaded_by_pcbnew"}}
#: The export without a board. The function that calls it may import KiCad only
#: after that call has returned.
ROUTED = "_main_routed"
HELP = ("Move the import into board code. Code that only ever runs with KiCad gets a row in "
        "KICAD_FILES or ALLOWED_FUNCTIONS, a load by name that cannot reach KiCad one in "
        "LOADS_BY_NAME.")


@pytest.fixture(scope="module")
def sources():
    names = [path.relative_to(PACKAGE) for path in PACKAGE.rglob("*.py")]
    return {name.as_posix(): (PACKAGE / name).read_text(encoding="utf-8") for name in names
            if name.parts[0] != "tests" and not any(part.startswith(".") for part in name.parts)}


def _nodes(tree, owner=None, function=None):
    """(node, the top-level name it is in, the innermost function it is in).
    What stands under a top-level ``if name():`` is in that name."""
    for node in ast.iter_child_nodes(tree):
        inner = owner, function
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = owner or node.name, node.name
        elif isinstance(node, ast.ClassDef):
            inner = owner or node.name, function
        elif isinstance(node, ast.If):
            inner = owner or _called(node.test), function
        yield (node, *inner)
        yield from _nodes(node, *inner)


def _called(node):
    """The name of what a call calls; None for another node."""
    return (getattr(node.func, "attr", getattr(node.func, "id", None))
            if isinstance(node, ast.Call) else None)


def _imported(node, package):
    """The dotted names an import statement may load; none for another node."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    parents = package[:len(package) - node.level + 1] if node.level else []
    base = ".".join([*parents, *filter(None, [node.module])])
    return [base, *(("%s.%s" % (base, alias.name)).lstrip(".") for alias in node.names)]


def problems(files):
    """What breaks the boundary in ``files``, {name: source}; one line each."""
    kicad_files = {name[:-3].replace("/", "."): name for name in KICAD_FILES}
    found, needed = [], set()
    for name, text in files.items():
        nodes = list(_nodes(ast.parse(text)))
        routed = {function: node.lineno for node, _owner, function in nodes
                  if _called(node) == ROUTED}
        for node, owner, function in nodes:
            place, called = (name, function), _called(node)
            if called:
                if called in LOADERS and place in LOADS_BY_NAME:
                    needed.add(place)
                elif called in LOADERS and name not in KICAD_FILES:
                    found.append("%s:%d loads a module by name or path" % (name, node.lineno))
                if called in BOARD_LOADERS and owner not in BOARD_LOADERS[called]:
                    found.append("%s:%d loads board code" % (name, node.lineno))
            for target in _imported(node, name.split("/")[:-1]):
                own = kicad_files.get(target.removeprefix("chiplet_export."))
                if not own and target.split(".")[0] not in KICAD:
                    continue
                if place in ALLOWED_FUNCTIONS and node.lineno > routed.get(function, 0):
                    needed.add(place)
                elif name not in KICAD_FILES:
                    said = "%s, which runs only under KiCad" % own if own else target
                    found.append("%s:%d imports %s" % (name, node.lineno, said))
    found += ["%s: %s needs its row here no more" % place
              for place in sorted((ALLOWED_FUNCTIONS | LOADS_BY_NAME) - needed)]
    found += ["%s: the file is gone, drop its row here" % name
              for name in sorted(KICAD_FILES - set(files))]
    return found


def test_an_export_without_a_board_loads_no_kicad_module(sources):
    found = problems(sources)
    assert not found, "\n".join([*found, HELP])


@pytest.mark.parametrize("name, planted, said", [
    ("layer_map.py", "import pcbnew", "imports pcbnew"),
    ("pad_domains.py", "def again(board):\n    import pcbnew", "imports pcbnew"),
    ("routed/source.py", "def ask():\n    from wx import App", "imports wx"),
    ("pipeline/orchestrator.py", "def late():\n    from ..writers import hyperlynx_writer",
     "imports writers/hyperlynx_writer.py, which runs only under KiCad"),
    ("carrier_record.py",
     "def late(name):\n    import importlib\n    importlib.import_module(name)",
     "loads a module by name or path"),
    ("pipeline/export_source.py", "def late():\n    return _module('writers.chiplet_writer')",
     "loads board code"),
    ("__init__.py", "Plugin = _import_action()", "loads board code"),
    ("writers/__init__.py", "from . import chiplet_writer",
     "imports writers/chiplet_writer.py, which runs only under KiCad"),
], ids=["at_the_top", "in_a_new_function", "wx", "a_board_writer", "by_name", "a_board_reader",
        "the_action", "a_package"])
def test_a_planted_import_is_found(sources, name, planted, said):
    line = sources[name].count("\n") + len(planted.splitlines()) + 1
    found = problems({**sources, name: "%s\n%s\n" % (sources[name], planted)})
    assert "%s:%d %s" % (name, line, said) in found


def test_the_command_loads_kicad_only_after_the_routed_export(sources):
    name, ask = "chiplet_export_cli.py", "    if args.routed_geometry:\n"
    assert ask in sources[name]
    changed = sources[name].replace(ask, "    import pcbnew\n" + ask)
    line = changed[:changed.index("    import pcbnew\n" + ask)].count("\n") + 1
    assert problems({**sources, name: changed}) == ["%s:%d imports pcbnew" % (name, line)]


def test_a_row_that_no_code_needs_is_found(sources):
    changed = sources["board_file.py"].replace("import pcbnew", "pass")
    assert problems({**sources, "board_file.py": changed}) == [
        "board_file.py: loaded_pieces needs its row here no more"]
