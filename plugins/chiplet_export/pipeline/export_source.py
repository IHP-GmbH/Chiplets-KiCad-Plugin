# SPDX-License-Identifier: GPL-3.0-or-later
"""Where an export's inputs come from.

run_export composes the same way whatever it composes from; what differs is
where the stem, the pre-worker intermediates and the preflights come from. A
source supplies exactly those. BoardSource reads them from a KiCad board, as
the export always has; routed.source.RoutedSource reads them from the routed
documents.

Every reader is looked up when it is called, through sys.modules, as the
from-imports in run_export used to: callers and tests replace the writer
functions on their modules, or the modules themselves in sys.modules, and the
export must see the replacement. (``from ..writers import chiplet_writer`` would
read the package attribute instead, which a sys.modules swap does not change.) Nothing here imports pcbnew;
the readers do that themselves, when a board is read.
"""

import importlib
import json
from pathlib import Path

from .. import carrier_names
from ..board_file import NO_BOARD_FILE


class SourceRefused(Exception):
    """A source's inputs cannot be exported; nothing is written."""


class ExportSource:
    """What every source supplies besides its readers (see BoardSource)."""

    #: True when the worker composes from a .hyp the source writes (and the
    #: export publishes); False when it composes from ``routed_geometry``.
    writes_hyp = True
    #: The routed-geometry document the worker reads instead of a .hyp.
    routed_geometry = ""
    #: What the run log says the intermediates were read from.
    origin = "board"
    field_origin = "board fields"
    #: What holding the board against its file found (board_file.py).
    file_check = NO_BOARD_FILE
    #: What the log says about where the layer stack comes from, "" for nothing.
    stackup_note = ""
    #: What the log says about an adapter the board and the package state
    #: differently, "" for nothing.
    adapter_note = ""

    def preflight(self, interconnect_manifest, *, worker_python, on_warn=None,
                  cancel_event=None):
        """Refuse inputs the export cannot use, before any output exists.
        ``worker_python()`` gives the worker interpreter, for a source whose
        readers run there (a board's do not); ``cancel_event`` cancels them."""

    def load_readers(self):
        """Import what the readers need; a failure here comes before any
        output exists."""

    def describe(self):
        """A line for the run log about where the inputs come from, or None."""
        return None

    def write_board_check_json(self, path):
        """``file_check`` for the worker, which writes the via check report."""
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(self.file_check.report(), stream)


class BoardSource(ExportSource):
    """The export's inputs, read from a KiCad board (``pcbnew.BOARD``).

    ``just_loaded`` says that the board was read from its file for this export,
    so nobody can have edited it since.
    """

    def __init__(self, board, *, just_loaded=False):
        self.board = board
        self.just_loaded = just_loaded

    @property
    def discovery_board(self):
        """The board the discovery chain may read project text variables from."""
        return self.board

    def name(self):
        """The stem every output is named by: the board file's, else "board"."""
        board_file = ""
        try:
            board_file = self.board.GetFileName() or ""
        except Exception:
            pass
        return Path(board_file).stem or "board"

    def load_readers(self):
        """Import the board readers; both writer modules import pcbnew."""
        _module("writers.chiplet_writer")
        _module("writers.hyperlynx_writer")

    # Preflights, before any output exists.

    def preflight(self, interconnect_manifest, *, worker_python, on_warn=None,
                  cancel_event=None):
        """Refuse (BoardFileRefused) a board KiCad changed on loading it, and
        one whose layer stack neither KiCad nor its file gives."""
        board_file = _module("board_file")
        self.file_check = board_file.compare(
            self.board, just_loaded=self.just_loaded)
        path = board_file.stackup_file(self.board)
        if path:
            board_file.read_stackup(path)
            self.stackup_note = (
                "KiCad 10: the layer stack was read from the saved board file "
                "%s. If you changed the stack since, save the board and export "
                "again." % Path(path).name)

    def validate_pad_domains(self, methods, *, load_layer_map, load_package):
        return _module("pad_domains").validate_board_pad_domains(
            self.board, methods, load_layer_map=load_layer_map,
            load_package=load_package)

    def preflight_die_outline_layers(self, declared):
        return _module("die_outline").preflight_die_outline_layers(
            self.board, declared)

    def preflight_carriers(self, export_report):
        return _chiplet_writer().preflight_carriers(self.board, export_report)

    def preflight_adapters(self, interconnect_manifest, *, package, env):
        """Refuse (ValueError), before any output exists, an adapter in the
        board's text variables that the .chiplet writer would refuse, and a
        layer sheet of another interposer than ``package``, in the board or in
        the environment ``env`` (None: this process's). Returns the interposer adapter the .chiplet
        will name."""
        _interconnect, interposer = _chiplet_writer().read_adapters(
            self.board, interconnect_manifest, package)
        self.adapter_note = carrier_names.adapter_note(interposer, package)
        carrier_names.check_layer_sheet(
            package, _chiplet_writer().read_layer_sheet(self.board), env)
        return interposer

    # The intermediates the worker reads.

    def write_hyperlynx(self, path):
        return _module("writers.hyperlynx_writer").write_hyperlynx(self.board, path)

    def write_chiplet(self, path, *, interconnect_manifest, export_report,
                      die_methods, package):
        return _chiplet_writer().write_chiplet(
            self.board, path,
            interconnect_manifest=interconnect_manifest,
            export_report=export_report, die_methods=die_methods,
            package=package)

    def write_io_pads_json(self, path, *, export_report):
        return _chiplet_writer().write_io_pads_json(
            self.board, path, export_report=export_report)

    def write_nofill_regions_json(self, path, *, unusable, layer_unread):
        return _chiplet_writer().write_nofill_regions_json(
            self.board, path, unusable=unusable, layer_unread=layer_unread)

    def write_cmim_devices_json(self, path, *, skipped):
        return _chiplet_writer().write_cmim_devices_json(
            self.board, path, skipped=skipped)

    def write_die_pin_lists(self, pins_dir):
        return _chiplet_writer().write_die_pin_lists(self.board, pins_dir)

    def read_die_connections(self):
        return _chiplet_writer().read_die_connections(self.board)

    def read_die_thicknesses(self):
        return _chiplet_writer().read_die_thicknesses(self.board)

    def list_flip_chip_refs(self):
        return _chiplet_writer().list_flip_chip_refs(self.board)

    def list_die_refs(self):
        return _chiplet_writer().list_die_refs(self.board)

    def body_thickness_um(self):
        """The interposer body thickness the board's stackup states, in um."""
        body_iu = self.board.GetDesignSettings().GetBoardThickness()
        return _chiplet_writer()._iu_to_um(body_iu)


def export_source(source_or_board):
    """``source_or_board`` as a source: a board is wrapped in a BoardSource."""
    if isinstance(source_or_board, ExportSource):
        return source_or_board
    return BoardSource(source_or_board)


def _module(name):
    """``chiplet_export.<name>``, as sys.modules holds it now."""
    return importlib.import_module("..%s" % name, __package__)


def _chiplet_writer():
    return _module("writers.chiplet_writer")
