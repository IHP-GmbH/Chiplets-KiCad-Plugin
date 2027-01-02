# SPDX-License-Identifier: GPL-3.0-or-later
"""The metal a via draws is held against every other net before the GDS exists.

A via's landing can be larger than its pad on the board: the cut array is
rounded up to whole cuts, and a large Via4 array is wider than it is high.
KiCad checked the board's pad, not this metal. Two nets that touch merge into
one polygon, a short that no space rule of a DRC deck can report.

Each case is a small board, exported as a whole: what counts is the verdict,
the text a user reads, and that a refused export leaves no file behind.
"""
import hashlib
import json
import sys
from pathlib import Path

import klayout.db as db
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import hyp_to_gds as h  # noqa: E402

from .conftest import RULES_FILE, VIA_RULES  # noqa: E402
from .routed_t03_stage import IO_PADS, stage  # noqa: E402
from .test_layer_map_parity import REFERENCE_LYP  # noqa: E402

METALS = ("TopMetal2", "TopMetal1", "Metal5", "Metal4")
GDS = {"Metal4": (50, 0), "Metal5": (67, 0), "TopMetal1": (126, 0),
       "TopMetal2": (134, 0)}
WIDTH = 2.0
LAST_LINE = "Refusing to export: no layout, sidecar or .chiplet was written."
ADVICE = ("Move the track or pad of B away, or use a smaller via.")


def _um(value):
    return "%.10f" % (value * 1e-6)


def _seg(x1, y1, x2, y2, layer, width=WIDTH):
    return "  (SEG X1=%s Y1=%s X2=%s Y2=%s W=%s L=\"%s\")" % (
        *map(_um, (x1, y1, x2, y2, width)), layer)


def _via(x=0.0, y=0.0, stack=0):
    return "  (VIA X=%s Y=%s P=%d)" % (_um(x), _um(y), stack)


def _pin(x, y, ref, stack=0):
    return "  (PIN X=%s Y=%s R=\"%s\" P=%d)" % (_um(x), _um(y), ref, stack)


def _hyp(nets, stacks):
    """A dieless board: ``nets`` {name: lines}, ``stacks`` [(pad um, metals)]."""
    b = 90
    lines = ["{VERSION=2.14}", "{UNITS=METRIC LENGTH}", '{BOARD "b"']
    corners = [(-b, -b), (b, -b), (b, b), (-b, b), (-b, -b)]
    for (x1, y1), (x2, y2) in zip(corners, corners[1:]):
        lines.append("  (PERIMETER_SEGMENT X1=%s Y1=%s X2=%s Y2=%s)"
                     % tuple(map(_um, (x1, y1, x2, y2))))
    lines += ["}", "{STACKUP"]
    lines += ['  (SIGNAL T=3.5e-05 P=0 C=1.724e-08 L="%s" M=COPPER)' % m
              for m in METALS]
    lines.append("}")
    for index, (pad, metals) in enumerate(stacks):
        lines.append("{PADSTACK=%d, %s" % (index, _um(pad / 2)))
        lines += ['  ("%s", 0, %s, %s, 0.0, M)' % (m, _um(pad), _um(pad))
                  for m in metals]
        lines.append("}")
    for name, items in nets.items():
        lines += ['{NET="%s"' % name, *items, "}"]
    return "\n".join(lines) + "\n"


@pytest.fixture(params=["cell", "rectangles"])
def drawing(request, monkeypatch):
    """Both ways the export draws a via."""
    if request.param == "rectangles":
        monkeypatch.setattr(h.GDSGenerator, "_check_pcells_available",
                            lambda self: False)
    elif not h.GDSGenerator(h.LayerMap(str(REFERENCE_LYP)), "TOP", "METRIC", [],
                            via_rules=VIA_RULES)._pcells_available:
        pytest.skip("SG13_dev via_stack PCell not available")
    return request.param


@pytest.fixture
def export(tmp_path, capsys):
    def run(nets, stacks, **options):
        folder = tmp_path / "out"
        folder.mkdir(exist_ok=True)
        hyp = tmp_path / "board.hyp"
        hyp.write_text(_hyp(nets, stacks))
        capsys.readouterr()
        ok = h.convert_hyp_to_gds(
            hyp_path=str(hyp), output_path=str(folder / "board.gds"),
            lyp_path=str(REFERENCE_LYP), tech_json_path=str(RULES_FILE),
            **options)
        said = capsys.readouterr()
        return ok, said.err, sorted(p.name for p in folder.iterdir()), said.out
    return run


