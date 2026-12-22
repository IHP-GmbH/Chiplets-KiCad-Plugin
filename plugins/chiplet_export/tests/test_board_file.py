# SPDX-License-Identifier: GPL-3.0-or-later
"""The board file held against the board KiCad loaded from it."""

import sys
from types import SimpleNamespace

import pytest

from chiplet_export import board_file
from chiplet_export.board_file import (
    BoardFileRefused, BoardFileUnread, Compared, NO_BOARD_FILE, Piece,
    check, read)

LAST = "Refusing to export: no layout, sidecar or .chiplet was written."
HEAD = '''(kicad_pcb (version 20251027) (generator "test (one")
 (layers (0 "F.Cu" signal "TopMetal2") (4 "In1.Cu" signal "TopMetal1")
  (6 "In2.Cu" signal "Metal5") (2 "B.Cu" signal "Metal4") (25 "Edge.Cuts" user))
 (property "NOTE" "a \\"quoted\\" (via (at 1 1)")
 (net 0 "") (net 1 "A") (net 2 "B (x)")
'''
TRACK = ('(segment (start 1 2) (end 3 2) (width 0.01) (layer "In2.Cu") '
         '(net %s) (uuid "t1"))')
VIA = ('(via %s (at 1.5 2) (size 0.012) (drill 0.008) '
       '(layers "F.Cu" "In2.Cu") (net 1) (uuid "v1"))')
FULL = ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")
MM = 1000000


def board(tmp_path, *items, head=HEAD):
    path = tmp_path / "board.kicad_pcb"
    path.write_text(head + "\n".join(items) + "\n)\n", encoding="utf-8")
    return path


def loaded_via(net="A", layers=("F.Cu", "B.Cu"), uuid="v1"):
    return Piece("via", uuid, net, (1500000, 2 * MM), layers)


def loaded_track(net="B (x)", uuid="t1", x=1):
    return Piece("track", uuid, net, (x * MM, 2 * MM), ("In2.Cu",))


def refusal(path, *loaded, just_loaded=True):
    with pytest.raises(BoardFileRefused) as caught:
        check(read(path), loaded, just_loaded=just_loaded)
    return str(caught.value)


def test_the_file_is_read_by_name_and_only_at_its_top_level(tmp_path):
    nested = '(group "g" (via (at 9 9) (layers "F.Cu" "In1.Cu") (net 1)))'
    found = read(board(tmp_path, TRACK % 2, VIA % "blind", nested))
    assert found.copper == FULL
    assert found.pieces == (
        loaded_track(),
        loaded_via(layers=("F.Cu", "In2.Cu"))._replace(marked=True))


@pytest.mark.parametrize("net, name", [
    ("0", ""), ("2", "B (x)"), ('2 "B (x)"', "B (x)")])
def test_a_net_is_read_by_its_number(tmp_path, net, name):
    assert read(board(tmp_path, TRACK % net)).pieces[0].net == name


def test_a_file_without_a_list_of_nets_gives_their_names(tmp_path):
    """As KiCad 10 writes it. A name may look like a number."""
    head = HEAD[:HEAD.index(' (net 0 "")')].replace("20251027", "20251028")
    found = read(board(tmp_path, TRACK % '"B (x)"',
                       (TRACK % 0).replace("(net 0) ", ""), TRACK % '"7"',
                       head=head))
    assert [piece.net for piece in found.pieces] == ["B (x)", "", "7"]


def test_a_listed_number_is_a_number_in_a_newer_file_too(tmp_path):
    head = HEAD.replace("20251027", "20251028")
    assert read(board(tmp_path, TRACK % 2, head=head)).pieces == (
        loaded_track(),)


def test_net_0_needs_no_entry_in_the_list(tmp_path):
    head = HEAD.replace(' (net 0 "")', "")
    assert read(board(tmp_path, TRACK % 0, head=head)).pieces[0].net == ""


def test_a_track_may_open_the_solder_mask(tmp_path):
    track = (TRACK % 2).replace('(layer "In2.Cu")', '(layers "In2.Cu" "F.Mask")')
    assert read(board(tmp_path, track)).pieces == (loaded_track(),)


def test_what_kicad_skips_is_skipped(tmp_path):
    """A line that starts with #, and a track on no copper layer."""
    found = read(board(tmp_path, "  # (via ((", TRACK % 2,
                       (TRACK % 1).replace("In2.Cu", "Edge.Cuts")))
    assert found.pieces == (loaded_track(),)


def test_a_line_break_in_a_name_is_read_as_kicad_holds_it(tmp_path):
    head = HEAD.replace('"A"', r'"A\n\"\\n"')
    assert read(board(tmp_path, TRACK % 1, head=head)).pieces[0].net == (
        'A\n"\\n')


