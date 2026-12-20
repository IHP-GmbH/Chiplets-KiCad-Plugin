# SPDX-License-Identifier: GPL-3.0-or-later
"""A source with carrier device entries never reaches the exporter's model.

Source format 1.6 adds ``system.macros``: carrier devices (a cmim, a TFR)
placed on the carrier. The plugin models none of them yet. A reader that took
such a file and left the entries out would draw a carrier without its devices
and say nothing, so every ``.chiplet`` the finalizer reads must refuse the
file instead.

Entries live only under ``system``, and every read here goes through the
vendored reader without ``allow_source`` (held by
``test_vendored_copies.py``), which refuses a document with a ``system``
block whatever its version. These cases run that file through each read: the
assembly given to update a ``.chiplet``, the same through the worker, and the
System ``.chiplet`` given beside a real assembly. Each must refuse it by name,
leave it as it was, and write nothing.

Outcome space, written before the code: the read refuses it as a source and
writes nothing (pass); it returns success, or fails for another reason, or
writes a file (fail); the copy reads the file as an older format (the control
fails, so the fixture is not the 1.6 file it claims to be).
"""
import os
import sys
import warnings
from pathlib import Path

import pytest

db = pytest.importorskip("klayout.db")
pytest.importorskip("yaml")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import hyp_to_gds as h  # noqa: E402

from .test_die_outline_finalize import _LYP, _board  # noqa: E402

#: Two dies and one carrier device entry, its plates on the two rails.
SOURCE = '''\
# A two-die source with one carrier device entry (format 1.6).
format_version: "1.6"
requires_reader: "1.6"
_metadata:
  finalize_required: true
  finalizer: "packaging-flow run"
assembly:
  name: two_die
  units: um
interposer:
  adapter: intm4tm2
system:
  carrier: {technology: intm4tm2, top_cell: CF_CARRIER, size: [2000, 3200]}
  dies:
    - {id: U1, die: dies/DRIVER, at: [1000, 2200], rotation: 0, method: cupillar_opt1, thickness: 750}
    - {id: U2, die: dies/ECHO, at: [1000, 1000], rotation: 180, method: cupillar_opt1, thickness: 750}
  macros:
    - {id: C1, device: cap_cmim, params: {w: 10.0}, at: [500, 1600]}
  rails:
    - {name: VDD, class: power, ports: [U1.VDD, U2.VDD, C1.PLUS]}
    - {name: VSS, class: ground, ports: [U1.VSS, U2.VSS, C1.MINUS]}
'''

#: The vendored reader's own words for a source given where an assembly is read.
REFUSED_AS_SOURCE = "this is a source .chiplet (it has a top-level 'system' block)"


@pytest.fixture(autouse=True)
def _mount_plane(attach_frame_pdk):
    """The worker reads the mount plane before the System .chiplet, so each run
    here reads it from the fixture PDK root and reaches the read under test."""


def _files(root):
    return sorted(str(p.relative_to(root)) for p in Path(root).rglob("*") if p.is_file())


def test_the_copy_reads_the_fixture_as_a_1_6_source_with_its_entry():
    """The control: read as a source, the file is format 1.6 with no newer-minor
    warning and carries entry C1, so the refusals below are of that file."""
    cfio = h._vendored_cfio()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        data = cfio.loads(SOURCE, allow_source=True)
    assert data["format_version"] == "1.6"
    assert [entry["id"] for entry in data["system"]["macros"]] == ["C1"]


def _update(tmp_path, source):
    return h.update_chiplet_file(str(source), "/nonexistent_interposer.gds",
                                 bbox=(0.0, 0.0, 2000.0, 1000.0))


def _convert(tmp_path, source):
    hyp, _die, out, _chiplet = _board(tmp_path)
    return h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=str(source))


def _convert_with_system(tmp_path, source):
    hyp, _die, out, chiplet = _board(tmp_path)
    return h.convert_hyp_to_gds(
        hyp_path=hyp, output_path=str(out / "layout" / "demo_interposer.gds"),
        lyp_path=_LYP, with_chiplets=True,
        complete_output_path=str(out / "layout" / "demo_complete.gds"),
        chiplet_file_path=chiplet, system_chiplet_path=str(source),
        # Exempt, so the die outline check passes and the run reaches the read.
        die_outline_exempt=["U1"])


@pytest.mark.parametrize("route", [_update, _convert, _convert_with_system],
                         ids=["update_chiplet_file", "worker assembly", "worker system chiplet"])
def test_each_read_refuses_a_source_with_an_entry_and_writes_nothing(tmp_path, capsys, route):
    source = tmp_path / "system.chiplet"
    source.write_text(SOURCE, encoding="utf-8")
    ok = route(tmp_path / "board", source)
    after = _files(tmp_path)
    said = capsys.readouterr()
    assert ok is False, said.err
    assert REFUSED_AS_SOURCE in said.err, said.err
    assert source.read_text(encoding="utf-8") == SOURCE
    written = [name for name in after
               if name.startswith(os.path.join("board", "out", "layout") + os.sep)]
    assert written == [], written