def _refused(result, *texts):
    ok, err, files, _out = result
    assert ok is False, "the export went through"
    for text in texts:
        assert text in err
    assert LAST_LINE in err
    assert files == []


def _exported(result):
    ok, err, files, _out = result
    assert ok is True, err
    assert "board.gds" in files


def _landing(pad, metals, layer):
    """(width, height) in um of the metal such a via draws on ``layer``."""
    gen = h.GDSGenerator(h.LayerMap(str(REFERENCE_LYP)), "TOP", "METRIC",
                         list(METALS), via_rules=VIA_RULES)
    stack = h.Padstack(index=0, drill=0.0, layers=list(metals),
                       pad_width=pad * 1e-6, pad_height=pad * 1e-6)
    assert gen.add_via(h.Via(net_name="A", x=0.0, y=0.0, padstack_index=0), stack)
    index = gen.layout.layer(*GDS[layer])
    box = db.Region(gen.top_cell.begin_shapes_rec(index)).merged().bbox()
    return box.width() * gen.layout.dbu, box.height() * gen.layout.dbu


LOW = ("Metal5", "Metal4")


def _beside(gap, pad, layer="Metal5"):
    """Net A's via, and net B's track ``gap`` um right of its board pad."""
    x = pad / 2 + gap + WIDTH / 2
    return {"A": [_seg(0, 0, -40, 0, "Metal4"), _via()],
            "B": [_seg(x, -40, x, 40, layer)]}


# --- touching ---------------------------------------------------------------

@pytest.mark.parametrize("pad, gap", [(20.0, 1.0), (5.0, 0.4)])
def test_a_landing_on_another_nets_track_is_refused(export, drawing, pad, gap):
    width, height = _landing(pad, LOW, "Metal5")
    assert width / 2 >= pad / 2 + gap, "the case no longer touches"
    _refused(export(_beside(gap, pad), [(pad, LOW)]),
             "In the layout, the via of net A at (0.000, 0.000) um touches net B "
             "on Metal5. Its metal there is %.3f x %.3f um, larger than its pad "
             "on the board. %s" % (width, height, ADVICE))


def test_a_metal_the_padstack_leaves_out_is_checked_too(export, drawing):
    # The via draws every metal between its ends.
    nets = {"A": [_seg(0, 0, -40, 0, "Metal5"), _via()],
            "B": [_seg(0, -40, 0, 40, "TopMetal1")]}
    _refused(export(nets, [(5.0, ("TopMetal2", "Metal5"))]),
             "touches net B on TopMetal1.")


def test_a_via_drawn_deeper_than_meant_is_caught_where_it_lands(export, drawing):
    # What KiCad writes for a via that is not marked blind.
    nets = {"A": [_seg(0, 0, -40, 0, "TopMetal2"), _via()],
            "B": [_seg(-40, 0, 40, 0, "Metal5")]}
    _refused(export(nets, [(5.0, METALS)]), "touches net B on Metal5.")


def test_a_pad_no_larger_than_the_boards_is_not_called_larger(export, drawing):
    # A one-cut via draws exactly its 1.9 um pad.
    nets = {"A": [_seg(0, 0, -40, 0, "TopMetal2"), _via()],
            "B": [_seg(0, -40, 0, 40, "TopMetal1")]}
    assert _landing(1.9, ("TopMetal2", "TopMetal1"), "TopMetal1") == (
        pytest.approx((1.9, 1.9)))
    result = export(nets, [(1.9, ("TopMetal2", "TopMetal1"))])
    _refused(result, "Its metal there is 1.900 x 1.900 um. " + ADVICE)
    assert "larger than its pad" not in result[1]


def test_two_landings_that_touch_are_refused(export, drawing):
    width = _landing(20.0, LOW, "Metal5")[0]
    nets = {"A": [_seg(0, 0, 0, -40, "Metal4"), _via()],
            "B": [_seg(width, 0, width, 40, "Metal4"), _via(width, 0)]}
    result = export(nets, [(20.0, LOW)])
    _refused(result, "touches net B on Metal4.", "touches net B on Metal5.")
    # Said once, not once from each side.
    assert result[1].count(" on Metal5.") == 1


