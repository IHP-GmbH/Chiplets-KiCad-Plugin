# SPDX-License-Identifier: GPL-3.0-or-later
"""No-fill keep-outs read from boards KiCad wrote, with the real pcbnew.

fixtures/nofill_keepouts holds two boards pcbnew.SaveBoard wrote
(make_boards.py): one with a polygon, a rectangle and a rule area on
NoMetFiller and on TM2.nofill, and its copy with one circle added. The first
must give exactly those six regions and nothing refused; the second must
refuse the circle by layer, kind and place. Every other board of the corpus
must give no refusal either.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

pcbnew = pytest.importorskip(
    "pcbnew", reason="needs pcbnew (KiCad Python)")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT.parent))

from chiplet_export.writers.chiplet_writer import (  # noqa: E402
    write_nofill_regions_json,
)

KEEPOUTS = PLUGIN_ROOT / "tests" / "fixtures" / "nofill_keepouts"
_spec = importlib.util.spec_from_file_location(
    "nofill_make_boards", KEEPOUTS / "make_boards.py")
make_boards = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make_boards)

BOARD = KEEPOUTS / make_boards.BOARD
CIRCLE_BOARD = KEEPOUTS / make_boards.CIRCLE_BOARD


def _corpus():
    boards = sorted((PLUGIN_ROOT / "tests" / "fixtures").glob("**/*.kicad_pcb"))
    for base in PLUGIN_ROOT.parents:
        examples = base / "examples"
        if examples.is_dir():
            boards.extend(sorted(examples.glob("*/kicad/*.kicad_pcb")))
    return [board for board in boards if board != CIRCLE_BOARD]


CORPUS = _corpus()


def _read(board_path, tmp_path):
    unusable, layer_unread = [], []
    sidecar = tmp_path / "nofill.json"
    n = write_nofill_regions_json(
        pcbnew.LoadBoard(str(board_path)), str(sidecar),
        unusable=unusable, layer_unread=layer_unread)
    regions = json.loads(sidecar.read_text()) if n else {"regions": []}
    return n, regions, unusable, layer_unread


def test_the_corpus_holds_the_keepout_board():
    assert BOARD in CORPUS


@pytest.mark.parametrize("board_path", CORPUS, ids=lambda p: p.name)
def test_no_corpus_board_is_refused_for_its_keepouts(board_path, tmp_path):
    _n, _regions, unusable, layer_unread = _read(board_path, tmp_path)
    assert unusable == []
    assert layer_unread == []


def test_every_keepout_kicad_wrote_is_in_the_sidecar(tmp_path):
    n, sidecar, _unusable, _unread = _read(BOARD, tmp_path)
    expected = make_boards.expected_regions()
    assert n == len(expected) == 6
    assert make_boards.sidecar_regions(sidecar) == expected


def test_a_circle_kicad_wrote_on_a_keepout_layer_is_refused(tmp_path):
    n, sidecar, unusable, layer_unread = _read(CIRCLE_BOARD, tmp_path)
    assert unusable == [make_boards.circle_line()]
    assert layer_unread == []
    assert make_boards.sidecar_regions(sidecar) == make_boards.expected_regions()
