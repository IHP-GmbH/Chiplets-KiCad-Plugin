# SPDX-License-Identifier: GPL-3.0-or-later
"""The via rules an export draws with, read from the interposer PDK.

The export takes every via size, space and enclosure, and the metal spaces of
the notch heal, from the file the PDK's own DRC decks read
(interposer_tech_default.json). It has no values of its own: without the PDK,
the file or a key it refuses, with nothing written.

Via4 arrays above Vn_b1_nr cuts a side need the wider space Vn_b1 in one
direction (rule V4.b1). Both ways of drawing a via, SG13G2's via_stack cell
and plain rectangles, are held to that here, on a whole export. The cell reads
SG13G2's own file, so a cell that disagrees with the interposer PDK stops the
export. A routed document states one pitch for an array and cannot describe
such a Via4 array, so it is refused.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("klayout.db")
import klayout.db as db  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import hyp_to_gds as h  # noqa: E402

from .conftest import (  # noqa: E402
    FIXTURE_PDK_ROOT, RULES_FILE, VIA_RULES, make_pdk_root,
)
from .routed_t03_stage import stage  # noqa: E402
from .test_layer_map_parity import REFERENCE_LYP  # noqa: E402

RULES = json.loads(RULES_FILE.read_text(encoding="utf-8"))["rules"]
LAYERS = {"Metal4": (50, 0), "Via4": (66, 0), "Metal5": (67, 0),
          "TopVia1": (125, 0), "TopMetal1": (126, 0),
          "TopVia2": (133, 0), "TopMetal2": (134, 0)}

HYP = """\
{VERSION=2.14}
{UNITS=METRIC LENGTH}

{BOARD "board.kicad_pcb"
  (PERIMETER_SEGMENT X1=0.000000 Y1=0.000000 X2=0.000100 Y2=0.000000)
  (PERIMETER_SEGMENT X1=0.000100 Y1=0.000000 X2=0.000100 Y2=-0.000100)
  (PERIMETER_SEGMENT X1=0.000100 Y1=-0.000100 X2=0.000000 Y2=-0.000100)
  (PERIMETER_SEGMENT X1=0.000000 Y1=-0.000100 X2=0.000000 Y2=0.000000)
}

{STACKUP
  (SIGNAL T=3e-06 P=0 C=1.724e-08 L="TopMetal2" M=COPPER)
  (SIGNAL T=2e-06 P=0 C=1.724e-08 L="TopMetal1" M=COPPER)
  (SIGNAL T=4.9e-07 P=0 C=1.724e-08 L="Metal5" M=COPPER)
  (SIGNAL T=4.9e-07 P=0 C=1.724e-08 L="Metal4" M=COPPER)
}

{PADSTACK=1, 0.000000190
%s}

