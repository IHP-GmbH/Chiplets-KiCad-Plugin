# SPDX-License-Identifier: GPL-3.0-or-later
"""The metal of the carrier's devices, held against the wires and the vias.

A terminal of a device has the net the design gives it. The rest of the
device's metal, its plates below a terminal included, belongs to no net, so no
wire, pad or via may touch it. A device's own cell says neither: its shapes
carry no net, and a wire on the wrong terminal looks like a connection.

Only for a design with a terminal on a net (net_names.read).
"""

from typing import Dict, List, NamedTuple, Optional

import klayout.db as db

try:
    from .via_landings import gap
except ImportError:  # run as a script beside its modules
    from via_landings import gap


class Piece(NamedTuple):
    """The metal of one device on one layer that has one net, or none."""

    device: str
    #: None for the metal beside the terminals.
    terminal: Optional[str]
    layer: str
    #: The net in the design; None for an open terminal.
    net: Optional[str]
    #: The net of the wires that may touch it, by the board's name; None when
    #: no wire may.
    board_net: Optional[str]
    metal: db.Region


def pieces(drawing, nets, metals, board_net_names) -> List[Piece]:
    """The metal of every device of ``drawing`` (carrier_record.Drawing).

    ``nets`` is net_names.Wired.nets, ``metals`` {layer name: (layer,
    datatype)}, ``board_net_names`` {net in the design: net on the board}. A
    net without wires has no board name, and then no wire is its own."""
    found = []
    for device, cell_name, turn in drawing.placed:
        cell = drawing.layout.cell(cell_name)
        for layer, pair in metals.items():
            index = drawing.layout.find_layer(*pair)
            if index is None:
                continue
            rest = db.Region(cell.begin_shapes_rec(index)).merged().transformed(turn)
            for terminal, (on, pin) in sorted(drawing.terminals[device].items()):
                if on != layer:
                    continue
                own = rest.interacting(pin)
                rest -= own
                net = nets.get(device, {}).get(terminal)
                found.append(Piece(device, terminal, layer, net,
                                   board_net_names.get(net) if net else None, own))
            if not rest.is_empty():
                found.append(Piece(device, None, layer, None, None, rest))
    return found


def _of(piece: Piece) -> str:
    if piece.terminal is None:
        return ("metal of the device %s on %s that belongs to no terminal"
                % (piece.device, piece.layer))
    on = "no net" if piece.net is None else "net " + piece.net
    if piece.board_net not in (None, piece.net):
        on += " (%s on the board)" % piece.board_net
    return ("the terminal %s of the device %s on %s, which is on %s"
            % (piece.terminal, piece.device, piece.layer, on))


def faults(found: List[Piece], landings, copper: Dict[Optional[str], db.Region],
           dbu: float, space: Optional[float]) -> List[str]:
    """What touches a device's metal and is not on its net, and which via is
    closer to it than the layer's minimum space; one sentence for each.

    ``landings`` are the vias (via_landings.Landing), ``copper`` the wires and
    pads of the layer per net, with None for metal whose net the export cannot tell."""
    said = []
    limit = 0 if space is None else int(round(space / dbu))
    for piece in found:
        reach = piece.metal.bbox().enlarged(limit + 1, limit + 1)

        def foreign(net, metal):
            return (net is None or net != piece.board_net) and metal.bbox().touches(reach)
        for net, region in sorted(copper.items(), key=lambda kv: kv[0] or ""):
            if not foreign(net, region):
                continue
            met = region & piece.metal.sized(1)
            if not met.is_empty():
                at = met.bbox().to_dtype(dbu).center()
                said.append("In the layout, the wire or pad %s touches %s, at (%.3f, %.3f) um. "
                            "Move it away, or correct the net in the design."
                            % ("without a net" if net is None else "of net " + net, _of(piece),
                               at.x, at.y))
        for landing in landings:
            metal = landing.metal.get(piece.layer)
            if metal is None or not foreign(landing.net, metal):
                continue
            distance = gap(metal, piece.metal, limit)
            if distance is None:
                continue
            what = ("touches %s." % _of(piece) if not distance else
                    "is %.3f um away from %s. The interposer PDK asks for at least %g um."
                    % (distance * dbu, _of(piece), space))
            box = metal.bbox()
            said.append("In the layout, the via of net %s at (%.3f, %.3f) um %s The via's metal on "
                        "%s is %.3f x %.3f um. Move the via away."
                        % (landing.net, landing.x_um, landing.y_um, what, piece.layer,
                           box.width() * dbu, box.height() * dbu))
    return said
