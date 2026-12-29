# SPDX-License-Identifier: GPL-3.0-or-later
"""A flip-chip die nobody named an interconnect method for stops the export.

Its pads would be missing from the layout and the .chiplet could not say how it
is attached. No method is taken from the code for it."""
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from chiplet_export.connection_methods import no_method_refusal
from chiplet_export.carrier_names import Names
from chiplet_export.pad_domains import PROPERTY as PAD_DOMAINS_PROPERTY
from chiplet_export.pipeline import orchestrator
from chiplet_export.pipeline.discovery import WorkerPythonNotFoundError
from chiplet_export.writers.connection_stacks import InterconnectManifestSnapshot
from chiplet_export.writers.intermediate_chiplet import (
    ChipletFacts, DieFacts, FrameFacts, emit_intermediate_chiplet,
)
from .test_orchestrator import (
    _RunExportBoard, _drc_options, _install_run_export_fakes,
)
from .test_die_outline_field import PAD_DOMAINS_PCBNEW, _writable_part

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = {"schema_version": "1.0", "default_method": "pillar",
            "methods": {"bump": {}, "pillar": {}, "tall": {}}}
SET_IT = ("Set the CONNECTION field of each die, or choose one method for all dies "
          "(Connection stack in the dialog, --connection on the command line). ")
NO_PADS = "The export would draw no pads under them. "
OFFER = "The interconnect PDK offers: pillar (its default), bump, tall."


def names(refs):
    return "No interconnect method for these flip-chip dies: %s. " % refs


@pytest.mark.parametrize("manifest,availability,offer", [
    (MANIFEST, {}, OFFER),
    (MANIFEST, {"pillar": None, "bump": "no pad cell", "tall": None},
     "The interconnect PDK offers: pillar (its default), tall."),
    # The default itself cannot be drawn on this interposer.
    (MANIFEST, {"pillar": "no pad cell"}, "The interconnect PDK offers: bump, tall."),
    ({"methods": {"x": {}}}, {}, "The interconnect PDK offers: x."),
    # The cause of the default method stands for all.
    (MANIFEST, {"bump": "no bump cell.", "pillar": "Set INTERPOSER_PDK_ROOT.",
                "tall": "no tall cell."},
     "The interconnect PDK (/kit/manifest/interconnect_methods.json) offers no method "
     "whose pads can be drawn now. "
     "Set INTERPOSER_PDK_ROOT."),
    ({"methods": {}}, {}, "The interconnect PDK (/kit/manifest/interconnect_methods.json) "
                          "declares no method."),
    (None, {}, "The interconnect PDK was not found, so its methods cannot be listed; "
               "set INTERCONNECT_PDK_ROOT."),
])
def test_the_refusal_offers_what_the_kit_can_draw(manifest, availability, offer):
    interconnect = InterconnectManifestSnapshot(manifest, root="/kit" if manifest else "")
    assert no_method_refusal(["U1", "U2"], interconnect, availability) == (
        names("U1, U2") + NO_PADS + SET_IT + offer)


def export(tmp_path, monkeypatch, *, flip_chips=("U2", "U1"), connections=None,
           manifest=MANIFEST, answer=None, **options):
    """run_export over doubles: (result, worker calls, seams, queries)."""
    def read(*_a, **_kw):
        if isinstance(connections, Exception):
            raise connections
        return dict(connections or {})

    calls, seams = _install_run_export_fakes(monkeypatch, flip_chips=flip_chips)
    monkeypatch.setattr(sys.modules["chiplet_export.writers.chiplet_writer"],
                        "read_die_connections", read)
    monkeypatch.setattr(
        orchestrator, "_load_interconnect_manifest",
        lambda *_a, **_kw: InterconnectManifestSnapshot(
            manifest, root="/selected/ic" if manifest else ""))
    queries = []

    def query(_worker, _plugin, query_options, **_kw):
        queries.append(query_options.interconnect_pdk_root)
        if isinstance(answer, Exception):
            raise answer
        return answer or {}, "query"

    monkeypatch.setattr(orchestrator, "query_connection_availability", query)
    run_options = _drc_options(tmp_path)
    for name, value in options.items():
        setattr(run_options, name, value)
    result = orchestrator.run_export(_RunExportBoard(), run_options, "/plugin",
                                     cancel_event=options.get("cancel_event"))
    return result, calls, seams, queries


