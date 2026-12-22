# SPDX-License-Identifier: GPL-3.0-or-later
"""What the real KiCad does to a board on loading it, and that it is found.

board_file.py leaves zones out because KiCad does not change their net. If a
test here fails with a new KiCad, KiCad has changed and board_file.py must
follow.
"""

import pytest

from chiplet_export import board_file

pcbnew = pytest.importorskip(
    "pcbnew", reason="needs pcbnew (KiCad Python)")

HEAD = '''(kicad_pcb (version 20241229) (generator "test")
 (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal "TopMetal2") (4 "In1.Cu" signal "TopMetal1")
  (6 "In2.Cu" signal "Metal5") (2 "B.Cu" signal "Metal4")
  (25 "Edge.Cuts" user) (5 "F.SilkS" user))
 (setup (pad_to_mask_clearance 0))
 (net 0 "") (net 1 "A") (net 2 "B")
'''
UUID = '(uuid "00000000-0000-4000-8000-0000000000%s")'


def pad(ref, x, net):
    return ('(footprint "p" (layer "F.Cu") (at %s 100) (property "Reference" '
            '"%s" (at 0 0) (layer "F.SilkS")) (pad "1" smd rect (at 0 0) '
            '(size 0.02 0.02) (layers "F.Cu") (net %s)))' % (x, ref, net))


def track(uuid, x1, x2, net, layer="F.Cu"):
    return ('(segment (start %s 100) (end %s 100) (width 0.01) (layer "%s") '
            '(net %d) %s)' % (x1, x2, layer, net, UUID % uuid))


def via(uuid, word, layers, net, extra=""):
    return ('(via %s (at 100.5 100) (size 0.012) (drill 0.008) (layers %s) %s '
            '(net %d) %s)' % (word, layers, extra, net, UUID % uuid))


PAD_A = pad("J1", 100, '1 "A"')
TRACK_A = track("01", 100, 100.5, 1)
TOP, INNER, THROUGH = '"F.Cu" "In1.Cu"', '"F.Cu" "In2.Cu"', '"F.Cu" "B.Cu"'
ZONE_B = ('(zone (net 2) (net_name "B") (layer "F.Cu") ' + UUID % "09"
          + ' (hatch edge 0.5) (connect_pads (clearance 0)) '
          '(min_thickness 0.01) (fill yes (thermal_gap 0.01) '
          '(thermal_bridge_width 0.01)) (polygon (pts %s)) '
          '(filled_polygon (layer "F.Cu") (pts %s)))'
          % (("(xy 100.2 99.9) (xy 100.4 99.9) (xy 100.4 100.1) "
              "(xy 100.2 100.1)",) * 2))


@pytest.fixture
def load(tmp_path):
    def load(*items):
        path = tmp_path / "board.kicad_pcb"
        path.write_text(HEAD + "\n".join(items) + "\n)\n", encoding="utf-8")
        board = pcbnew.LoadBoard(str(path))
        assert board is not None
        return board
    return load


def compare(board):
    return board_file.compare(board, just_loaded=True)


def refusal(board):
    with pytest.raises(board_file.BoardFileRefused) as caught:
        compare(board)
    return str(caught.value)


def test_a_zone_and_a_free_via_keep_their_nets(load):
    board = load(PAD_A, TRACK_A, ZONE_B,
                 via("02", "blind", TOP, 2, "(free yes)"))
    (zone,), (free,) = board.Zones(), [
        t for t in board.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]
    assert not zone.GetFilledPolysList(pcbnew.F_Cu).IsEmpty()
    assert (zone.GetNetname(), free.GetNetname()) == ("B", "B")
    assert compare(board) == board_file.Compared()


def test_any_other_via_takes_the_net_and_is_refused(load):
    text = refusal(load(PAD_A, TRACK_A, via("02", "blind", TOP, 2)))
    assert text.startswith("KiCad changed the net of the via at (100.5, 100) "
                           "mm: the board file says B, after loading it is A.")


def test_a_track_that_takes_the_net_is_refused(load):
    text = refusal(load(PAD_A, TRACK_A, track("03", 100.5, 101, 2)))
    assert text.startswith("KiCad changed the net of the track at (100.5, 100) "
                           "mm on F.Cu: the board file says B, after")


def test_a_via_not_marked_blind_is_refused(load):
    text = refusal(load(PAD_A, TRACK_A, via("02", "", INNER, 1)))
    assert text.startswith("The via of net A at (100.5, 100) mm lists the "
                           "layers F.Cu to In2.Cu in the board file, but")


def test_a_via_marked_blind_after_its_layers_is_refused(load):
    late = via("02", "", INNER, 1).replace("(net 1)", "blind (net 1)")
    board = load(PAD_A, TRACK_A, late)
    assert board_file.loaded_pieces(board)[-1].layers == ("F.Cu", "B.Cu")
    assert "not marked blind" in refusal(board)


@pytest.mark.parametrize("word, layers", [("blind", INNER), ("", THROUGH)])
def test_a_via_as_the_file_lists_it_passes(load, word, layers):
    assert compare(load(PAD_A, TRACK_A, via("02", word, layers, 1))) == (
        board_file.Compared())


def test_a_piece_without_a_net_passes_and_is_counted(load):
    found = compare(load(PAD_A, TRACK_A, track("03", 100.5, 101, 0)))
    assert [(p.kind, p.net) for p in found.net_given] == [("track", "A")]


def test_a_piece_without_a_net_between_two_nets_gets_none(load):
    """So the via check still sees metal without a net on both, and refuses."""
    board = load(PAD_A, TRACK_A, pad("J2", 101, '2 "B"'),
                 track("04", 100.5, 101, 2, "F.Cu"),
                 via("02", "blind", TOP, 0))
    assert [t.GetNetname() for t in board.GetTracks()
            if t.Type() == pcbnew.PCB_VIA_T] == [""]
    assert compare(board) == board_file.Compared()


def test_a_saved_board_no_longer_shows_the_fault(load, tmp_path):
    """The limit README states: saving writes the change into the file."""
    board = load(PAD_A, TRACK_A, via("02", "", INNER, 1))
    saved = str(tmp_path / "saved.kicad_pcb")
    pcbnew.SaveBoard(saved, board)
    assert compare(pcbnew.LoadBoard(saved)) == board_file.Compared()
