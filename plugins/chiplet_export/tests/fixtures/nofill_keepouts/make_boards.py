# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the no-fill keep-out fixture boards with KiCad's own pcbnew.

    python make_boards.py [OUTDIR]

keepouts.kicad_pcb holds, on NoMetFiller and on TM2.nofill, one closed
polygon, one rectangle and one rule area each, inside an Edge.Cuts outline.
keepouts_circle.kicad_pcb is that board read back with one circle added on
TM2.nofill. pcbnew.SaveBoard writes both, so the tests read what KiCad
writes, not a file typed by hand.

Runs where pcbnew imports (the tools image's python). OUTDIR defaults to the
folder of this script. The two .kicad_pcb and their .kicad_pro are committed;
the .kicad_prl KiCad also writes is per-user view state and is not. After writing, each board is read back and what the
export's keep-out reader finds on it is printed.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BOARD = "keepouts.kicad_pcb"
CIRCLE_BOARD = "keepouts_circle.kicad_pcb"

#: (layer name, user layer number, sidecar role).
LAYERS = (("NoMetFiller", 1, "global"), ("TM2.nofill", 2, "TM2"))

OUTLINE_MM = ((0.0, 0.0), (24.0, 16.0))

#: For each layer row (y offset 7 mm per row): the drawn keep-outs, each as
#: its kind and its corners in board millimetres (y down).
def keepouts(row):
    y = 2.0 + 7.0 * row
    return (
        ("polygon", ((2.0, y), (6.0, y), (4.0, y + 4.0))),
        ("rectangle", ((8.0, y), (12.0, y + 4.0))),
        ("rule area", ((14.0, y), (18.0, y), (18.0, y + 4.0), (14.0, y + 4.0))),
    )

#: The circle of keepouts_circle.kicad_pcb: layer, centre and radius in mm.
CIRCLE = ("TM2.nofill", (21.0, 12.0), 1.0)


def expected_regions():
    """What the sidecar must hold for keepouts.kicad_pcb: one (role, corners)
    per drawn keep-out, corners in micrometres with y negated, as a set so
    neither the order of the regions nor of their corners matters."""
    regions = set()
    for row, (_name, _number, role) in enumerate(LAYERS):
        for kind, corners in keepouts(row):
            if kind == "rectangle":
                (xa, ya), (xb, yb) = corners
                corners = ((xa, ya), (xb, ya), (xb, yb), (xa, yb))
            regions.add((role, frozenset(
                (round(x * 1000.0, 3), round(-y * 1000.0, 3))
                for x, y in corners)))
    return regions


def sidecar_regions(sidecar):
    """The regions of a written sidecar, in the form of expected_regions()."""
    return {(region["role"], frozenset(
                (round(x, 3), round(y, 3)) for x, y in region["polygon_um"]))
            for region in sidecar["regions"]}


def circle_line():
    """The refusal line the circle of keepouts_circle.kicad_pcb must give."""
    name, (cx, cy), _radius = CIRCLE
    return "%s: circle at (%.3f, %.3f) mm" % (name, cx, cy)


def _layer_id(pcbnew, number):
    return getattr(pcbnew, "User_%d" % number)


def _pt(pcbnew, x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def _poly_set(pcbnew, corners):
    poly = pcbnew.SHAPE_POLY_SET()
    poly.NewOutline()
    for x, y in corners:
        poly.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    return poly


def _shape(pcbnew, board, kind, layer):
    shape = pcbnew.PCB_SHAPE(board)
    shape.SetShape(kind)
    shape.SetLayer(layer)
    shape.SetWidth(pcbnew.FromMM(0.1))
    board.Add(shape)
    return shape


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
        for kind, corners in keepouts(row):
            if kind == "polygon":
                shape = _shape(pcbnew, board, pcbnew.SHAPE_T_POLY, layer)
                shape.SetPolyShape(_poly_set(pcbnew, corners))
            elif kind == "rectangle":
                shape = _shape(pcbnew, board, pcbnew.SHAPE_T_RECTANGLE, layer)
                shape.SetStart(_pt(pcbnew, *corners[0]))
                shape.SetEnd(_pt(pcbnew, *corners[1]))
            else:
                zone = pcbnew.ZONE(board)
                zone.SetIsRuleArea(True)
                zone.SetDoNotAllowZoneFills(True)
                zone.SetLayer(layer)
                outline = zone.Outline()
                outline.NewOutline()
                for x, y in corners:
                    outline.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
                board.Add(zone)
    return board


def add_circle(pcbnew, board):
    name, (cx, cy), radius = CIRCLE
    number = next(n for layer, n, _role in LAYERS if layer == name)
    circle = _shape(pcbnew, board, pcbnew.SHAPE_T_CIRCLE,
                    _layer_id(pcbnew, number))
    circle.SetStart(_pt(pcbnew, cx, cy))
    circle.SetEnd(_pt(pcbnew, cx + radius, cy))


def _report(pcbnew, path):
    sys.path.insert(0, str(HERE.parents[3]))
    from chiplet_export.writers.chiplet_writer import write_nofill_regions_json
    import json
    import tempfile
    unusable, layer_unread = [], []
    with tempfile.TemporaryDirectory() as tmp:
        sidecar = Path(tmp) / "nofill.json"
        n = write_nofill_regions_json(
            pcbnew.LoadBoard(str(path)), str(sidecar), unusable=unusable,
            layer_unread=layer_unread)
        regions = json.loads(sidecar.read_text())["regions"] if n else []
    print("%s: %d regions, unusable %r, layer unread %d"
          % (path.name, n, unusable, len(layer_unread)))
    for region in regions:
        print("  %s %r" % (region["role"], region["polygon_um"]))


def main(argv):
    import pcbnew
    out = Path(argv[1]) if len(argv) > 1 else HERE
    board_path = out / BOARD
    circle_path = out / CIRCLE_BOARD
    print("KiCad %s" % pcbnew.GetBuildVersion(), flush=True)
    board = draw(pcbnew, board_path)
    print("drawn", flush=True)
    pcbnew.SaveBoard(str(board_path), board)
    print("saved %s" % board_path.name, flush=True)
    board = pcbnew.LoadBoard(str(board_path))
    add_circle(pcbnew, board)
    pcbnew.SaveBoard(str(circle_path), board)
    print("saved %s" % circle_path.name, flush=True)
    for path in (board_path, circle_path):
        _report(pcbnew, path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