def refused(tmp_path, outcome, text):
    result, calls, seams, _queries = outcome
    assert result.error == text
    assert calls == [] and seams["writer_manifests"] == []
    assert not (tmp_path / "out").exists()


def test_the_export_is_refused_before_it_creates_anything(tmp_path, monkeypatch):
    outcome = export(tmp_path, monkeypatch,
                     answer={"pillar": None, "bump": "no pad cell", "tall": None})
    refused(tmp_path, outcome, names("U1, U2") + NO_PADS + SET_IT
            + "The interconnect PDK offers: pillar (its default), tall.")
    assert outcome[3] == ["/selected/ic"]


def test_only_the_dies_without_a_method_are_named(tmp_path, monkeypatch):
    refused(tmp_path, export(tmp_path, monkeypatch, connections={"U1": "bump"}),
            names("U2") + NO_PADS + SET_IT + OFFER)


def test_an_entry_that_says_none_is_not_the_method_for_all_dies(tmp_path, monkeypatch):
    refused(tmp_path, export(tmp_path, monkeypatch, connection_type="pillar",
                             die_connections={"U1": ""}),
            names("U1") + NO_PADS + SET_IT + OFFER)


def test_a_blank_method_for_all_dies_is_none(tmp_path, monkeypatch):
    refused(tmp_path, export(tmp_path, monkeypatch, connection_type=" "),
            names("U1, U2") + NO_PADS + SET_IT + OFFER)


def test_a_given_pillar_layout_names_no_method_either(tmp_path, monkeypatch):
    # Its pads are drawn already, so what the worker can draw is not asked.
    outcome = export(tmp_path, monkeypatch, cupillar_gds="/given/pillars.gds",
                     answer=dict.fromkeys(MANIFEST["methods"], "no pad cell"))
    refused(tmp_path, outcome,
            names("U1, U2") + "The .chiplet cannot name how they are attached. "
            + SET_IT + OFFER)
    assert outcome[3] == []


def test_without_an_interconnect_pdk_the_worker_is_not_asked(tmp_path, monkeypatch):
    outcome = export(tmp_path, monkeypatch, manifest=None)
    refused(tmp_path, outcome, names("U1, U2") + NO_PADS + SET_IT
            + "The interconnect PDK was not found, so its methods cannot be listed; "
              "set INTERCONNECT_PDK_ROOT.")
    assert outcome[3] == []


@pytest.mark.parametrize("no_answer", [
    orchestrator.ConnectionAvailabilityError("worker exited 1"),
    WorkerPythonNotFoundError("no Python with klayout")])
def test_a_worker_that_gives_no_answer_leaves_every_method_in_the_list(
        tmp_path, monkeypatch, no_answer):
    refused(tmp_path, export(tmp_path, monkeypatch, answer=no_answer),
        names("U1, U2") + NO_PADS + SET_IT + OFFER)


@pytest.mark.parametrize("answer", [
    None, orchestrator.ConnectionAvailabilityError("cancelled")])
def test_a_cancel_while_the_worker_is_asked_is_no_refusal(tmp_path, monkeypatch, answer):
    result, calls, _seams, _queries = export(
        tmp_path, monkeypatch, cancel_event=types.SimpleNamespace(is_set=lambda: True),
        answer=answer)
    assert result.cancelled and not result.error and calls == []


def test_fields_that_cannot_be_read_are_not_called_empty(tmp_path, monkeypatch):
    refused(tmp_path, export(tmp_path, monkeypatch, connections=RuntimeError("no such field")),
            "Cannot read the CONNECTION fields of the dies: no such field")