@pytest.mark.parametrize("text, reason", [
    ("PCBNEW-BOARD Version 1", "not one KiCad board"),
    ("(footprint)", "not a KiCad board"),
    (HEAD, "ends too early"),
    (HEAD + TRACK % 7 + ")", "names a net 7 that it does not list"),
    (HEAD.replace("20251027", "20200101") + ")", "its version is 20200101"),
    (HEAD + (VIA % "").replace(' "In2.Cu"', "") + ")", "via lacks a layer"),
    (HEAD + (VIA % "").replace("In2.Cu", "In9.Cu") + ")", "via lacks a layer"),
    (HEAD.replace('"A"', r'"\x41"') + ")", "writes a name in codes"),
    ("(kicad_pcb (version 20251027))", "lists no copper layers")])
def test_a_file_that_cannot_be_read_is_never_a_board_without_nets(
        tmp_path, text, reason):
    path = tmp_path / "board.kicad_pcb"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(BoardFileUnread, match=reason):
        read(path)


def test_an_unmarked_via_between_inner_layers_is_refused(tmp_path):
    assert refusal(board(tmp_path, VIA % ""), loaded_via()) == (
        "The via of net A at (1.5, 2) mm lists the layers F.Cu to In2.Cu in "
        "the board file, but it is not marked blind, so KiCad treats it as a "
        "via through all copper layers. The layout would get metal and cuts "
        "down to B.Cu. In the board file, write (via blind ...) if the via "
        "should end at In2.Cu, or list F.Cu and B.Cu if it should go through. "
        "Do this before you save the board in KiCad: saving turns it into a "
        "through via without a warning.\n" + LAST)


def test_several_such_vias_are_counted_and_the_first_is_named(tmp_path):
    second = (VIA % "").replace("v1", "v2").replace("1.5", "2.5")
    other = loaded_via(uuid="v2")._replace(at=(2500000, 2 * MM))
    text = refusal(board(tmp_path, VIA % "", second), loaded_via(), other)
    assert text.startswith("2 vias have this fault. The first one:\nThe via "
                           "of net A at (1.5, 2) mm")


@pytest.mark.parametrize("word", ["blind", "buried", "micro"])
def test_a_marked_via_passes(tmp_path, word):
    check(read(board(tmp_path, VIA % word)),
          [loaded_via(layers=("F.Cu", "In2.Cu"))], just_loaded=True)


def test_the_mark_counts_only_before_the_layers(tmp_path):
    """KiCad takes the layers of a via it does not yet know to be blind."""
    late = (VIA % "").replace("(net 1)", "blind (net 1)")
    assert "not marked blind" in refusal(board(tmp_path, late), loaded_via())


def test_a_through_via_passes(tmp_path):
    through = (VIA % "").replace("In2.Cu", "B.Cu")
    check(read(board(tmp_path, through)), [loaded_via()], just_loaded=True)


def test_a_via_corrected_in_the_open_window_passes(tmp_path):
    path = board(tmp_path, VIA % "")
    check(read(path), [loaded_via(layers=("F.Cu", "In2.Cu"))],
          just_loaded=False)
    assert "not marked blind" in refusal(path, loaded_via(), just_loaded=False)


def test_a_via_without_an_id_is_refused_too(tmp_path):
    """Nobody can have corrected it, so the file alone is enough."""
    bare = (VIA % "").replace(' (uuid "v1")', "")
    assert "not marked blind" in refusal(
        board(tmp_path, bare), loaded_via(uuid="made-up"))


NET_CHANGED = (
    "KiCad changed the net of the %s: the board file says B (x), after "
    "loading it is A. KiCad joined them because they touch and this piece of "
    "B (x) reaches no pad of its own net. In the layout it would be part of "
    "A. Move it away from A, or delete it if it is left over. If it should "
    "belong to A, give it that net in the board file. Do this before you save "
    "the board in KiCad: saving writes the new net into the file, and after "
    "that the export cannot find the fault.\n" + LAST)


def test_a_track_whose_net_kicad_changed_is_refused(tmp_path):
    assert refusal(board(tmp_path, TRACK % 2), loaded_track("A")) == (
        NET_CHANGED % "track at (1, 2) mm on In2.Cu")


def test_a_via_whose_net_kicad_changed_is_refused(tmp_path):
    via = (VIA % "blind").replace("(net 1)", "(net 2)")
    assert refusal(
        board(tmp_path, via), loaded_via(layers=("F.Cu", "In2.Cu"))) == (
            NET_CHANGED % "via at (1.5, 2) mm")


def test_several_changed_pieces_are_counted(tmp_path):
    second = (TRACK % 2).replace("t1", "t2").replace("start 1", "start 2")
    text = refusal(board(tmp_path, TRACK % 2, second), loaded_track("A"),
                   loaded_track("A", uuid="t2", x=2))
    assert text.startswith(
        "KiCad changed the net of 2 pieces of metal while it loaded the "
        "board. The first one:\nKiCad changed the net of the track at (1, 2)")


def test_the_depth_is_refused_before_a_changed_net(tmp_path):
    text = refusal(board(tmp_path, TRACK % 2, VIA % ""), loaded_track("A"),
                   loaded_via())
    assert "not marked blind" in text and "changed the net" not in text


