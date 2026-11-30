# SPDX-License-Identifier: GPL-3.0-or-later
"""No board of the test corpus is refused for its no-fill keep-outs.

The export refuses a shape on a keep-out layer it cannot use. Every board the
suite carries, and every demo board an ancestor ships, is read with the real
pcbnew; none may yield an unusable shape or a drawing whose layer cannot be
read. The census test states how many keep-out regions the corpus holds, so a
corpus with none reads as such and not as coverage.
"""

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


def _corpus():
    boards = sorted((PLUGIN_ROOT / "tests" / "fixtures").glob("**/*.kicad_pcb"))
    for base in PLUGIN_ROOT.parents:
        examples = base / "examples"
        if examples.is_dir():
            boards.extend(sorted(examples.glob("*/kicad/*.kicad_pcb")))
    demo = PLUGIN_ROOT.parent / "kicad" / "demos" / "interf_u" / "interf_u.kicad_pcb"
    if demo.exists():
        boards.append(demo)
    return boards


CORPUS = _corpus()


def _read(board_path, tmp_path):
    unusable, layer_unread = [], []
    n = write_nofill_regions_json(
        pcbnew.LoadBoard(str(board_path)), str(tmp_path / "nofill.json"),
        unusable=unusable, layer_unread=layer_unread)
    return n, unusable, layer_unread


@pytest.mark.parametrize("board_path", CORPUS, ids=lambda p: p.name)
def test_no_corpus_board_is_refused_for_its_keepouts(board_path, tmp_path):
    _n, unusable, layer_unread = _read(board_path, tmp_path)
    assert unusable == []
    assert layer_unread == []


def test_keepout_census(tmp_path, capsys):
    assert CORPUS, "the plugin's own fixtures must always be found"
    counts = {p.name: _read(p, tmp_path)[0] for p in CORPUS}
    with capsys.disabled():
        print("\nno-fill keep-out regions per corpus board: %r" % counts)