{NET="N1"
  (VIA X=0.0000500000 Y=-0.0000500000 P=1)
}
"""


def _nm(um):
    return int(round(um * 1000))


def _via4_pad(k):
    """The pad, in um, a board gives for k x k Via4 cuts."""
    return (k * (RULES["Vn_a"] + RULES["Vn_b"]) - RULES["Vn_b"]
            + 2 * RULES["Vn_c1"])


def _board(tmp_path, k, metals=("Metal5", "Metal4")):
    """A .hyp with one via between ``metals`` (top first) on a k x k pad."""
    pad = _via4_pad(k) * 1e-6
    path = tmp_path / "board.hyp"
    path.write_text(HYP % "".join(
        '  ("%s", 0, %.12f, %.12f, 0.0, M)\n' % (metal, pad, pad)
        for metal in metals))
    return path


def _export(tmp_path, hyp="", **kwargs):
    out = tmp_path / "out" / "interposer.gds"
    out.parent.mkdir()
    ok = h.convert_hyp_to_gds(str(hyp), str(out), str(REFERENCE_LYP), **kwargs)
    return ok, out


def _written(out):
    return sorted(p.name for p in out.parent.iterdir())


def _boxes(gds, layer):
    """The drawn shapes of ``layer`` as boxes, in nm."""
    layout = db.Layout()
    layout.read(str(gds))
    index = layout.find_layer(*LAYERS[layer])
    if index is None:
        return []
    return [p.bbox() for p in
            db.Region(layout.top_cell().begin_shapes_rec(index)).each()]


def _array(boxes):
    """(count, cut sizes, x spaces, y spaces) of one array of cuts, in nm."""
    xs = sorted({(b.left, b.right) for b in boxes})
    ys = sorted({(b.bottom, b.top) for b in boxes})
    return (len(boxes), {(b.width(), b.height()) for b in boxes},
            {b[0] - a[1] for a, b in zip(xs, xs[1:])},
            {b[0] - a[1] for a, b in zip(ys, ys[1:])})


def _sg13g2():
    root = h._discover_path_var("PDK_ROOT")
    path = Path(root).joinpath(*h.GDSGenerator._SG13G2_KLAYOUT_SUBPATH) if root else None
    return path if path and path.is_dir() else None


@pytest.fixture
def pdk(monkeypatch):
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(FIXTURE_PDK_ROOT))


@pytest.fixture(params=["rectangles", "cell"])
def path(request, monkeypatch):
    """Each way of drawing a via. The cell one needs an SG13G2 checkout; with
    one present it has to come up, or the case fails."""
    if request.param == "rectangles":
        monkeypatch.setattr(h.GDSGenerator, "_check_pcells_available",
                            lambda self: False)
    elif _sg13g2() is None:
        pytest.skip("no SG13G2 checkout for the via_stack cell (set PDK_ROOT)")
    return request.param


def _drew_with(path, capsys):
    used = "using via_stack PCell" in capsys.readouterr().out
    assert used is (path == "cell"), "the vias were not drawn as %s" % path


# ---------------------------------------------------------------------------
# Via4 arrays, both ways of drawing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("k, space_x", [(3, "Vn_b"), (4, "Vn_b1")])
def test_via4_array_spaces(tmp_path, pdk, path, capsys, k, space_x):
    """3 x 3 keeps Vn_b both ways; above that Vn_b1 is needed in one
    direction (V4.b1), and the count of cuts does not change with it."""
    ok, out = _export(tmp_path, _board(tmp_path, k))
    assert ok is True
    _drew_with(path, capsys)
    size = _nm(RULES["Vn_a"])
    assert _array(_boxes(out, "Via4")) == (
        k * k, {(size, size)}, {_nm(RULES[space_x])}, {_nm(RULES["Vn_b"])})


def test_the_wider_space_is_for_via4_only(tmp_path, pdk, path, capsys):
    """V4.b1 has no counterpart for the top vias: 4 x 4 TopVia1 cuts keep
    their one space in both directions."""
    ok, out = _export(tmp_path, _board(tmp_path, 8, ("TopMetal1", "Metal5")))
    assert ok is True
    _drew_with(path, capsys)
    size, space = _nm(RULES["TV1_a"]), _nm(RULES["TV1_b"])
    assert _array(_boxes(out, "TopVia1")) == (16, {(size, size)}, {space}, {space})


def test_every_cut_of_a_stack_is_enclosed_in_x_and_in_y(tmp_path, pdk, monkeypatch):
    """Rectangles from Metal4 to TopMetal1: each metal covers the array above
    it and the one below it, in each direction by the table's enclosure."""
    monkeypatch.setattr(h.GDSGenerator, "_check_pcells_available", lambda self: False)
    ok, out = _export(tmp_path, _board(tmp_path, 4, ("TopMetal1", "Metal4")))
    assert ok is True
    via4, top_via1 = _boxes(out, "Via4"), _boxes(out, "TopVia1")
    assert _array(via4)[2] == {_nm(RULES["Vn_b1"])}
    assert len(via4) == 16 and top_via1
    for metals, cuts, enclosure in (
            (("Metal4", "Metal5"), via4, RULES["Vn_c1"]),
            (("Metal5", "TopMetal1"), top_via1, RULES["TV1_d"])):
        need = _nm(enclosure)
        array = db.Box()
        for cut in cuts:
            array += cut
        for metal in metals:
            (landing,) = _boxes(out, metal)
            assert min(array.left - landing.left,
                       landing.right - array.right) >= need, (metal, "x")
            assert min(array.bottom - landing.bottom,
                       landing.top - array.top) >= need, (metal, "y")


# ---------------------------------------------------------------------------
# No PDK, no file, no value: refused, nothing written
# ---------------------------------------------------------------------------

def _rules_file(root, edit=None, text=None):
    path = root / RULES_FILE.relative_to(FIXTURE_PDK_ROOT)
    if text is None:
        data = json.loads(RULES_FILE.read_text(encoding="utf-8"))
        edit(data["rules"])
        text = json.dumps(data)
    path.write_text(text, encoding="utf-8")
    return path