NET_DIFFERS = (
    "The net of the track at (1, 2) mm on In2.Cu is A in the open board and "
    "B (x) in the board file. If you changed it yourself, save the board and "
    "export again. If you did not change it, do not save: KiCad joined them "
    "while it opened the board, because they touch and this piece of B (x) "
    "reaches no pad of its own net. Close the board without saving, and in the "
    "board file move the piece away from A, delete it, or give it the net A.\n"
    + LAST)


def test_the_open_window_does_not_say_who_changed_the_net(tmp_path):
    path = board(tmp_path, TRACK % 2, (TRACK % 2).replace("t1", "t2"))
    assert refusal(path, loaded_track("A"), just_loaded=False) == NET_DIFFERS
    assert refusal(path, loaded_track("A"), loaded_track("A", uuid="t2"),
                   just_loaded=False) == (
        "The nets of 2 pieces of metal differ between the open board and the "
        "board file. The first one:\n" + NET_DIFFERS)


def test_a_net_taken_away_in_the_window_is_not_kicads_doing(tmp_path):
    check(read(board(tmp_path, TRACK % 2)), [loaded_track("")],
          just_loaded=False)


def test_a_piece_without_a_net_that_gets_one_passes_and_is_counted(tmp_path):
    found = check(read(board(tmp_path, TRACK % 0)), [loaded_track("A")],
                  just_loaded=True)
    assert found == Compared(net_given=(loaded_track("A"),))
    assert found.report() == {
        "board_file": {"compared": True, "reason": None,
                       "pieces_not_compared": 0},
        "not_judged": [{"reason": "net_given_on_loading", "count": 1,
                        "first": {"x_um": 1000.0, "y_um": -2000.0}}]}


@pytest.mark.parametrize("items, loaded", [
    ([TRACK % 2], loaded_track("A", uuid="new")),
    ([(TRACK % 2).replace(' (uuid "t1")', "")], loaded_track("A", uuid="new")),
    ([TRACK % 1, TRACK % 2], loaded_track("A"))],
    ids=["not-in-the-file", "no-id-in-the-file", "one-id-twice"])
def test_a_piece_without_one_partner_is_counted_not_guessed(
        tmp_path, items, loaded):
    found = check(read(board(tmp_path, *items)), [loaded], just_loaded=True)
    assert found == Compared(not_compared=1)


class Item:
    """What loaded_pieces asks of a pcbnew track."""

    def __init__(self, piece):
        self.piece = piece
        self.m_Uuid = SimpleNamespace(AsString=lambda: piece.uuid.upper())

    def Type(self):
        return self.piece.kind

    def Cast(self):
        return self

    def GetPosition(self):
        return SimpleNamespace(x=self.piece.at[0], y=self.piece.at[1])

    GetStart = GetPosition

    def GetNetname(self):
        return self.piece.net

    def TopLayer(self):
        return self.piece.layers[0]

    def BottomLayer(self):
        return self.piece.layers[-1]

    GetLayer = TopLayer


def pcb(path, *pieces):
    return SimpleNamespace(
        GetFileName=lambda: str(path), GetTracks=lambda: map(Item, pieces),
        GetStandardLayerName=lambda layer: layer)


@pytest.fixture
def pcbnew(monkeypatch):
    monkeypatch.setitem(sys.modules, "pcbnew",
                        SimpleNamespace(PCB_VIA_T="via"))


def test_loaded_pieces_are_read_as_the_file_is(pcbnew):
    pieces = [loaded_track(), loaded_via()]
    assert board_file.loaded_pieces(pcb("", *pieces)) == pieces


@pytest.mark.parametrize("count, words", [
    (1, "1 piece of metal was not found in the board file %s, so the export "
        "did not check whether KiCad changed its net while loading."),
    (2, "2 pieces of metal were not found in the board file %s, so the export "
        "did not check whether KiCad changed their nets while loading.")])
def test_only_a_board_just_loaded_warns_of_pieces_not_found(
        tmp_path, pcbnew, count, words):
    path = board(tmp_path)
    loaded = pcb(path, *[loaded_track(uuid=str(n)) for n in range(count)])
    assert board_file.compare(loaded, just_loaded=True) == Compared(
        not_compared=count, warning="Warning: " + words % path)
    assert board_file.compare(loaded, just_loaded=False) == Compared(
        not_compared=count)


def test_a_file_not_read_is_said_and_reported(tmp_path, pcbnew):
    path = tmp_path / "board.brd"
    path.write_text("PCBNEW-BOARD Version 1", encoding="utf-8")
    found = board_file.compare(pcb(path, loaded_track()), just_loaded=True)
    assert found.warning == (
        "Warning: the export could not read the board file %s, so it did not "
        "check the depth of the vias or whether KiCad changed a net while "
        "loading." % path)
    assert found.report()["board_file"] == {
        "compared": False, "reason": "board_file_not_read",
        "pieces_not_compared": None}


@pytest.mark.parametrize("name", ["", "never_saved.kicad_pcb"])
def test_a_board_without_a_file_has_nothing_to_compare(tmp_path, name):
    found = board_file.compare(pcb(name and tmp_path / name), just_loaded=False)
    assert found == NO_BOARD_FILE == Compared("no_board_file")