def test_an_arc_counts_like_a_track(export, drawing):
    # A quarter of radius 20 um around (0, -20) passes through the via.
    arc = ("  (ARC X1=%s Y1=%s X2=%s Y2=%s XC=%s YC=%s R=%s W=%s L=\"Metal5\")"
           % tuple(map(_um, (20, -20, -20, -20, 0, -20, 20, WIDTH))))
    nets = {"A": [_seg(0, 0, 0, 40, "Metal4"), _via()], "B": [arc]}
    _refused(export(nets, [(5.0, LOW)]), "touches net B on Metal5.")


# --- pads -------------------------------------------------------------------

def _pad_file(tmp_path, x, y, size=40.0):
    """Drawn die pads, as --cupillar-gds takes them: one TopMetal2 square."""
    layout = db.Layout()
    layout.dbu = 0.001
    top, pad = layout.create_cell("PILLARS_U1"), layout.create_cell("PAD")
    pad.shapes(layout.layer(*GDS["TopMetal2"])).insert(
        db.DBox(-size / 2, -size / 2, size / 2, size / 2))
    top.insert(db.DCellInstArray(pad, db.DTrans(db.DVector(x, y))))
    path = tmp_path / "pads.gds"
    layout.write(str(path))
    return str(path)


HIGH = ("TopMetal2", "TopMetal1")


@pytest.mark.parametrize("named_by", ["pin", "track"])
def test_a_landing_on_another_nets_die_pad_is_refused(export, drawing, tmp_path,
                                                      named_by):
    owner = {"pin": _pin(30, 0, "U1.1"),
             "track": _seg(45, 0, 80, 0, "TopMetal2")}[named_by]
    nets = {"A": [_seg(5, 0, -40, 0, "TopMetal1"), _via(5, 0)], "B": [owner]}
    pads = _pad_file(tmp_path, 25, 0)
    _refused(export(nets, [(5.0, HIGH)], cupillar_gds_path=pads),
             "touches net B on TopMetal2.")


def test_a_via_in_a_die_pad_of_its_own_net_is_exported(export, drawing, tmp_path):
    nets = {"A": [_seg(20, 0, -40, 0, "TopMetal1"), _via(20, 0),
                  _pin(25, 0, "U1.1")]}
    pads = _pad_file(tmp_path, 25, 0)
    _exported(export(nets, [(5.0, HIGH)], cupillar_gds_path=pads))


def test_a_pad_without_a_pin_has_the_net_of_the_vias_on_it(export, drawing,
                                                           tmp_path):
    # The routed geometry gives pins no place. B leaves its pad through a via.
    nets = {"A": [_seg(12, 0, -40, 0, "TopMetal1"), _via(12, 0)],
            "B": [_seg(35, 0, 80, 0, "TopMetal1"), _via(35, 0)]}
    pads = _pad_file(tmp_path, 25, 0)
    _refused(export(nets, [(5.0, HIGH)], cupillar_gds_path=pads),
             "touches net B on TopMetal2.")
    del nets["B"]
    _exported(export(nets, [(5.0, HIGH)], cupillar_gds_path=pads))


def test_the_pin_names_the_pad_before_the_vias_on_it(export, drawing, tmp_path):
    # B's own via is not at fault for A's.
    nets = {"A": [_seg(12, 0, -40, 0, "TopMetal1"), _via(12, 0)],
            "B": [_seg(35, 0, 80, 0, "TopMetal1"), _via(35, 0), _pin(25, 0, "U1.1")]}
    result = export(nets, [(5.0, HIGH)], cupillar_gds_path=_pad_file(tmp_path, 25, 0))
    _refused(result, "the via of net A at (12.000, 0.000) um touches net B")
    assert "the via of net B" not in result[1]


@pytest.fixture
def square_pads(monkeypatch):
    """Wire-bond pads as plain squares, so no PDK cell is needed."""
    def square(self, size_x_um, size_y_um):
        cell = self.layout.create_cell("WB_PAD")
        cell.shapes(self.layout.layer(*GDS["TopMetal2"])).insert(
            db.DBox(-size_x_um / 2, -size_y_um / 2, size_x_um / 2, size_y_um / 2))
        return cell
    monkeypatch.setattr(h.GDSGenerator, "_create_wire_bond_pad_cell", square)


