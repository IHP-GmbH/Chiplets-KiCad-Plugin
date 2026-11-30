# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the no-fill keep-out fixture boards with KiCad's own pcbnew.

    python make_nofill_keepout_boards.py [OUTDIR]

keepouts.kicad_pcb holds, on NoMetFiller and on TM2.nofill, one closed
polygon, one rectangle and one rule area each, inside an Edge.Cuts outline.
keepouts_circle.kicad_pcb is that board read back with one circle added on
TM2.nofill. pcbnew.SaveBoard writes both, so the tests read what KiCad
writes, not a file typed by hand.

Runs where pcbnew imports (the tools image's python). OUTDIR defaults to
fixtures/nofill_keepouts. The two .kicad_pcb and their .kicad_pro are
committed; the .kicad_prl KiCad also writes is per-user view state and is
not.

The tests import this module for what the boards must give: the drawing
inputs below are the oracle, not the reader under test.
"""

import re
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nofill_keepouts"
BOARD = FIXTURES / "keepouts.kicad_pcb"
CIRCLE_BOARD = FIXTURES / "keepouts_circle.kicad_pcb"

#: (layer name, user layer number, sidecar role).
LAYERS = (("NoMetFiller", 1, "global"), ("TM2.nofill", 2, "TM2"))

#: Off the origin, so a reader that moved to outline-relative coordinates
#: would give other numbers than the board's own.
OUTLINE_MM = ((1.0, 1.0), (25.0, 17.0))

#: The circle of keepouts_circle.kicad_pcb: layer, centre and radius in mm.
CIRCLE = ("TM2.nofill", (21.0, 12.0), 1.0)


def keepouts(row):
    """The keep-outs drawn on the layer of LAYERS[row], each as its kind and
    its full ring of corners in board millimetres (y down)."""
    y = 2.0 + 7.0 * row
    return (
        ("polygon", ((2.0, y), (6.0, y), (4.0, y + 4.0))),
        ("rectangle", ((8.0, y), (12.0, y), (12.0, y + 4.0), (8.0, y + 4.0))),
        ("rule area",
         ((14.0, y), (18.0, y), (18.0, y + 4.0), (14.0, y + 4.0))),
    )


def expected_regions():
    """What the sidecar must hold for keepouts.kicad_pcb: one (role, corners)
    per drawn keep-out, corners in micrometres with y negated, as a set so
    neither the order of the regions nor of their corners matters."""
    return {(role, frozenset((round(x * 1000.0, 3), round(-y * 1000.0, 3))
                             for x, y in ring))
            for row, (_name, _number, role) in enumerate(LAYERS)
            for _kind, ring in keepouts(row)}


def sidecar_regions(sidecar):
    """The regions of a written sidecar, in the form of expected_regions()."""
    return {(region["role"], frozenset(
                (round(x, 3), round(y, 3)) for x, y in region["polygon_um"]))
            for region in sidecar["regions"]}


def circle_line():
    """The refusal line the circle of keepouts_circle.kicad_pcb must give."""
    name, (cx, cy), _radius = CIRCLE
    return "%s: circle at (%.3f, %.3f) mm" % (name, cx, cy)


def too_old_to_read(pcbnew):
    """Why this pcbnew cannot read the boards, or None. They are written by
    the KiCad the tools ship; an older KiCad refuses their file format."""
    def major_minor(text):
        match = re.search(r"(\d+)\.(\d+)", text)
        return (int(match.group(1)), int(match.group(2))) if match else None
    wrote = major_minor(re.search(r'\(generator_version "([^"]+)"\)',
                                  BOARD.read_text()).group(1))
    running = major_minor(pcbnew.GetBuildVersion())
    if running is None or running < wrote:
        return ("the keep-out boards were written by KiCad %d.%d; this pcbnew "
                "is %s" % (wrote + (pcbnew.GetBuildVersion(),)))
    return None


def _layer_id(pcbnew, number):
    return getattr(pcbnew, "User_%d" % number)


def _pt(pcbnew, x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def _shape(pcbnew, board, kind, layer):
    shape = pcbnew.PCB_SHAPE(board)
    shape.SetShape(kind)
    shape.SetLayer(layer)
    shape.SetWidth(pcbnew.FromMM(0.1))
    board.Add(shape)
    return shape


def _append_ring(pcbnew, poly, ring):
    poly.NewOutline()
    for x, y in ring:
        poly.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))


def draw(pcbnew, path):
    # NewBoard, not BOARD(): SaveBoard reads the board's project settings.
    board = pcbnew.NewBoard(str(path))
    enabled = board.GetEnabledLayers()
    for _name, number, _role in LAYERS:
        enabled.AddLayer(_layer_id(pcbnew, number))
    board.SetEnabledLayers(enabled)
    for name, number, _role in LAYERS:
        board.SetLayerName(_layer_id(pcbnew, number), name)

    (x0, y0), (x1, y1) = OUTLINE_MM
    edge = _shape(pcbnew, board, pcbnew.SHAPE_T_RECTANGLE, pcbnew.Edge_Cuts)
    edge.SetStart(_pt(pcbnew, x0, y0))
    edge.SetEnd(_pt(pcbnew, x1, y1))

    for row, (_name, number, _role) in enumerate(LAYERS):
        layer = _layer_id(pcbnew, number)
        for kind, ring in keepouts(row):
            if kind == "polygon":
                shape = _shape(pcbnew, board, pcbnew.SHAPE_T_POLY, layer)
                poly = pcbnew.SHAPE_POLY_SET()
                _append_ring(pcbnew, poly, ring)
                shape.SetPolyShape(poly)
            elif kind == "rectangle":
                shape = _shape(pcbnew, board, pcbnew.SHAPE_T_RECTANGLE, layer)
                shape.SetStart(_pt(pcbnew, *ring[0]))
                shape.SetEnd(_pt(pcbnew, *ring[2]))
            else:
                zone = pcbnew.ZONE(board)
                zone.SetIsRuleArea(True)
                zone.SetDoNotAllowZoneFills(True)
                zone.SetLayer(layer)
                _append_ring(pcbnew, zone.Outline(), ring)
                board.Add(zone)
    return board


def add_circle(pcbnew, board):
    name, (cx, cy), radius = CIRCLE
    number = next(n for layer, n, _role in LAYERS if layer == name)
    circle = _shape(pcbnew, board, pcbnew.SHAPE_T_CIRCLE,
                    _layer_id(pcbnew, number))
    circle.SetStart(_pt(pcbnew, cx, cy))
    circle.SetEnd(_pt(pcbnew, cx + radius, cy))


def main(argv):
    import pcbnew
    out = Path(argv[1]) if len(argv) > 1 else FIXTURES
    board_path = out / BOARD.name
    circle_path = out / CIRCLE_BOARD.name
    print("KiCad %s" % pcbnew.GetBuildVersion(), flush=True)
    pcbnew.SaveBoard(str(board_path), draw(pcbnew, board_path))
    print("saved %s" % board_path, flush=True)
    board = pcbnew.LoadBoard(str(board_path))
    add_circle(pcbnew, board)
    pcbnew.SaveBoard(str(circle_path), board)
    print("saved %s" % circle_path, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
