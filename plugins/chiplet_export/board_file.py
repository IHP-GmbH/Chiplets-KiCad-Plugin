# SPDX-License-Identifier: GPL-3.0-or-later
"""The board file, held against the board KiCad loaded from it.

Loading changes a board in two ways that no later step can see. A via that
lists some of the copper layers without the word blind, buried or micro
becomes a via through all of them. And a track or via that touches metal of
another net and reaches no pad of its own takes that net. Saving the board
writes both into the file, so only the file as it was tells.

Zones are left out: KiCad does not change their net on loading.

In KiCad 10 the layer stack is read from the file too
(writers/board_stackup.py).

Only loaded_pieces needs pcbnew.
"""

import os
import re
from decimal import Decimal, InvalidOperation
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

LAST_LINE = "Refusing to export: no layout, sidecar or .chiplet was written."

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+', re.DOTALL)
#: KiCad skips a line that starts with #.
_COMMENT = re.compile(r"^[ \t]*#.*$", re.MULTILINE)
#: The escapes KiCad writes.
_ESCAPES = {"n": "\n", "r": "\r", '"': '"', "\\": "\\"}
#: Each kind of item: what a message calls it, and which entry places it.
_KINDS = {"segment": ("track", "start"), "arc": ("track", "start"),
          "via": ("via", "at")}
_MARKS = {"blind", "buried", "micro"}
#: What is read of a sheet in the layer stack; a thickness in nm.
_SHEET_VALUES = {"thickness": lambda mm: round(float(mm) * 1e6),
                 "epsilon_r": float, "material": str}
#: Older files write a net name with a bar over it in another way than KiCad
#: holds it, so their names cannot be compared.
_OLDEST_VERSION = 20210606
#: From here on KiCad writes the name of a net, before that its number in the
#: file's list of nets.
_NETS_BY_NAME_VERSION = 20251028


class BoardFileRefused(Exception):
    """The loaded board is not what the board file says, or the file cannot
    give what this KiCad does not."""


class BoardFileUnread(Exception):
    """The board file cannot be read here, so nothing can be compared."""


class Piece(NamedTuple):
    """One track, arc or via."""

    kind: str
    uuid: str
    #: Its net's name, "" when it has none.
    net: str
    #: In nm, as KiCad holds it: where a track starts, a via's centre.
    at: Tuple[int, int]
    #: A track's layer; a via's top and bottom layer. By KiCad's own names
    #: (In2.Cu), as the file has them.
    layers: Tuple[str, ...]
    #: Whether KiCad takes the via for a blind, buried or micro one before it
    #: reads its layers.
    marked: bool = False


class BoardFile(NamedTuple):
    #: The copper layers, top to bottom.
    copper: Tuple[str, ...]
    pieces: Tuple[Piece, ...]


class Compared(NamedTuple):
    """What a comparison that refused nothing covered."""

    #: Why the board was not compared: "no_board_file" or
    #: "board_file_not_read". None when it was.
    reason: Optional[str] = None
    #: Pieces without a net in the file, which have one now.
    net_given: Tuple[Piece, ...] = ()
    #: How many loaded pieces have no partner in the file, or several.
    not_compared: int = 0
    #: What the run log says about it, if anything.
    warning: str = ""

    def report(self) -> dict:
        """Its part of the via check report, for the worker that writes it."""
        not_judged = []
        if self.net_given:
            x, y = self.net_given[0].at
            # The layout's frame, whose y points up.
            not_judged.append({
                "reason": "net_given_on_loading", "count": len(self.net_given),
                "first": {"x_um": round(x / 1e3, 6),
                          "y_um": round(-y / 1e3, 6)}})
        return {"board_file": {"compared": self.reason is None,
                               "reason": self.reason,
                               "pieces_not_compared": (
                                   self.not_compared if self.reason is None
                                   else None)},
                "not_judged": not_judged}


NO_BOARD_FILE = Compared("no_board_file")


def _unescaped(match) -> str:
    if match.group(1) not in _ESCAPES:
        raise BoardFileUnread("it writes a name in codes")
    return _ESCAPES[match.group(1)]


def _items(text: str) -> Iterable[list]:
    """The lists directly inside (kicad_pcb ...), nested lists included."""
    stack: List[list] = []
    closed = False
    for match in _TOKEN.finditer(_COMMENT.sub("", text)):
        token = match.group()
        if closed or (not stack and token != "("):
            raise BoardFileUnread("it is not one KiCad board")
        if token == "(":
            stack.append([])
        elif token == ")":
            done = stack.pop()
            if len(stack) == 1:
                yield done
            elif stack:
                stack[-1].append(done)
            else:
                closed = True
                if done[:1] != ["kicad_pcb"]:
                    raise BoardFileUnread("it is not a KiCad board")
        elif token[0] == '"':
            stack[-1].append(re.sub(r"\\(.)", _unescaped, token[1:-1]))
        else:
            stack[-1].append(token)
    if not closed:
        raise BoardFileUnread("it ends too early")


def _field(item: list, name: str) -> list:
    for entry in item:
        if isinstance(entry, list) and entry[:1] == [name]:
            return entry[1:]
    return []


