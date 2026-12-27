# SPDX-License-Identifier: GPL-3.0-or-later
"""The copper and dielectric layers of a board's physical stackup.

KiCad 10 hands Python its stackup as an object without methods, so there the
board file is read instead. A stackup that was changed in an open window counts
from the next save on.
"""

import os
from typing import List, NamedTuple, Optional, Tuple

import pcbnew

from .. import board_file


class Sheet(NamedTuple):
    """One sheet of a dielectric; a copper layer is a single one."""

    #: In nm, as KiCad holds it.
    thickness: int
    epsilon_r: float
    material: str


class Layer(NamedTuple):
    #: The copper layer's name on the board, None for a dielectric.
    copper: Optional[str]
    sheets: Tuple[Sheet, ...]


# What KiCad takes for a value the file leaves out (BOARD_STACKUP_ITEM).
_COPPER = Sheet(35000, 1.0, "")
_DIELECTRIC = Sheet(0, 4.5, "FR4")
_NEXT_SHEET = Sheet(0, 1.0, "")
_MASK_THICKNESS = 10000


def of_board(board) -> List[Layer]:
    """The stackup of a ``pcbnew.BOARD``, top to bottom.

    BoardFileUnread when neither KiCad nor the board file gives it.
    """
    stackup = board.GetDesignSettings().GetStackupDescriptor()
    if hasattr(stackup, "GetList"):
        return _from_kicad(board, stackup)
    path = board.GetFileName() or ""
    if not os.path.isfile(path):
        raise board_file.BoardFileUnread(
            "this KiCad gives the layer stack only in the board file, and the "
            "board has none. Save the board and export again.")
    return _from_file(board, path)


def _from_kicad(board, stackup) -> List[Layer]:
    layers = []
    for item in stackup.GetList():
        kind = item.GetType()
        if kind not in (pcbnew.BS_ITEM_TYPE_COPPER,
                        pcbnew.BS_ITEM_TYPE_DIELECTRIC):
            continue
        copper = kind == pcbnew.BS_ITEM_TYPE_COPPER
        layers.append(Layer(
            board.GetLayerName(item.GetBrdLayerId()) if copper else None,
            tuple(Sheet(item.GetThickness(i), item.GetEpsilonR(i),
                        item.GetMaterial(i))
                  for i in range(1 if copper else item.GetSublayersCount()))))
    return layers


def _from_file(board, path) -> List[Layer]:
    layers = []
    for name, entries in board_file.read_stackup(path):
        layer = board.GetLayerID(name)
        if layer == pcbnew.UNDEFINED_LAYER:
            layers.append(Layer(None, _sheets(entries, _DIELECTRIC)))
        elif pcbnew.IsCopperLayer(layer):
            layers.append(Layer(board.GetLayerName(layer),
                                _sheets(entries, _COPPER)[:1]))
    return layers or _default(board)


def _default(board) -> List[Layer]:
    """What KiCad makes up for a file without a stackup: equal dielectrics that
    fill the board's thickness (BOARD_STACKUP::BuildDefaultStackupList)."""
    enabled = board.GetEnabledLayers()
    copper = list(enabled.CuStack())
    masks = sum(enabled.Contains(layer)
                for layer in (pcbnew.F_Mask, pcbnew.B_Mask))
    left = (board.GetDesignSettings().GetBoardThickness()
            - _COPPER.thickness * len(copper) - _MASK_THICKNESS * masks)
    between = Layer(None, (_DIELECTRIC._replace(
        thickness=int(left / max(1, len(copper) - 1))),))
    layers = []
    for layer in copper:
        layers += [Layer(board.GetLayerName(layer), (_COPPER,)), between]
    return layers[:-1]


def _sheets(entries: list, first: Sheet) -> Tuple[Sheet, ...]:
    sheets = [first]
    try:
        for entry in entries:
            if entry == "addsublayer":
                sheets.append(_NEXT_SHEET)
            elif entry[0] == "thickness":
                sheets[-1] = sheets[-1]._replace(
                    thickness=round(float(entry[1]) * 1e6))
            elif entry[0] == "epsilon_r":
                sheets[-1] = sheets[-1]._replace(epsilon_r=float(entry[1]))
            elif entry[0] == "material":
                sheets[-1] = sheets[-1]._replace(material=entry[1])
    except (ValueError, IndexError) as exc:
        raise board_file.BoardFileUnread(
            "the layer stack in the board file cannot be read: %s"
            % exc) from exc
    return tuple(sheets)
