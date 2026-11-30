# SPDX-License-Identifier: GPL-3.0-or-later
"""No-fill keep-outs read from boards KiCad wrote, with the real pcbnew.

fixtures/nofill_keepouts holds two boards pcbnew.SaveBoard wrote
(make_nofill_keepout_boards.py): one with a polygon, a rectangle and a rule
area on NoMetFiller and on TM2.nofill, and its copy with one circle added.
The first must give exactly those six regions and nothing refused; the second
must refuse the circle by layer, kind and place. Every other board of the
corpus must give no refusal either.
"""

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

from . import make_nofill_keepout_boards as boards  # noqa: E402


def _corpus():
    found = sorted((PLUGIN_ROOT / "tests" / "fixtures").glob("**/*.kicad_pcb"))
    for base in PLUGIN_ROOT.parents:
        examples = base / "examples"
        if examples.is_dir():
            found.extend(sorted(examples.glob("*/kicad/*.kicad_pcb")))
    return [board for board in found if board != boards.CIRCLE_BOARD]


CORPUS = _corpus()


TOO_OLD = boards.too_old_to_read(pcbnew)


def _read(board_path, tmp_path):
    """The sidecar the reader writes for a board, its unusable lines and the
    number of drawings whose layer it could not read."""
    if TOO_OLD and board_path in (boards.BOARD, boards.CIRCLE_BOARD):
        pytest.skip(TOO_OLD)
    unusable, layer_unread = [], []
    path = tmp_path / "nofill.json"
    n = write_nofill_regions_json(
        pcbnew.LoadBoard(str(board_path)), str(path),
        unusable=unusable, layer_unread=layer_unread)
    sidecar = json.loads(path.read_text()) if n else {"regions": []}
    assert n == len(sidecar["regions"])
    return sidecar, unusable, len(layer_unread)


def test_the_corpus_glob_finds_the_keepout_board():
    assert boards.BOARD in CORPUS


@pytest.mark.parametrize("board_path", CORPUS, ids=lambda p: p.name)
def test_no_corpus_board_is_refused_for_its_keepouts(board_path, tmp_path):
    _sidecar, unusable, unread = _read(board_path, tmp_path)
    assert unusable == []
    assert unread == 0


def test_every_keepout_kicad_wrote_is_in_the_sidecar_none_refused(tmp_path):
    sidecar, unusable, unread = _read(boards.BOARD, tmp_path)
    assert unusable == []
    assert unread == 0
    assert len(sidecar["regions"]) == 6
    assert boards.sidecar_regions(sidecar) == boards.expected_regions()


def test_a_circle_kicad_wrote_on_a_keepout_layer_is_refused(tmp_path):
    sidecar, unusable, unread = _read(boards.CIRCLE_BOARD, tmp_path)
    assert unusable == [boards.circle_line()]
    assert unread == 0
    assert len(sidecar["regions"]) == 6
    assert boards.sidecar_regions(sidecar) == boards.expected_regions()
