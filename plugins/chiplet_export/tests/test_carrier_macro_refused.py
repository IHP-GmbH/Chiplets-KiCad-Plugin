# SPDX-License-Identifier: GPL-3.0-or-later
"""An assembly with carrier devices is refused, never drawn without them.

From packaging-flow's finalize onward, a carrier device (a cmim, a TFR) can be
an assembly component with ``type: carrier_macro``. This plugin draws none of
them yet, and the vendored reader takes a complete one without a word. So
each place that reads an assembly refuses it, in the shared words of
chiplet-spec's source commands, naming the entries:

- the finalizer's reads, as ``chiplet-export`` runs them: the head read of the
  ``.chiplet`` to update, ``update_chiplet_file``, and the ``--system-chiplet``
  input;
- the KiCad export, which owns ``components`` and rebuilds it from the board,
  so a device already in the target ``.chiplet`` would be dropped.

Each refuses before it writes: the file keeps its bytes and no layout is
written. Outcome space, written before the code: refused in these words, file
unchanged, nothing written (pass); success, another refusal, or a write (fail).
"""
import sys
from pathlib import Path

import pytest

db = pytest.importorskip("klayout.db")
yaml = pytest.importorskip("yaml")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import hyp_to_gds as h  # noqa: E402
import carrier_entries  # noqa: E402

from .carrier_design import add_carrier_devices  # noqa: E402
from .test_die_outline_finalize import _LYP, _board  # noqa: E402
from .test_run_export_canonical_preservation import _run  # noqa: E402

#: chiplet-spec 1.34.0's NOT_HANDLED (description/tests/test_source_macros.py),
#: byte for byte: one text for every command that does not handle entries yet.
NOT_HANDLED = ("{command}: this file has carrier entries ({ids}), which {command} does not handle "
               "yet; it refuses the file rather than leave them out")
#: The two names a person sees: the command the flow runs, and KiCad's menu label.
FINALIZER_LINE = NOT_HANDLED.format(command="chiplet-export", ids="C1, C7")
EXPORT_LINE = NOT_HANDLED.format(command="Chiplet Export", ids="C1")


@pytest.fixture(autouse=True)
def _mount_plane(attach_frame_pdk):
    """The worker reads the mount plane first, so each run reaches the read."""


def test_the_names_are_the_ones_on_screen():
    """The CLI's prog and the KiCad action's label are these constants (the
    action imports pcbnew, so only the CLI is built here)."""
    import chiplet_export_cli
    assert chiplet_export_cli._build_parser().prog == "chiplet-export"
    assert carrier_entries.FINALIZER == "chiplet-export"
    assert carrier_entries.KICAD_EXPORT == "Chiplet Export"


def test_the_ids_are_the_carrier_components_in_file_order():
    document = {"components": [{"id": "C7", "type": "carrier_macro"}, {"id": "U1", "type": "die"},
                               {"id": "C1", "type": "carrier_macro"}, "not a mapping"]}
    assert carrier_entries.carrier_ids(document) == ["C7", "C1"]
    assert carrier_entries.carrier_ids({"components": None}) == []
    assert carrier_entries.carrier_ids(None) == []
    assert carrier_entries.refusal([], carrier_entries.FINALIZER) is None


@pytest.mark.parametrize("text", ['{"ids": ["C1"]', '{"id": []}', '{"ids": "C1"}', '{"ids": [1]}', ""])
def test_a_report_that_is_not_the_one_main_prints_is_refused(text):
    with pytest.raises(carrier_entries.ReportError):
        carrier_entries.parse_report(text)


def test_main_reports_the_ids_and_exits_unreadable_on_bad_yaml(tmp_path, capsys):
    good = tmp_path / "good.chiplet"
    good.write_text("components:\n  - {id: C1, type: carrier_macro}\n", encoding="utf-8")
    assert carrier_entries.main([str(good)]) == 0
    assert carrier_entries.parse_report(capsys.readouterr().out) == ["C1"]
    bad = tmp_path / "bad.chiplet"
    bad.write_text("components: [\n", encoding="utf-8")
    assert carrier_entries.main([str(bad)]) == carrier_entries.UNREADABLE


