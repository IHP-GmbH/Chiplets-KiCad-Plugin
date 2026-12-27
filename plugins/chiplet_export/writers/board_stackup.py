# SPDX-License-Identifier: GPL-3.0-or-later
"""The copper and dielectric layers of a board's physical stackup.

KiCad 10 does not give its stackup to Python, so there the board file is read
instead. A stackup that was changed in an open window counts from the next save
on.
"""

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
# Of each solder mask, in the stackup KiCad makes up.
_MASK_THICKNESS = 10000


def of_board(board) -> List[Layer]:
    """The stackup of a ``pcbnew.BOARD``, top to bottom.

    BoardFileRefused when neither KiCad nor the board file gives it.
    """
    path = board_file.stackup_file(board)
    return _from_file(board, path) if path else _from_kicad(board)


def _from_kicad(board) -> List[Layer]:
    layers = []
    for item in board.GetDesignSettings().GetStackupDescriptor().GetList():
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
    stackup = board_file.read_stackup(path)
    if not stackup:
        return _default(board)
    layers = []
    for name, stated in stackup:
        layer_id = board.GetLayerID(name)
        if layer_id == pcbnew.UNDEFINED_LAYER:
            layers.append(Layer(None, _sheets(stated, _DIELECTRIC)))
        elif pcbnew.IsCopperLayer(layer_id):
            layers.append(Layer(board.GetLayerName(layer_id),
                                _sheets(stated, _COPPER)[:1]))
    return layers


def _default(board) -> List[Layer]:
    """What KiCad makes up for a file without a stackup: equal dielectrics that
    fill the board's thickness (BOARD_STACKUP::BuildDefaultStackupList)."""
    enabled = board.GetEnabledLayers()
    copper = list(enabled.CuStack())
    masks = sum(enabled.Contains(layer_id)
                for layer_id in (pcbnew.F_Mask, pcbnew.B_Mask))
    left = (board.GetDesignSettings().GetBoardThickness()
            - _COPPER.thickness * len(copper) - _MASK_THICKNESS * masks)
    between = Layer(None, (_DIELECTRIC._replace(
        thickness=int(left / max(1, len(copper) - 1))),))
    layers = []
    for layer_id in copper:
        layers += [Layer(board.GetLayerName(layer_id), (_COPPER,)), between]
    return layers[:-1]


def _sheets(stated: List[dict], first: Sheet) -> Tuple[Sheet, ...]:
    return (first._replace(**stated[0]),
            *(_NEXT_SHEET._replace(**values) for values in stated[1:]))