@pytest.fixture
def io_pad(tmp_path, square_pads):
    """A 60 um wire-bond pad at (40, 0), its net as the manifest gives it."""
    def write(net):
        manifest = tmp_path / "io_pads.json"
        manifest.write_text(json.dumps({
            "schema": "chiplet-io-pad-manifest", "version": "1.0.0",
            "frame": "board_absolute_ynegated_um",
            "io_pads": [{"ref": "J1", "io_class": "wire_bond", "x_um": 40.0,
                         "y_um": 0.0, "size_x_um": 60.0, "size_y_um": 60.0,
                         "net": net, "layer": "TopMetal2"}]}))
        return str(manifest)
    return write


@pytest.mark.parametrize("net, touches", [("B", True), ("A", False)])
def test_io_pads_count_with_their_net(export, drawing, io_pad, net, touches):
    # No PIN line: the manifest itself names the pad's net.
    nets = {"A": [_seg(12, 0, -40, 0, "TopMetal1"), _via(12, 0)],
            "B": [_seg(-40, 40, 40, 40, "Metal5")]}
    result = export(nets, [(5.0, HIGH)], io_pads_json=io_pad(net))
    if touches:
        _refused(result, "touches net B on TopMetal2.")
    else:
        _exported(result)


@pytest.mark.parametrize("pin", [True, False])
def test_an_io_pads_other_name_is_not_another_net(export, drawing, io_pad, pin):
    """The manifest can hold the planner's name of a net the board calls
    otherwise. The board's name counts, from the pin or from the via on the pad."""
    name = "Net-(J1-Pad1)"
    nets = {name: [_seg(12, 0, -40, 0, "TopMetal1"), _via(12, 0)]}
    if pin:
        nets[name].append(_pin(40, 0, "J1.1"))
    _exported(export(nets, [(5.0, HIGH)], io_pads_json=io_pad("U1_ext[0]")))


@pytest.mark.parametrize("own", [True, False])
def test_a_routed_io_pad_has_the_boards_net(drawing, square_pads, tmp_path,
                                            capsys, own):
    """The document gives both names of a net, the io pad only the planner's."""
    pads = json.loads(IO_PADS.read_text())["io_pads"]
    owner = {}

    def into_the_pad(document):
        names = {net["name"]: net for net in document["nets"]}
        pad = next(p for p in pads if p["net"] in names)
        net = names[pad["net"]]
        assert net["board_name"] != net["name"]
        if not own:
            net = next(n for n in document["nets"] if n is not net)
        owner["pad"] = names[pad["net"]]["board_name"]
        # Alone on the pad, so only the manifest can name it.
        names[pad["net"]]["segments"] = [
            s for s in names[pad["net"]]["segments"] if s["layer"] != "TopMetal2"]
        for key in ("vias", "drawn"):
            net[key][0].update(x=pad["x_um"], y=pad["y_um"])
    out = tmp_path / "board.gds"
    ok = h.convert_hyp_to_gds(
        hyp_path="", output_path=str(out), lyp_path=str(REFERENCE_LYP),
        tech_json_path=str(RULES_FILE), io_pads_json=str(IO_PADS),
        routed_geometry_path=str(stage(tmp_path, into_the_pad)))
    err = capsys.readouterr().err
    if own:
        assert ok is True, err
    else:
        assert "touches net %s on TopMetal2." % owner["pad"] in err
        assert ok is False and not out.exists()


# --- capacitors -------------------------------------------------------------

needs_capacitor = [
    pytest.mark.needs_sibling_sources,
    pytest.mark.skipif(
        h._discover_path_var("INTERPOSER_PDK_ROOT") is None,
        reason="interposer PDK not resolvable; cannot create IntM4TM2 PCells")]


def _capacitor(tmp_path, side):
    path = tmp_path / "cmim_devices.json"
    path.write_text(json.dumps({"version": 2, "cmim_devices": [
        {"ref": "C1", "x_um": 0, "y_um": 0, "w": "%gum" % side,
         "l": "%gum" % side, "m": 1}]}))
    return str(path)