def test_no_pdk_is_refused(tmp_path, monkeypatch, capsys):
    discover = h._discover_path_var
    monkeypatch.setattr(h, "_discover_path_var", lambda name:
                        None if name == "INTERPOSER_PDK_ROOT" else discover(name))
    ok, out = _export(tmp_path, _board(tmp_path, 1))
    assert ok is False
    assert ("The interposer PDK was not found, so the via sizes and spaces are "
            "not known. Set INTERPOSER_PDK_ROOT to the root folder of the PDK."
            in capsys.readouterr().err)
    assert _written(out) == []


@pytest.mark.parametrize("case, reason", [
    ("missing", "No such file or directory"), ("not json", "Expecting")])
@pytest.mark.parametrize("source", ["pdk", "--tech-json"])
def test_a_rules_file_that_cannot_be_read_is_refused(
        tmp_path, monkeypatch, capsys, source, case, reason):
    root = make_pdk_root(tmp_path)
    path = _rules_file(root, text="{not json")
    if case == "missing":
        path.unlink()
    monkeypatch.setenv("INTERPOSER_PDK_ROOT",
                       str(root if source == "pdk" else FIXTURE_PDK_ROOT))
    kwargs = {} if source == "pdk" else {"tech_json_path": str(path)}
    ok, out = _export(tmp_path, _board(tmp_path, 1), **kwargs)
    assert ok is False
    assert "Cannot read the via rules in %s: %s" % (path, reason) in capsys.readouterr().err
    assert _written(out) == []


NEEDED = ["Vn_a", "Vn_b", "Vn_c1", "Vn_b1", "Vn_b1_nr", "TV1_a", "TV1_b",
          "TV1_d", "TV2_a", "TV2_b", "TV2_d", "Mn_b", "TM1_b", "TM2_b"]


@pytest.mark.parametrize("key", NEEDED)
def test_a_missing_key_is_refused(tmp_path, monkeypatch, capsys, key):
    root = make_pdk_root(tmp_path)
    path = _rules_file(root, lambda rules: rules.pop(key))
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(root))
    ok, out = _export(tmp_path, _board(tmp_path, 1))
    assert ok is False
    assert ("%s has no valid value for %s. The export needs them to draw vias "
            "and has no values of its own." % (path, key)
            in capsys.readouterr().err)
    assert _written(out) == []


@pytest.mark.parametrize("value", [0, -0.22, "0.22", True, None, [0.22],
                                   float("nan"), float("inf")], ids=repr)
def test_a_value_that_is_not_a_positive_number_is_refused(
        tmp_path, monkeypatch, capsys, value):
    root = make_pdk_root(tmp_path)
    _rules_file(root, lambda rules: rules.update(Vn_b=value))
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(root))
    ok, out = _export(tmp_path, _board(tmp_path, 1))
    assert ok is False
    assert "has no valid value for Vn_b. " in capsys.readouterr().err
    assert _written(out) == []


# ---------------------------------------------------------------------------
# The cell and the interposer PDK disagree
# ---------------------------------------------------------------------------

_WORKER = """\
import sys
sys.path.insert(0, sys.argv[1])
import hyp_to_gds as h
ok = h.convert_hyp_to_gds(sys.argv[2], sys.argv[3], sys.argv[4])
import sg13g2_pycell_lib
print("LIBRARY", sg13g2_pycell_lib.__file__)
print("RESULT", ok)
"""


