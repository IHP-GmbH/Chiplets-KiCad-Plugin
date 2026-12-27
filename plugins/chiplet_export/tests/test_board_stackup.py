# SPDX-License-Identifier: GPL-3.0-or-later
"""The layer stack and the outline, from a KiCad with and without the calls."""

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chiplet_export import board_file, writers  # noqa: E402

COPPER, DIELECTRIC, MASK = 1, 2, 3
IDS = {"F.Cu": 0, "In1.Cu": 4, "B.Cu": 2, "F.Mask": 1}
NAMES = {0: "Top", 4: "In1.Cu", 2: "B.Cu"}

STACK = '''(stackup
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.003))
  (layer "dielectric 1" (type "core") (thickness 0.0028 locked)
    (material "SiO2") (epsilon_r 4.1) (loss_tangent 0.02)
    addsublayer (thickness 0.000001) (material "a \\"b\\"") (epsilon_r 7)
    addsublayer (thickness 0.5))
  (layer "In1.Cu" (type "copper"))
  (layer "dielectric 2" (type "core"))
  (layer "B.Cu" (type "copper") (thickness 0.002))
  (copper_finish "None") (dielectric_constraints no))'''
READ = [
    ("Top", ((3000, 1.0, ""),)),
    (None, ((2800, 4.1, "SiO2"), (1, 7.0, 'a "b"'), (500000, 1.0, ""))),
    ("In1.Cu", ((35000, 1.0, ""),)),
    (None, ((0, 4.5, "FR4"),)),
    ("B.Cu", ((2000, 1.0, ""),)),
]
DRAWN = object()


@pytest.fixture(autouse=True)
def kicad(monkeypatch):
    """The two modules, loaded with a stand-in for KiCad and put back after."""
    monkeypatch.setitem(sys.modules, "pcbnew", SimpleNamespace(
        BS_ITEM_TYPE_COPPER=COPPER, BS_ITEM_TYPE_DIELECTRIC=DIELECTRIC,
        UNDEFINED_LAYER=-1, F_Mask=1, B_Mask=3,
        IsCopperLayer=lambda layer: layer in NAMES,
        SHAPE_POLY_SET=lambda: DRAWN, PAD_SHAPE_CIRCLE=0, PAD_SHAPE_OVAL=1,
        PAD_SHAPE_ROUNDRECT=2, PAD_SHAPE_RECT=3))
    names = ("board_stackup", "hyperlynx_writer")
    for name in names:
        monkeypatch.setattr(writers, name, None, raising=False)
        monkeypatch.setitem(sys.modules, writers.__name__ + "." + name, None)
        del sys.modules[writers.__name__ + "." + name]
    return SimpleNamespace(**{
        name: importlib.import_module(writers.__name__ + "." + name)
        for name in names})


def _stack(kicad, board):
    return [tuple(layer) for layer in kicad.board_stackup.of_board(board)]


def _board(stackup, path=""):
    return SimpleNamespace(
        GetDesignSettings=lambda: SimpleNamespace(
            GetStackupDescriptor=lambda: stackup,
            GetBoardThickness=lambda: 300000),
        GetEnabledLayers=lambda: SimpleNamespace(
            CuStack=lambda: (0, 4, 2), Contains=lambda layer: layer == 1),
        GetFileName=lambda: str(path),
        GetLayerID=lambda name: IDS.get(name, -1), GetLayerName=NAMES.get)


def _file(tmp_path, setup):
    path = tmp_path / "a.kicad_pcb"
    path.write_text("(kicad_pcb (version 20251027) (setup %s))" % setup,
                    encoding="utf-8")
    return path


def test_it_comes_from_the_file_when_kicad_does_not_give_it(kicad, tmp_path):
    board = _board(object(), _file(tmp_path, STACK))
    assert _stack(kicad, board) == READ


def test_it_comes_from_kicad_when_kicad_gives_it(kicad, tmp_path):
    def item(kind, layer, *sheets):
        return SimpleNamespace(
            GetType=lambda: kind, GetBrdLayerId=lambda: layer,
            GetSublayersCount=lambda: len(sheets),
            GetThickness=lambda i: sheets[i][0],
            GetEpsilonR=lambda i: sheets[i][1],
            GetMaterial=lambda i: sheets[i][2])
    ids = {name: layer for layer, name in NAMES.items()}
    items = [item(MASK, 1, (10000, 3.3, ""))]
    items += [item(COPPER if copper else DIELECTRIC, ids.get(copper, -1), *sheets)
              for copper, sheets in READ]
    board = _board(SimpleNamespace(GetList=lambda: items),
                   tmp_path / "not_there.kicad_pcb")
    assert _stack(kicad, board) == READ


def test_a_file_without_a_stack_gives_the_one_kicad_makes_up(
        kicad, tmp_path):
    board = _board(object(), _file(tmp_path, "(pad_to_mask_clearance 0)"))
    between = (None, ((92500, 4.5, "FR4"),))
    copper = ((35000, 1.0, ""),)
    assert _stack(kicad, board) == [
        ("Top", copper), between, ("In1.Cu", copper), between, ("B.Cu", copper)]


@pytest.mark.parametrize("path", ["", "/not/there.kicad_pcb"])
def test_a_board_without_a_file_is_refused(kicad, path):
    with pytest.raises(board_file.BoardFileUnread, match="Save the board"):
        _stack(kicad, _board(object(), path))


@pytest.mark.parametrize("stack", [
    '(stackup (layer "F.Cu" (thickness thin)))',
    '(stackup (layer "F.Cu" (thickness)))', '(stackup (layer))'])
def test_a_stack_it_cannot_read_is_refused(kicad, tmp_path, stack):
    path = _file(tmp_path, stack)
    with pytest.raises(board_file.BoardFileUnread, match="layer stack"):
        _stack(kicad, _board(object(), path))


@pytest.mark.parametrize("closed", [True, False])
@pytest.mark.parametrize("told", [True, False])
def test_an_open_outline_is_never_made_up(kicad, closed, told):
    calls = []

    def older(outlines):
        calls.append(None)
        return closed

    def kicad_10(outlines, infer):
        calls.append(infer)
        return closed
    board = SimpleNamespace(
        GetBoardPolygonOutlines=kicad_10 if told else older)
    found = kicad.hyperlynx_writer.board_outlines(board)
    assert found is (DRAWN if closed else None)
    assert calls == [False if told else None]