@pytest.mark.parametrize("given,methods", [
    ({"connection_type": "tall"}, {"U1": "tall", "U2": "tall"}),
    ({"connection_type": "tall", "die_connections": {"U1": "bump"}},
     {"U1": "bump", "U2": "tall"}),
    ({"connections": {"U1": "bump", "U2": "pillar"}}, {"U1": "bump", "U2": "pillar"}),
])
def test_the_writer_gets_the_method_of_each_die(tmp_path, monkeypatch, given, methods):
    result, calls, seams, queries = export(tmp_path, monkeypatch, **given)
    assert "No interconnect method" not in result.error and calls
    assert seams["writer_die_methods"] == [methods] and queries == []


def test_the_command_line_ends_with_1(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "_cli_no_method_under_test", PLUGIN_ROOT / "chiplet_export_cli.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    calls, _seams = _install_run_export_fakes(monkeypatch, flip_chips=["U1"])
    monkeypatch.setitem(sys.modules, "pcbnew", types.SimpleNamespace(
        LoadBoard=lambda _path: _RunExportBoard()))
    monkeypatch.setattr(orchestrator, "_load_interconnect_manifest",
                        lambda *_a, **_kw: InterconnectManifestSnapshot(None))
    board = tmp_path / "board.kicad_pcb"
    board.touch()
    assert cli.main(["--board", str(board), "--output-dir", str(tmp_path / "out")]) == 1
    assert names("U1") + NO_PADS + SET_IT in capsys.readouterr().out
    assert calls == [] and not (tmp_path / "out").exists()


def die(ref, orientation="flip_chip"):
    return DieFacts(ref=ref, technology=None, layout="d.gds", orientation=orientation,
                    width_um=100.0, height_um=100.0, x_iu=0, y_iu=0, front=True,
                    rotation_deg=0.0)


def test_the_chiplet_names_the_method_each_die_was_given(tmp_path):
    facts = ChipletFacts(
        board_name="b", interconnect_adapter="", die_technologies={},
        frame=FrameFacts(width_iu=1, height_iu=1), thickness_iu=1,
        carriers=(), dies=(die("U1"), die("U2"), die("U3"), die("U4", "face_up")))
    out = tmp_path / "b.chiplet"
    emit_intermediate_chiplet(facts, Names("intm4tm2", "intm4tm2", ""), str(out), "connection_stacks: {}\n",
                              {"U1": "bump", "U2": "a: b", "U4": "bump"})
    components = out.read_text(encoding="utf-8").split("  - id: ")
    said = {part.split("\n")[0]: [line.strip() for line in part.split("\n")
                                  if line.startswith("    connection: ")]
            for part in components if part.startswith("U")}
    assert said == {"U1": ["connection: bump"], "U2": ['connection: "a: b"'],
                    "U3": [], "U4": []}


def test_the_flip_chips_of_a_board_are_the_dies_the_chiplet_writes(monkeypatch):
    monkeypatch.setitem(sys.modules, "pcbnew", PAD_DOMAINS_PCBNEW)
    from chiplet_export.writers import chiplet_writer
    monkeypatch.setattr(chiplet_writer, "pcbnew", PAD_DOMAINS_PCBNEW)
    flip = {"ORIENTATION": "flip_chip"}
    parts = [
        _writable_part("U2", flip), _writable_part("U1", flip),
        _writable_part("U3", {"ORIENTATION": "face_up"}), _writable_part("U4"),
        # A die that keeps the size of its archived pin list is a die too.
        _writable_part("U5", {**flip, PAD_DOMAINS_PROPERTY: "marked"}),
        _writable_part("J1", {**flip, "IO_CLASS": "wire_bond"}),
        _writable_part("C1", {**flip, "Model": "cap_cmim"}),
        _writable_part("X1", flip, attributes=PAD_DOMAINS_PCBNEW.FP_EXCLUDE_FROM_BOM)]
    board = types.SimpleNamespace(Footprints=lambda: parts)
    assert chiplet_writer.list_flip_chip_refs(board) == ["U1", "U2", "U5"]