def _copper_order(name: str) -> Tuple[int, int]:
    if name in ("F.Cu", "B.Cu"):
        return (0 if name == "F.Cu" else 2), 0
    return 1, int(name[2:-3])


def _net(item: list, nets: Dict[str, str], by_name: bool) -> str:
    stated = _field(item, "net")
    if not stated:
        return ""
    if len(stated) > 1:
        return stated[1]
    if stated[0] in nets:
        return nets[stated[0]]
    if by_name:
        return stated[0]
    raise BoardFileUnread(
        "it names a net %s that it does not list" % stated[0])


def _marked(item: list) -> bool:
    """A mark after the layers comes too late: KiCad has already taken the via
    for a through one."""
    for entry in item:
        if isinstance(entry, str) and entry in _MARKS:
            return True
        if entry[:1] == ["layers"]:
            break
    return False


def read(path) -> BoardFile:
    """The copper layers and the tracks, arcs and vias of a .kicad_pcb.

    BoardFileUnread for anything it does not understand, an unknown net
    number included: that must not pass for a piece without a net.
    """
    version, copper, nets, found = 0, [], {"0": ""}, []
    try:
        with open(path, encoding="utf-8") as stream:
            for item in _items(stream.read()):
                if item[:1] == ["version"]:
                    version = int(item[1])
                elif item[:1] == ["layers"]:
                    copper = [entry[1] for entry in item[1:]
                              if re.fullmatch(r"(F|B|In\d+)\.Cu", entry[1])]
                elif item[:1] == ["net"]:
                    nets[item[1]] = item[2]
                elif item and item[0] in _KINDS:
                    found.append(item)
        if version < _OLDEST_VERSION:
            raise BoardFileUnread("its version is %d" % version)
        if not copper:
            raise BoardFileUnread("it lists no copper layers")
        pieces = []
        for item in found:
            kind, place = _KINDS[item[0]]
            x, y = (int((Decimal(value) * 1000000).to_integral_value())
                    for value in _field(item, place)[:2])
            # A track that opens the solder mask lists that layer too.
            layers = tuple(
                layer for layer in _field(item, "layers") or
                _field(item, "layer") if layer in copper)
            if kind == "via" and len(layers) != 2:
                raise BoardFileUnread("a via lacks a layer")
            if not layers:
                continue  # KiCad drops a track that is on no copper layer.
            uuid = _field(item, "uuid") or _field(item, "tstamp") or [""]
            pieces.append(Piece(
                kind, uuid[0].lower(),
                _net(item, nets, version >= _NETS_BY_NAME_VERSION), (x, y),
                layers, _marked(item)))
    except (OSError, ValueError, IndexError, TypeError, AttributeError,
            InvalidOperation) as exc:
        raise BoardFileUnread(str(exc)) from exc
    return BoardFile(tuple(sorted(copper, key=_copper_order)), tuple(pieces))


def stackup_file(board) -> str:
    """The file the layer stack of a ``pcbnew.BOARD`` has to be read from, ""
    when KiCad gives the stack itself. KiCad 10 hands Python an object without
    methods."""
    if hasattr(board.GetDesignSettings().GetStackupDescriptor(), "GetList"):
        return ""
    path = board.GetFileName() or ""
    if not os.path.isfile(path):
        raise BoardFileRefused(
            "This KiCad gives the layer stack only in the board file, and "
            "this board has not been saved yet. Save it and export again.\n"
            + LAST_LINE)
    return path


def read_stackup(path) -> List[Tuple[str, List[dict]]]:
    """The layers of the physical stackup in a .kicad_pcb, top to bottom: each
    one's name, and for each of its sheets the values the file states, by the
    names it has for them. Empty when the file has no stackup."""
    try:
        with open(path, encoding="utf-8") as stream:
            for item in _items(stream.read()):
                if item[:1] == ["setup"]:
                    return [(entry[1], _sheets(entry[2:]))
                            for entry in _field(item, "stackup")
                            if entry[:1] == ["layer"]]
    except (BoardFileUnread, OSError, ValueError, IndexError, TypeError,
            OverflowError) as exc:
        raise BoardFileRefused(
            "The layer stack in the board file cannot be read: %s\n%s"
            % (exc, LAST_LINE)) from exc
    return []


def _sheets(entries) -> List[dict]:
    sheets = [{}]
    for entry in entries:
        if entry == "addsublayer":
            sheets.append({})
        elif entry[0] in _SHEET_VALUES:
            sheets[-1][entry[0]] = _SHEET_VALUES[entry[0]](entry[1])
    return sheets


def loaded_pieces(board) -> List[Piece]:
    """The tracks, arcs and vias of a ``pcbnew.BOARD``."""
    import pcbnew
    pieces = []
    for track in board.GetTracks():
        via = track.Type() == pcbnew.PCB_VIA_T
        item = track.Cast()
        at = item.GetPosition() if via else item.GetStart()
        layers = ((item.TopLayer(), item.BottomLayer()) if via
                  else (item.GetLayer(),))
        pieces.append(Piece(
            "via" if via else "track", item.m_Uuid.AsString().lower(),
            item.GetNetname(), (at.x, at.y),
            tuple(board.GetStandardLayerName(layer) for layer in layers)))
    return pieces


