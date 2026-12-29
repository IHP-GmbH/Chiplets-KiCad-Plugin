# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless chiplet export (first-class CLI over the plugin pipeline).

Exposes ``pipeline.orchestrator.run_export`` as a stable command-line tool so
the flow can be driven without pcbnew's GUI: a KiCad board goes in, the full
output tree (canonical ``.chiplet`` + driving ``.hyp`` + interposer/complete
GDS) plus the ADK assembly DRC come out. The Chiplets Project Manager's export
stage drives it, and it is the intended entry point for an adk-tools
``chiplet-export`` wrapper.

Sequence mirrors the dialog's Run button (write Hyperlynx + intermediate
.chiplet, run hyp_to_gds.py, run the assembly DRC over the complete GDS). The
DRC report lands at ``<output-dir>/reports/<board>_assembly_drc.lyrdb``; the
complete GDS at ``<output-dir>/layout/<board>_complete.gds``.

Exit codes (``pipeline/export_exit.py``, this tool's own table): 0 when the
files were written and the assembly DRC PASSED; 1 when nothing trustworthy was
written; 2 when the board is missing or unreadable, or on a usage error; 3 when
the files were written but the assembly DRC did not pass (FAILED, REFUSED or
NOT RUN). ``--allow-drc-fail`` turns 3 into 0 and says so on the last line;
``--require-drc`` is accepted and changes nothing, the DRC is required by
default. The two flags are mutually exclusive.

Headless: an export from the board must run under a Python that can ``import
pcbnew`` (the KiCad fork's interpreter); the worker python for hyp_to_gds.py is
resolved separately via the pipeline discovery chain. ``--help``,
``--package-keys`` and usage errors need no KiCad: pcbnew is imported once the
arguments are parsed.

With ``--routed-geometry`` the export composes from the routed-geometry
document instead, with ``--name`` naming the outputs, ``--io-pads`` the routed
io_pads manifest and ``--system-chiplet`` the .chiplet the document binds. The
board must still exist, but is not opened: pcbnew is never imported, and no
.hyp is written.

The full reference (flags, inputs, environment, outputs, exit codes,
examples) is CLI.md next to this file.
"""

import argparse
import json
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent
EXPORT_REPORT_FLAG = "--export-report"
ROUTED_FLAG = "--routed-geometry"
if str(PLUGIN_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT.parent))

from chiplet_export.pipeline.export_source import BoardSource  # noqa: E402
from chiplet_export.pipeline.orchestrator import (  # noqa: E402
    ExportOptions, run_export, describe_assembly_drc,
)
from chiplet_export.pipeline.export_exit import (  # noqa: E402
    EXIT_BOARD, EXIT_TABLE_HELP, export_exit,
)
from chiplet_export.carrier_entries import FINALIZER  # noqa: E402
from chiplet_export.layer_map import PACKAGE_KEYS  # noqa: E402


#: The full CLI reference; the epilog names it.
REFERENCE = PLUGIN_ROOT / "CLI.md"


class _PackageKeys(argparse.Action):
    """Answers before a board is asked for: a flow reads this to know whether it may run
    a package of a newer version with this export."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(json.dumps({"obeys": list(PACKAGE_KEYS)}))
        parser.exit(0)


def _build_parser():
    parser = argparse.ArgumentParser(
        prog=FINALIZER,
        description="Export a chiplet assembly headless (board -> .chiplet + "
                    ".hyp + GDS + assembly DRC).",
        epilog="%s\n\nreference: %s" % (EXIT_TABLE_HELP, REFERENCE),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--package-keys", action=_PackageKeys, nargs=0,
        help="print, as JSON, the keys of an interposer package this version obeys, and exit")
    parser.add_argument(
        "--board", required=True,
        help="Path to the assembly .kicad_pcb to export. With "
             "--routed-geometry it must exist, but is not opened.",
    )
    parser.add_argument(
        ROUTED_FLAG, default="",
        help="Compose from this routed-geometry document instead of the "
             "board. Needs --name, --io-pads and --system-chiplet.",
    )
    parser.add_argument(
        "--name", default="",
        help="With --routed-geometry: the stem every output is named by "
             "(the board file's stem on the board path).",
    )
    parser.add_argument(
        "--io-pads", default="",
        help="With --routed-geometry: the routed io_pads manifest, in the "
             "interposer GDS frame.",
    )
    parser.add_argument(
        "--output-dir", required=True,
        help="Directory for the export outputs (created if absent). GDS goes "
             "under layout/, the DRC report under reports/.",
    )
    drc = parser.add_mutually_exclusive_group()
    drc.add_argument(
        "--require-drc", action="store_true",
        help="Accepted for older callers; changes nothing. The assembly DRC "
             "is required by default: exit 3 unless it PASSED.",
    )
    drc.add_argument(
        "--allow-drc-fail", action="store_true",
        help="Exit 0 when the files were written even if the assembly DRC "
             "FAILED, was REFUSED or did NOT RUN; the last line says which.",
    )
    parser.add_argument(
        "--interposer-adapter", default=None,
        help="The interposer adapter the assembly DRC runs with. Without it, "
             "the one this export writes in the .chiplet. Required, not empty, "
             "with --routed-geometry. Another than the interposer package "
             "states is refused; only a 1.x package of IntM4TM2 lets this "
             "option name another.",
    )
    parser.add_argument(
        "--interconnect-adapter", default=None,
        help="Interconnect adapter override. Empty = read interconnect.adapter "
             "from the .chiplet (absent there = no interconnect axis). Required "
             "with --routed-geometry, empty for none.",
    )
    parser.add_argument(
        "--assembly-rules", default="", metavar="FILE",
        help="The file with the smallest distance between dies and the smallest "
             "die area, when the interposer states its own. Not needed when the "
             "interposer package names it. Without either, the ADK's file is "
             "used.",
    )
    parser.add_argument(
        "--connection", default="",
        help="Connection stack (e.g. cupillar_opt1/2/3) for every die whose "
             "CONNECTION field is empty; a flip-chip die with neither is "
             "refused. A cupillar stack "
             "or a solder bump auto-generates its landings from the die pads. "
             "A method whose "
             "landing the worker cannot draw (connection_methods.py) is "
             "refused before the export stages anything.",
    )
    parser.add_argument(
        "--insert-metal-fill", action="store_true",
        help="Stamp metal density fill on the interposer GDS via the "
             "interposer PDK engine. Needs the PDK fill work and the klayout "
             "binary; off by default.",
    )
    parser.add_argument(
        "--fill-mode", choices=("single-pass", "closure"), default="single-pass",
        help="single-pass (fast, all four metals) or closure (M4/M5 "
             "density-feedback, deck-verified). Ignored without "
             "--insert-metal-fill.",
    )
    parser.add_argument(
        "--seal-ring", action="store_true",
        help="Draw the interposer PDK seal ring on the board outline (one "
             "axis-aligned rectangle). Refused, with nothing written, when the "
             "outline cannot take it or drawn geometry crowds it; off by "
             "default.",
    )
    parser.add_argument(
        "--system-chiplet", default="",
        help="The System .chiplet the assembly was built from. Each "
             "component's technology, and the technologies block, are taken "
             "from it by component id; the export is refused, with nothing "
             "written, when one has no match there. Empty = as the board "
             "gives them.",
    )
    parser.add_argument(
        "--nofill-regions", default="",
        help="Sidecar JSON of no-fill keep-outs. Empty = auto-extract from the "
             "board's NoMetFiller / <metal>.nofill layers.",
    )
    parser.add_argument(
        EXPORT_REPORT_FLAG, default="",
        help="The report interposer-pnr export wrote with the board. "
             "Required when a carrier pad export drew (from chiplet_carrier, "
             "or carrying IO_PAD_ID) links a sheet symbol, as on a board "
             "drawn against a sheet or a draft updated from its draft sheet: "
             "the io_pad nets take the planner's names from it. Never "
             "guessed.",
    )
    parser.add_argument(
        "--die-layouts", default="",
        help="Sidecar JSON naming, per die, its full layout and the "
             "contract's top_cell and bbox_um. The .chiplet then names that "
             "die's full layout; the complete GDS keeps the abstract its "
             "GDS_FILE gives. Refused, with nothing written, when either "
             "file does not match the contract. Empty = each die's layout is "
             "its GDS_FILE.",
    )
    parser.add_argument(
        "--carrier-devices", default="", metavar="RECORD",
        help="the record of packaging-flow device-geometry for the carrier "
             "devices of the .chiplet; needs --carrier-cells",
    )
    parser.add_argument(
        "--carrier-cells", default="", metavar="GDS",
        help="the cells that device-geometry wrote with --cells-out; they are "
             "placed as they are",
    )
    parser.add_argument(
        "--bumps", default="", metavar="FILE",
        help="the bumps file of the run, which the routed geometry binds; "
             "needed when a carrier device has a terminal on a net",
    )
    return parser


def _check_routed_args(parser, args):
    """The routed flags come together, and only with --routed-geometry."""
    if bool(args.carrier_devices) != bool(args.carrier_cells):
        parser.error("--carrier-devices and --carrier-cells are given together "
                     "or not at all")
    if not args.routed_geometry:
        stray = [flag for flag, value in (
            ("--name", args.name), ("--io-pads", args.io_pads),
            ("--carrier-devices", args.carrier_devices),
            ("--carrier-cells", args.carrier_cells),
            ("--bumps", args.bumps)) if value]
        if stray:
            parser.error("%s only with %s" % (" and ".join(stray), ROUTED_FLAG))
        return
    missing = [flag for flag, value in (("--name", args.name),
                                        ("--io-pads", args.io_pads),
                                        ("--system-chiplet", args.system_chiplet))
               if not value]
    if missing:
        parser.error("%s needs %s" % (ROUTED_FLAG, ", ".join(missing)))
    from chiplet_export.routed.source import output_stem_problem
    problem = output_stem_problem(args.name)
    if problem:
        parser.error(problem)


def _missing(label, path):
    """Exit EXIT_BOARD naming a missing input, or None when it exists."""
    if Path(path).is_file():
        return None
    sys.stderr.write(
        "chiplet-export: %s not found: %s\n"
        "  resolved from the current directory %s\n" % (label, path, Path.cwd()))
    return EXIT_BOARD


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    _check_routed_args(parser, args)
    if args.routed_geometry:
        return _main_routed(args)
    # Here, not at the top: --help and a usage error need no KiCad.
    import pcbnew

    # Read the board before creating anything. A board that cannot be read used
    # to leave an output tree and a log directory behind, which reads like a run
    # that started.
    board_path = Path(args.board)
    if not board_path.is_file():
        sys.stderr.write(
            "chiplet-export: board not found: %s\n"
            "  resolved from the current directory %s\n"
            "  Pass an absolute path, or run from the directory the relative "
            "one is written against.\n" % (args.board, Path.cwd()))
        return EXIT_BOARD
    if args.system_chiplet and not Path(args.system_chiplet).is_file():
        sys.stderr.write(
            "chiplet-export: System .chiplet not found: %s\n"
            "  resolved from the current directory %s\n"
            % (args.system_chiplet, Path.cwd()))
        return EXIT_BOARD
    if args.die_layouts and not Path(args.die_layouts).is_file():
        sys.stderr.write(
            "chiplet-export: die layouts sidecar not found: %s\n"
            "  resolved from the current directory %s\n"
            % (args.die_layouts, Path.cwd()))
        return EXIT_BOARD
    if args.export_report and not Path(args.export_report).is_file():
        sys.stderr.write("chiplet-export: export report not found: %s\n" % args.export_report)
        return EXIT_BOARD

    # Not created here: run_export creates it once its preflights pass, so a
    # refused board (carrier pad domains, die outline layers) leaves nothing
    # behind.
    output_dir = str(Path(args.output_dir).absolute())

    print("chiplet-export: %s -> %s" % (args.board, output_dir))
    print("  plugin_dir:  %s" % PLUGIN_ROOT)

    board = pcbnew.LoadBoard(args.board)
    # LoadBoard returns None rather than raising. Unchecked, that None travelled
    # into the Hyperlynx writer and surfaced twelve frames later as
    # "'NoneType' object has no attribute 'GetFileName'", which names neither
    # the board nor the reason.
    if board is None:
        sys.stderr.write(
            "chiplet-export: KiCad could not read the board: %s\n"
            "  The file exists but pcbnew returned no board. It may be from an "
            "incompatible KiCad version, or corrupt.\n" % board_path)
        return EXIT_BOARD
    return _export(BoardSource(board, just_loaded=True), args, output_dir)


def _main_routed(args):
    """The routed path: no pcbnew, no .hyp; the board is checked, not opened."""
    for label, path in (("board", args.board),
                        ("routed-geometry document", args.routed_geometry),
                        ("routed io_pads manifest", args.io_pads),
                        ("System .chiplet", args.system_chiplet)):
        code = _missing(label, path)
        if code is not None:
            return code
    for label, path in (("die layouts sidecar", args.die_layouts),
                        ("export report", args.export_report),
                        ("carrier devices record", args.carrier_devices),
                        ("carrier cells file", args.carrier_cells),
                        ("bumps file", args.bumps)):
        if path:
            code = _missing(label, path)
            if code is not None:
                return code
    from chiplet_export.routed.source import RoutedSource
    source = RoutedSource(args.routed_geometry, args.system_chiplet, args.io_pads,
                          name=args.name,
                          interposer_adapter=args.interposer_adapter,
                          interconnect_adapter=args.interconnect_adapter)
    output_dir = str(Path(args.output_dir).absolute())
    print("chiplet-export: %s -> %s" % (args.board, output_dir))
    print("  plugin_dir:  %s" % PLUGIN_ROOT)
    return _export(source, args, output_dir)


def _export(source, args, output_dir):
    options = ExportOptions(
        output_dir=output_dir,
        emit_chiplet=True,
        # The interposer GDS is always produced (hyp_to_gds writes it
        # unconditionally and the .chiplet's layout: references it); it is no
        # longer an ExportOptions toggle. result.interposer_gds_path below
        # still carries its path.
        emit_complete_gds=True,
        top_cell="INTERPOSER",
        emit_assembly_drc=True,
        connection_type=args.connection,
        interposer_adapter=args.interposer_adapter or "",
        interconnect_adapter=args.interconnect_adapter or "",
        assembly_rules=(str(Path(args.assembly_rules).absolute())
                        if args.assembly_rules else ""),
        insert_metal_fill=args.insert_metal_fill,
        fill_mode=args.fill_mode,
        seal_ring=args.seal_ring,
        nofill_regions_json=(str(Path(args.nofill_regions).absolute())
                             if args.nofill_regions else ""),
        system_chiplet=(str(Path(args.system_chiplet).absolute())
                        if args.system_chiplet else ""),
        export_report=(str(Path(args.export_report).absolute())
                       if args.export_report else ""),
        die_layouts_json=(str(Path(args.die_layouts).absolute())
                          if args.die_layouts else ""),
        carrier_devices_json=(str(Path(args.carrier_devices).absolute())
                              if args.carrier_devices else ""),
        carrier_cells_gds=(str(Path(args.carrier_cells).absolute())
                           if args.carrier_cells else ""),
        bumps_json=str(Path(args.bumps).absolute()) if args.bumps else "",
    )

    def on_log(line):
        line = line.rstrip("\n")
        if line:
            print("  | %s" % line)

    result = run_export(source, options, str(PLUGIN_ROOT), on_log=on_log)

    print()
    print("exit_code:           %d" % result.exit_code)
    print("cancelled:           %s" % result.cancelled)
    if result.error:
        error = result.error
        if result.error_input == "export_report":
            error += "; the export report is the file given with " + EXPORT_REPORT_FLAG
        print("error:               %s" % error)
    print("hyp_path:            %s" % result.hyp_path)
    print("chiplet_path:        %s" % result.chiplet_path)
    print("interposer_gds_path: %s" % result.interposer_gds_path)
    print("complete_gds_path:   %s" % result.complete_gds_path)
    if result.fill_density_report_path:
        print("fill_density_report: %s" % result.fill_density_report_path)
    if result.fill_coverage_path:
        print("fill_coverage_path:  %s" % result.fill_coverage_path)
    print("%s" % describe_assembly_drc(result))
    if result.assembly_drc_report_path:
        print("assembly_drc_report: %s" % result.assembly_drc_report_path)

    if result.assembly_drc_error:
        sys.stderr.write(result.assembly_drc_error)
    code, last_line = export_exit(result, args.allow_drc_fail)
    if last_line:
        print(last_line)
    return code


if __name__ == "__main__":
    sys.exit(main())
