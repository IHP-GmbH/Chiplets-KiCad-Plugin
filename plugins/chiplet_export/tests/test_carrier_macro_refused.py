# SPDX-License-Identifier: GPL-3.0-or-later
"""An assembly with carrier devices is refused, never drawn without them.

From packaging-flow's finalize onward, a carrier device (a cmim, a TFR) can be
an assembly component with ``type: carrier_macro``. This plugin draws none of
them yet, and the vendored reader takes such a component without a word. So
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
import os
import sys
from pathlib import Path

import pytest

db = pytest.importorskip("klayout.db")
yaml = pytest.importorskip("yaml")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import hyp_to_gds as h  # noqa: E402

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
    """The CLI's own program name and the KiCad action's label, read from them."""
    cli = (PLUGIN_ROOT / "chiplet_export_cli.py").read_text(encoding="utf-8")
    action = (PLUGIN_ROOT / "chiplet_export_action.py").read_text(encoding="utf-8")
    assert 'prog="chiplet-export"' in cli
    assert 'self.name = "Chiplet Export"' in action


def _with_carrier_devices(path, ids=("C1", "C7")):
    """``path``'s assembly with a carrier_macro component per id, between dies."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    data["components"][1:1] = [{"id": ref, "type": "carrier_macro", "device": "cap_cmim"}
                                for ref in ids]
    Path(path).write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return str(path)


def _layout_files(out):
    return sorted(p.name for p in (Path(out) / "layout").iterdir())


def _update(tmp_path):
    _hyp, _die, out, chiplet = _board(tmp_path)
    carrier = _with_carrier_devices(chiplet)
    ok = h.update_chiplet_file(carrier, "/nonexistent_interposer.gds",
                               bbox=(0.0, 0.0, 2000.0, 1000.0), die_outline_exempt=["U1"])
    return ok, carrier, out


def _convert(tmp_path):
    hyp, _die, out, chiplet = _board(tmp_path)
    carrier = _with_carrier_devices(chiplet)
    ok = h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=carrier, die_outline_exempt=["U1"])
    return ok, carrier, out


def _convert_with_system(tmp_path):
    hyp, _die, out, chiplet = _board(tmp_path)
    system = tmp_path / "design.chiplet"
    system.write_text(Path(chiplet).read_text(encoding="utf-8"), encoding="utf-8")
    carrier = _with_carrier_devices(system)
    ok = h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=chiplet, system_chiplet_path=carrier,
        die_outline_exempt=["U1"])
    return ok, carrier, out


@pytest.mark.parametrize("route", [_update, _convert, _convert_with_system],
                         ids=["update_chiplet_file", "the .chiplet to update", "--system-chiplet"])
def test_the_finalizer_refuses_an_assembly_with_carrier_devices(tmp_path, capsys, route):
    ok, carrier, out = route(tmp_path)
    said = capsys.readouterr()
    assert ok is False, said.err
    assert FINALIZER_LINE in said.err.splitlines() or ("ERROR: " + FINALIZER_LINE) in said.err, said.err
    assert [c["id"] for c in yaml.safe_load(Path(carrier).read_text(encoding="utf-8"))["components"]
            if c.get("type") == "carrier_macro"] == ["C1", "C7"], "the fixture lost its entries"
    assert _layout_files(out) == []


def test_the_refusal_leaves_the_file_as_it_was(tmp_path, capsys):
    _hyp, _die, _out, chiplet = _board(tmp_path)
    carrier = _with_carrier_devices(chiplet)
    before = Path(carrier).read_bytes()
    assert h.update_chiplet_file(carrier, "/nonexistent_interposer.gds",
                                 bbox=(0.0, 0.0, 2000.0, 1000.0), die_outline_exempt=["U1"]) is False
    assert Path(carrier).read_bytes() == before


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