def _at(piece: Piece) -> str:
    return "(%s) mm" % ", ".join(
        ("%.6f" % (value / 1e6)).rstrip("0").rstrip(".") for value in piece.at)


def _name(piece: Piece) -> str:
    return "%s at %s%s" % (
        piece.kind, _at(piece),
        "" if piece.kind == "via" else " on " + piece.layers[0])


def _too_deep(piece: Piece, copper: Tuple[str, ...]) -> str:
    top, bottom = sorted(piece.layers, key=copper.index)
    first, last = copper[0], copper[-1]
    return (
        "The via of net %s at %s lists the layers %s to %s in the board file, "
        "but it is not marked blind, so KiCad treats it as a via through all "
        "copper layers. The layout would get metal and cuts down to %s. In the "
        "board file, write (via blind ...) if the via should end at %s, or "
        "list %s and %s if it should go through. Do this before you save the "
        "board in KiCad: saving turns it into a through via without a warning."
        % (piece.net or "(none)", _at(piece), top, bottom, last, bottom,
           first, last))


_NET_CHANGED = (
    "KiCad changed the net of the {piece}: the board file says {was}, after "
    "loading it is {now}. KiCad joined them because they touch and this piece "
    "of {was} reaches no pad of its own net. In the layout it would be part of "
    "{now}. Move it away from {now}, or delete it if it is left over. If it "
    "should belong to {now}, give it that net in the board file. Do this "
    "before you save the board in KiCad: saving writes the new net into the "
    "file, and after that the export cannot find the fault.")
_NET_DIFFERS = (
    "The net of the {piece} is {now} in the open board and {was} in the board "
    "file. If you changed it yourself, save the board and export again. If you "
    "did not change it, do not save: KiCad joined them while it opened the "
    "board, because they touch and this piece of {was} reaches no pad of its "
    "own net. Close the board without saving, and in the board file move the "
    "piece away from {now}, delete it, or give it the net {now}.")

_NETS_CHANGED = ("KiCad changed the net of %d pieces of metal while it loaded "
                 "the board. The first one:")
_NETS_DIFFER = ("The nets of %d pieces of metal differ between the open board "
                "and the board file. The first one:")


def _refuse(faults: List[str], several: str) -> None:
    if faults:
        lines = [several % len(faults)] if len(faults) > 1 else []
        raise BoardFileRefused("\n".join(lines + [faults[0], LAST_LINE]))


def check(stated: BoardFile, loaded: Iterable[Piece], *,
          just_loaded: bool) -> Compared:
    """Refuse (BoardFileRefused) a via drawn deeper than the file lists it,
    then a piece whose net loading changed.

    Pieces are paired by their id. ``just_loaded`` says that nobody can have
    edited the board since it was read: then the file alone tells how KiCad
    took a via, while in an open window the via may be corrected already.
    """
    by_id: Dict[str, List[Piece]] = {}
    for piece in stated.pieces:
        by_id.setdefault(piece.uuid, []).append(piece)
    pairs, not_compared = [], 0
    for now in loaded:
        found = by_id.get(now.uuid, []) if now.uuid else []
        if len(found) == 1:
            pairs.append((found[0], now))
        else:
            not_compared += 1

    ends = {stated.copper[0], stated.copper[-1]}
    through = (stated.pieces if just_loaded
               else [was for was, now in pairs if set(now.layers) == ends])
    _refuse([_too_deep(piece, stated.copper) for piece in through
             if piece.kind == "via" and not piece.marked
             and set(piece.layers) != ends],
            "%d vias have this fault. The first one:")

    # KiCad never takes a net away: a piece without one now was edited.
    differ = [(was, now) for was, now in pairs if now.net not in ("", was.net)]
    text, several = ((_NET_CHANGED, _NETS_CHANGED) if just_loaded
                     else (_NET_DIFFERS, _NETS_DIFFER))
    _refuse([text.format(piece=_name(was), was=was.net, now=now.net)
             for was, now in differ if was.net], several)
    return Compared(net_given=tuple(now for was, now in differ),
                    not_compared=not_compared)


def compare(board, *, just_loaded: bool) -> Compared:
    """``check`` for a ``pcbnew.BOARD`` and the file it says it is from."""
    path = board.GetFileName() or ""
    if not os.path.isfile(path):
        return NO_BOARD_FILE
    try:
        stated = read(path)
    except BoardFileUnread:
        return Compared("board_file_not_read", warning=(
            "Warning: the export could not read the board file %s, so it did "
            "not check the depth of the vias or whether KiCad changed a net "
            "while loading." % path))
    found = check(stated, loaded_pieces(board), just_loaded=just_loaded)
    if just_loaded and found.not_compared:
        one = found.not_compared == 1
        found = found._replace(warning=(
            "Warning: %d %s of metal %s not found in the board file %s, so the "
            "export did not check whether KiCad changed %s while loading."
            % (found.not_compared, "piece" if one else "pieces",
               "was" if one else "were", path,
               "its net" if one else "their nets")))
    return found