def _with_carrier_devices(path, ids=("C1", "C7")):
    """``path``'s assembly with a carrier_macro component per id, between dies."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    add_carrier_devices(data, [{"id": ref, "device": "cap_cmim"} for ref in ids], at=1)
    Path(path).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(path)


def _layout_files(out):
    return sorted(p.name for p in (Path(out) / "layout").iterdir())


def _update(tmp_path):
    _hyp, _die, out, chiplet = _board(tmp_path)
    carrier = _with_carrier_devices(chiplet)
    before = Path(carrier).read_bytes()
    ok = h.update_chiplet_file(carrier, "/nonexistent_interposer.gds",
                               bbox=(0.0, 0.0, 2000.0, 1000.0), die_outline_exempt=["U1"])
    return ok, carrier, out, before


def _convert(tmp_path):
    hyp, _die, out, chiplet = _board(tmp_path)
    carrier = _with_carrier_devices(chiplet)
    before = Path(carrier).read_bytes()
    ok = h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=carrier, die_outline_exempt=["U1"])
    return ok, carrier, out, before


def _convert_with_system(tmp_path):
    hyp, _die, out, chiplet = _board(tmp_path)
    system = tmp_path / "design.chiplet"
    system.write_text(Path(chiplet).read_text(encoding="utf-8"), encoding="utf-8")
    carrier = _with_carrier_devices(system)
    before = Path(carrier).read_bytes()
    ok = h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=chiplet, system_chiplet_path=carrier,
        die_outline_exempt=["U1"])
    return ok, carrier, out, before


@pytest.mark.parametrize("route", [_update, _convert, _convert_with_system],
                         ids=["update_chiplet_file", "the .chiplet to update", "--system-chiplet"])
def test_the_finalizer_refuses_an_assembly_with_carrier_devices(tmp_path, capsys, route):
    ok, carrier, out, before = route(tmp_path)
    said = capsys.readouterr()
    assert ok is False, said.err
    assert ("ERROR: " + FINALIZER_LINE) in said.err.splitlines(), said.err
    assert Path(carrier).read_bytes() == before
    assert _layout_files(out) == []


#: An existing canonical .chiplet with one carrier device, as the KiCad export
#: would find it in its output folder.
CANONICAL_WITH_DEVICE = (
    'format_version: "1.0"\n'
    'assembly:\n'
    '  name: demo\n'
    'components:\n'
    '  - id: interposer\n'
    '    position:\n'
    '      x: 100.0\n'
    '      y: 50.0\n'
    '  - {id: C1, type: carrier_macro, device: cap_cmim}\n'
    'flow:\n'
    '  steps: []\n'
).encode("utf-8")


@pytest.mark.parametrize("force", [False, True])
def test_the_kicad_export_refuses_to_rebuild_away_a_carrier_device(tmp_path, force):
    """components is the exporter's own block, so an export would rebuild it from
    the board and drop C1. force overrides the hand-edit tripwire, not this."""
    probe, after = _run(tmp_path, canonical_bytes=CANONICAL_WITH_DEVICE, force=force)
    assert EXPORT_LINE in probe["error"], probe["error"]
    assert after == CANONICAL_WITH_DEVICE
    assert not [name for name in probe["listing"]
                if name == ".board.chiplet.staging" or name.endswith(".unfinalized")], probe["listing"]


def test_an_export_that_cannot_check_refuses(tmp_path):
    """The worker command that lists the entries does not run: the export cannot
    know what it would drop, so it refuses rather than go on."""
    probe, after = _run(tmp_path, canonical_bytes=CANONICAL_WITH_DEVICE, extra_setup='''
        orc.CARRIER_ENTRIES_SCRIPT = "no_such_carrier_entries.py"
    ''')
    assert probe["error"].startswith(
        "Could not check the existing .chiplet for carrier entries ("), probe["error"]
    assert "The file on disk is unchanged." in probe["error"]
    assert after == CANONICAL_WITH_DEVICE


#: Valid UTF-8 with a top-level layout the exporter models, which YAML cannot read.
CANONICAL_BAD_YAML = CANONICAL_WITH_DEVICE.replace(
    b"  steps: []\n", b"  steps: [\n")

#: The export with the carrier check taken out, for the differential below.
_WITHOUT_THE_CHECK = '''
    orc.carrier_entries_refusal = lambda *_a, **_kw: None
'''


@pytest.mark.parametrize("force", [False, True])
def test_a_file_yaml_cannot_read_is_left_to_the_existing_guards(tmp_path, force):
    """The check answers nothing about such a file: the export ends as it would
    without the check, so force keeps overwriting a corrupt canonical."""
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    probe, after = _run(tmp_path / "with", canonical_bytes=CANONICAL_BAD_YAML, force=force)
    control, control_after = _run(tmp_path / "without", canonical_bytes=CANONICAL_BAD_YAML,
                                  force=force, extra_setup=_WITHOUT_THE_CHECK)
    assert "carrier entries" not in probe["error"], probe["error"]
    assert probe["error"].replace(str(tmp_path / "with"), "") == \
        control["error"].replace(str(tmp_path / "without"), "")
    assert after == control_after


def test_a_cancel_during_the_check_is_a_cancel(tmp_path):
    """Cancel pressed while the check runs ends the export as cancelled, with no
    refusal shown and the file as it was."""
    probe, after = _run(tmp_path, canonical_bytes=CANONICAL_WITH_DEVICE, extra_setup='''
        import threading as _threading
        _cancel = _threading.Event()
        _check = orc.carrier_entries_refusal

        def _cancelled_check(*args, **kwargs):
            _cancel.set()
            return _check(*args, **kwargs)

        orc.carrier_entries_refusal = _cancelled_check
        _run_export = orc.run_export
        orc.run_export = lambda *a, **kw: _run_export(*a, cancel_event=_cancel, **kw)
    ''')
    assert probe["error"] == ""
    assert after == CANONICAL_WITH_DEVICE