@pytest.mark.parametrize("key, value, k, metals, message", [
    ("Vn_b1", 0.22, 4, ("TopMetal1", "Metal4"),
     "The SG13G2 via_stack cell draws Via4 cuts of 0.19 um with 0.22 x 0.22 um "
     "spaces. The interposer PDK asks for 0.19 um and 0.29 x 0.22 um. Check that "
     "PDK_ROOT and INTERPOSER_PDK_ROOT point to matching versions."),
    ("TV2_a", 0.8, 1, ("TopMetal2", "TopMetal1"),
     "The SG13G2 via_stack cell draws TopVia2 cuts of 0.8 um. The interposer PDK "
     "asks for 0.9 um. Check that PDK_ROOT and INTERPOSER_PDK_ROOT point to "
     "matching versions."),
    ("TV2_a", 0.8, 1, ("TopMetal2", "Metal4"), "cell draws TopVia2 cuts of 0.8 um. "),
    ("Vn_b1", 0.22, 3, ("Metal5", "Metal4"), None),
], ids=["4x4", "one cut", "every level of a stack", "3x3 does not use it"])
def test_a_cell_that_disagrees_with_the_pdk_stops_the_export(
        tmp_path, key, value, k, metals, message):
    """A copy of the SG13G2 cells with one rule changed, in a process of its
    own, since a cell library stays registered for the life of a process.
    Rectangles are not drawn in the cell's place."""
    source = _sg13g2()
    if source is None:
        pytest.skip("no SG13G2 checkout for the via_stack cell (set PDK_ROOT)")
    root = tmp_path / "IHP-Open-PDK"
    target = root.joinpath(*h.GDSGenerator._SG13G2_KLAYOUT_SUBPATH)
    shutil.copytree(source / "python", target / "python",
                    ignore=shutil.ignore_patterns("__pycache__", ".git"))
    (target / "tech").symlink_to(source / "tech", target_is_directory=True)
    changed = 0
    for name in ("sg13g2_tech.json", "sg13g2_tech_mod.json"):
        path = target / "python" / "sg13g2_pycell_lib" / name
        if path.is_file():
            text, n = re.subn(r'("%s"\s*:\s*)[^,\s]+' % key, r"\g<1>%s" % value,
                              path.read_text(encoding="utf-8"))
            path.write_text(text, encoding="utf-8")
            changed += n
    assert changed, "no SG13G2 rules file names %s" % key
    out = tmp_path / "out" / "interposer.gds"
    out.parent.mkdir()
    env = {name: text for name, text in os.environ.items() if name != "KLAYOUT_PATH"}
    env.update(PDK_ROOT=str(root), INTERPOSER_PDK_ROOT=str(FIXTURE_PDK_ROOT),
               KLAYOUT_HOME=str(tmp_path / "klayout"), PYTHONDONTWRITEBYTECODE="1")
    run = subprocess.run(
        [sys.executable, "-c", _WORKER, str(PLUGIN_ROOT),
         str(_board(tmp_path, k, metals)), str(out), str(REFERENCE_LYP)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    assert "LIBRARY %s" % target in run.stdout
    if message is None:
        assert "RESULT True" in run.stdout, run.stderr
        assert _array(_boxes(out, "Via4"))[2:] == ({220}, {220})
        return
    assert "RESULT False" in run.stdout
    assert message in run.stderr
    assert _written(out) == []


def _via4_cuts(columns, rows, size=190, space=(220, 220)):
    """A columns x rows array of Via4 cuts, in dbu."""
    return [db.Box(0, 0, size, size).moved(i * (size + space[0]), j * (size + space[1]))
            for i in range(columns) for j in range(rows)]


_WRONG_COUNT = "draws %d Via4 cuts. The export asked for 9 (3 x 3). "
_WRONG_SPACE = "draws Via4 cuts of %s um with %s um spaces. "


@pytest.mark.parametrize("cuts, message", [
    (_via4_cuts(3, 3), None),
    ([], _WRONG_COUNT % 0),
    (_via4_cuts(3, 2), _WRONG_COUNT % 6),
    (_via4_cuts(9, 1), _WRONG_COUNT % 9),
    ([db.Box(0, 0, 190, 190).moved(i * 410, i * 410) for i in range(9)],
     _WRONG_SPACE % ("0.19", "0.22 x 0.22")),
    (_via4_cuts(3, 3, size=200), _WRONG_SPACE % ("0.2", "0.22 x 0.22")),
    (_via4_cuts(3, 3, space=(250, 220)), _WRONG_SPACE % ("0.19", "0.25 x 0.22")),
    (_via4_cuts(3, 3, space=(220, 250)), _WRONG_SPACE % ("0.19", "0.22 x 0.25")),
], ids=["right", "none", "too few", "one row", "diagonal", "size", "space in x",
        "space in y"])
def test_the_cuts_of_a_cell_are_measured(cuts, message):
    """On cells drawn by hand, so it runs without the SG13G2 cells."""
    gen = h.GDSGenerator(h.LayerMap(str(REFERENCE_LYP)), "TOP", "METRIC", [], via_rules=VIA_RULES)
    cell = gen.layout.create_cell("DRAWN")
    for cut in cuts:
        cell.shapes(gen._get_gds_layer("Via4")).insert(cut)
    if message is None:
        gen._check_cell_cuts(cell, "Via4", 3)
        return
    with pytest.raises(h.ViaCellRefused) as refused:
        gen._check_cell_cuts(cell, "Via4", 3)
    assert str(refused.value).startswith("The SG13G2 via_stack cell " + message)


def test_a_layer_file_without_the_cuts_is_refused(monkeypatch):
    gen = h.GDSGenerator(h.LayerMap(str(REFERENCE_LYP)), "TOP", "METRIC", [], via_rules=VIA_RULES)
    def absent(name):
        raise KeyError(name)
    monkeypatch.setattr(gen, "_get_gds_layer", absent)
    with pytest.raises(h.ViaCellRefused) as refused:
        gen._check_cell_cuts(gen.layout.create_cell("DRAWN"), "Via4", 3)
    assert str(refused.value) == (
        "The layer properties file %s has no layer Via4.drawing, so the export "
        "cannot check the cuts of the vias. Add that layer to the file."
        % REFERENCE_LYP)


# ---------------------------------------------------------------------------
# The routed document
# ---------------------------------------------------------------------------

def _via4_document(k):
    """The first via of the document as one k x k Via4 array, drawn as the
    rules give it at one pitch."""
    pitch = RULES["Vn_a"] + RULES["Vn_b"]
    pad = round(_via4_pad(k), 6)

    def edit(document):
        net = next(net for net in document["nets"] if net["drawn"])
        drawn, single = net["drawn"][0], net["vias"][0]
        x, y = 176.0, 675.0
        same = {"via": "Via4_C", "bottom_layer": "Metal4", "top_layer": "Metal5"}
        drawn.update(same, x=x, y=y, cut=RULES["Vn_a"], enclosure=RULES["Vn_c1"],
                     pad=[pad, pad], k=k, pitch=round(pitch, 6))
        steps = [(i - (k - 1) / 2) * pitch for i in range(k)]
        net["vias"][0:1] = [dict(single, **same, x=x + dx, y=y + dy, size=None,
                                 array="a0") for dy in steps for dx in steps]
    return edit


def test_a_routed_via4_array_above_three_is_refused(tmp_path, pdk, capsys):
    ok, out = _export(tmp_path, routed_geometry_path=str(stage(tmp_path, _via4_document(4))))
    err = capsys.readouterr().err
    assert ok is False
    assert ("Net Net-(J1-Pad1), via Via4_C at (176, 675): the document has a 4 x 4 "
            "Via4 array with the same pitch in x and y, 0.41 um. Via4 arrays "
            "larger than 3 x 3 need 0.29 um between cuts in one direction (rule "
            "V4.b1), which this document format cannot describe. Route this "
            "connection with at most 3 cuts in one direction.") in err
    assert _written(out) == []


def test_a_routed_via4_array_of_three_is_drawn(tmp_path, pdk, path, capsys):
    ok, out = _export(tmp_path, routed_geometry_path=str(stage(tmp_path, _via4_document(3))))
    assert ok is True
    _drew_with(path, capsys)
    assert _array(_boxes(out, "Via4")) == (9, {(190, 190)}, {220}, {220})


def _geometry(gds):
    """sha256 over the merged polygons of every layer, in nm."""
    layout = db.Layout()
    layout.read(str(gds))
    digest = hashlib.sha256()
    for index in sorted(layout.layer_indexes(),
                        key=lambda i: (layout.get_info(i).layer, layout.get_info(i).datatype)):
        region = db.Region(layout.top_cell().begin_shapes_rec(index)).merged()
        if not region.is_empty():
            digest.update(("%s %s\n" % (layout.get_info(index), sorted(
                str(p) for p in region.each()))).encode())
    return digest.hexdigest()


#: The routed_t03 document drawn as rectangles by the export that still had
#: its own via values, which were the PDK's.
#: To compute it again after a wanted change: _geometry() of the same export.
ROUTED_T03_GEOMETRY = "b82baf34320bc32e05bfb469b353b46574448ded492bc1a38ad8bc270cfbaf70"


def test_the_routed_example_draws_as_before(tmp_path, pdk, monkeypatch):
    monkeypatch.setattr(h.GDSGenerator, "_check_pcells_available", lambda self: False)
    ok, out = _export(tmp_path, routed_geometry_path=str(stage(tmp_path)))
    assert ok is True
    assert _geometry(out) == ROUTED_T03_GEOMETRY