#: Both pins of a capacitor are at its centre, each on its plate's metal.
PLATES = [(5.0, ("TopMetal1",)), (5.0, ("Metal5",))]


@pytest.mark.usefixtures("drawing")
class TestCapacitors:
    pytestmark = needs_capacitor

    def test_a_plate_counts_with_the_net_of_its_pin(self, export, tmp_path):
        nets = {"VDD": [_pin(0, 0, "C1.1", 1)], "VSS": [_pin(0, 0, "C1.2", 2)],
                "A": [_seg(24.5, 0, 60, 0, "Metal4"), _via(24.5, 0)]}
        result = export(nets, [(20.0, LOW), *PLATES],
                        cmim_devices_json=_capacitor(tmp_path, 25.2))
        _refused(result, "the via of net A at (24.500, 0.000) um touches net VSS "
                 "on Metal5.")
        assert "net VDD" not in result[1]

    def test_a_capacitor_under_a_die_pad_does_not_name_the_pad(self, export,
                                                               tmp_path):
        nets = {"SIG": [_seg(18, 0, 80, 0, "TopMetal1"), _via(18, 0),
                        _pin(0, 0, "U1.1")],
                "VDD": [_pin(0, 0, "C1.1", 1)], "VSS": [_pin(0, 0, "C1.2", 2)]}
        _exported(export(nets, [(1.9, HIGH), *PLATES],
                         cupillar_gds_path=_pad_file(tmp_path, 0, 0, 50.0),
                         cmim_devices_json=_capacitor(tmp_path, 7.9)))


# --- space ------------------------------------------------------------------

def test_a_landing_below_the_minimum_space_is_refused(export, drawing):
    width, height = _landing(1.52, LOW, "Metal5")
    gap = 1.52 / 2 + 0.21 - width / 2
    space = VIA_RULES.metal_space["Mn_b"]
    assert 0 < gap < space
    result = export(_beside(0.21, 1.52), [(1.52, LOW)])
    ok, err, files, _out = result
    assert ok is False and files == []
    assert round(gap, 3) < space - 0.001
    assert ("In the layout, the via of net A at (0.000, 0.000) um is %.3f um from "
            "net B on Metal5, and the interposer PDK asks for at least %g um. Its "
            "metal there is %.3f x %.3f um, larger than its pad on the board. %s"
            % (gap, space, width, height, ADVICE)) in err
    assert LAST_LINE in err


@pytest.mark.parametrize("layer, key, metals", [
    ("Metal5", "Mn_b", LOW), ("TopMetal1", "TM1_b", HIGH),
    ("TopMetal2", "TM2_b", HIGH)])
def test_the_limit_is_the_pdks_space_to_the_grid_step(export, drawing, layer,
                                                      key, metals):
    pad, grid = 5.0, 0.005
    half = _landing(pad, metals, layer)[0] / 2
    x = half + VIA_RULES.metal_space[key] + WIDTH / 2
    # The next grid point at or above the exact limit.
    x = -(-round(x * 1000) // 5) * 5 / 1000
    other = metals[0] if layer == metals[1] else metals[1]

    def board(at):
        return {"A": [_seg(0, 0, -40, 0, other), _via()],
                "B": [_seg(at, -40, at, 40, layer)]}
    _exported(export(board(x), [(pad, metals)]))
    # A failed export must not be excused by the file the first one wrote.
    out = export(board(x - grid), [(pad, metals)])
    assert out[0] is False
    assert "um from net B on %s" % layer in out[1]


@pytest.mark.parametrize("pad", [1.9, 5.0, 20.0])
def test_what_is_checked_is_what_is_written(export, drawing, tmp_path,
                                            monkeypatch, pad):
    """Off the manufacturing grid too: the landing moves with the snap."""
    seen = []
    real = h._via_landings.check

    def check(landings, *args, **kwargs):
        seen.extend(landings)
        return real(landings, *args, **kwargs)
    monkeypatch.setattr(h._via_landings, "check", check)
    x, y = 3.0024, -7.0013
    _exported(export({"A": [_via(x, y)]}, [(pad, METALS)]))
    layout = db.Layout()
    layout.read(str(tmp_path / "out" / "board.gds"))
    (landing,) = seen
    assert sorted(landing.metal) == sorted(METALS)
    for name, metal in landing.metal.items():
        written = db.Region(layout.top_cell().begin_shapes_rec(
            layout.layer(*GDS[name])))
        assert (written ^ metal).is_empty()


# --- what passes ------------------------------------------------------------

def test_a_clear_track_and_the_vias_own_track_are_exported(export, drawing):
    nets = _beside(5.0, 20.0)
    nets["A"].append(_seg(0, 0, 0, 40, "Metal5"))
    _exported(export(nets, [(20.0, LOW)]))


NETLESS = {"EmptyNet0": [_seg(0, 0, -40, 0, "TopMetal1")],
           "EmptyNet1": [_seg(0, 0, 40, 0, "TopMetal2")], "EmptyNet2": [_via()]}


def test_copper_without_a_net_is_not_held_against_its_like(export, drawing):
    # The .hyp gives each such item a net of its own, joined or not. It is not
    # refused, and not passed over in silence either.
    nets = dict(NETLESS, EmptyNet3=[_via(-20, -30)], EmptyNet4=[_via(-40, 0)])
    result = export(nets, [(5.0, HIGH)])
    _exported(result)
    assert result[1].count(
        "Warning: 2 vias join pieces of metal that have no net. The check cannot "
        "tell whether they should be joined. The first one is at (0.000, 0.000) "
        "mm; look at them in the layout.") == 1


def test_one_via_between_netless_metal_is_said_in_the_singular(export, drawing):
    result = export(NETLESS, [(5.0, HIGH)])
    assert "Warning: 1 via joins pieces of metal that have no net." in result[1]


def test_a_board_with_nets_says_nothing_of_metal_without(export, drawing):
    result = export(_beside(5.0, 20.0), [(20.0, LOW)])
    _exported(result)
    assert "have no net" not in result[1]


def test_copper_without_a_net_is_held_against_a_net(export, drawing):
    nets = dict(NETLESS, B=[_seg(0, -40, 0, 40, "Metal5")])
    _refused(export(nets, [(5.0, METALS)]), "touches net B on Metal5.")


# --- the report ---------------------------------------------------------------

def _report(tmp_path):
    return json.loads((tmp_path / "out" / "board_via_check.json").read_text())


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_report_names_what_was_judged_and_what_was_not(export, drawing, tmp_path):
    nets = dict(NETLESS, EmptyNet3=[_via(-20, -30)], EmptyNet4=[_via(-40, 0)])
    _exported(export(nets, [(5.0, HIGH)]))
    assert _report(tmp_path) == {
        "schema": "adk-via-check", "version": "1.1.0",
        "judged": {"kind": "hyp", "sha256": _sha256(tmp_path / "board.hyp")},
        "layout": {"sha256": _sha256(tmp_path / "out" / "board.gds")},
        "vias_checked": 3,
        "not_judged": [{"reason": "metal_without_net", "count": 2,
                        "first": {"x_um": 0.0, "y_um": 0.0}}],
        "space_not_stated": [],
        "board_file": {"compared": False, "reason": "no_board_file",
                       "pieces_not_compared": None}}


def test_the_report_holds_what_the_board_file_check_found(export, tmp_path):
    given = {"reason": "net_given_on_loading", "count": 3,
             "first": {"x_um": 1.0, "y_um": -2.0}}
    compared = {"compared": True, "reason": None, "pieces_not_compared": 4}
    handed = tmp_path / "check.json"
    handed.write_text(json.dumps(
        {"board_file": compared, "not_judged": [given]}))
    _exported(export(_beside(5.0, 20.0), [(20.0, LOW)],
                     board_check_json=str(handed)))
    report = _report(tmp_path)
    assert report["board_file"] == compared
    assert report["not_judged"] == [given]


@pytest.mark.parametrize("text", [None, "{"], ids=["missing", "broken"])
def test_a_board_check_that_cannot_be_read_stops_the_export(
        export, tmp_path, text):
    handed = tmp_path / "check.json"
    if text:
        handed.write_text(text)
    ok, err, files, _out = export(_beside(5.0, 20.0), [(20.0, LOW)],
                                  board_check_json=str(handed))
    assert ok is False and files == []
    assert "ERROR: could not read the board check %s: " % handed in err


def test_a_pad_nothing_names_is_counted(export, tmp_path):
    nets = {"A": [_seg(-60, 0, -40, 0, "TopMetal1"), _via(-60, 0)]}
    _exported(export(nets, [(5.0, HIGH)],
                     cupillar_gds_path=_pad_file(tmp_path, 25, 0)))
    assert _report(tmp_path)["not_judged"] == [{
        "reason": "pad_not_named", "count": 1,
        "first": {"x_um": 25.0, "y_um": 0.0}}]


def test_a_board_without_vias_has_a_report_too(export, tmp_path):
    _exported(export({"A": [_seg(0, 0, 40, 0, "Metal5")]}, []))
    report = _report(tmp_path)
    assert (report["vias_checked"], report["not_judged"]) == (0, [])


def test_a_refused_export_has_no_report(export, tmp_path):
    _refused(export(_beside(1.0, 20.0), [(20.0, LOW)]), "touches net B")
    assert not (tmp_path / "out" / "board_via_check.json").exists()


def test_the_report_names_the_metals_without_a_minimum_space(
        export, tmp_path, monkeypatch):
    real = h.GDSGenerator._metal_space_um
    monkeypatch.setattr(
        h.GDSGenerator, "_metal_space_um",
        lambda self, name: None if name == "Metal5" else real(self, name))
    _exported(export(_beside(5.0, 20.0), [(20.0, LOW)]))
    assert _report(tmp_path)["space_not_stated"] == ["Metal5"]


def test_the_report_holds_the_layout_the_fill_left(export, tmp_path, monkeypatch):
    def fill(path, *_args):
        layout = db.Layout()
        layout.read(path)
        layout.top_cell().shapes(layout.layer(67, 22)).insert(db.Box(0, 0, 10, 10))
        layout.write(path)
        return {"status": "ok", "files": [], "report": {}}
    monkeypatch.setattr(h, "_insert_metal_fill", fill)
    _exported(export(_beside(5.0, 20.0), [(20.0, LOW)], insert_metal_fill=True))
    assert (_report(tmp_path)["layout"]["sha256"]
            == _sha256(tmp_path / "out" / "board.gds"))


def test_an_export_that_cannot_write_the_report_fails(export, tmp_path):
    (tmp_path / "out" / "board_via_check.json").mkdir(parents=True)
    ok, err, _files, _out = export(_beside(5.0, 20.0), [(20.0, LOW)])
    assert ok is False
    assert "could not write the via check report" in err


# --- a refusal leaves nothing -------------------------------------------------

def test_a_refusal_removes_the_early_files(export, monkeypatch, tmp_path):
    """What the export listed as written before the layout goes with it."""
    report = tmp_path / "out" / "board_cupillar_drc.json"
    real = h.GDSGenerator.add_board_outline

    def outline(self, segments):
        report.write_text("{}")
        early.append(str(report))
        return real(self, segments)
    early = []
    monkeypatch.setattr(h.GDSGenerator, "add_board_outline", outline)
    real_remove = h._remove_files
    monkeypatch.setattr(h, "_remove_files",
                        lambda paths: real_remove(list(paths) + early))
    _refused(export(_beside(1.0, 20.0), [(20.0, LOW)]), "touches net B")


# --- a technology without a minimum space ------------------------------------

def _check(space_of, gap, notices):
    from chiplet_export import via_landings
    square = lambda x0, x1: db.Region(db.Box(x0, 0, x1, 1000))  # noqa: E731
    landing = via_landings.Landing(net="A", x_um=0.5, y_um=0.5, pad_um=(1.0, 1.0),
                                   metal={"RDL1": square(0, 1000)})
    return via_landings.check(
        [landing, landing], {("RDL1", "B"): square(1000 + gap, 3000)}, 0.001,
        space_of, technology="other", notice=notices.append)


def test_without_a_minimum_space_only_a_touch_is_refused():
    from chiplet_export.via_landings import ViaLandingRefused
    notices = []
    _check({}.get, 1, notices)
    assert notices == [
        "The technology other states no minimum space for RDL1. The export "
        "checked that no via touches another net there. It did not check the "
        "space between them."]
    with pytest.raises(ViaLandingRefused, match="touches net B on RDL1"):
        _check({}.get, 0, [])
    with pytest.raises(ViaLandingRefused, match="asks for at least 0.5 um"):
        _check({"RDL1": 0.5}.get, 1, [])
