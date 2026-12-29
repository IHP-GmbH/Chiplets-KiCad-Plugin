# SPDX-License-Identifier: GPL-3.0-or-later
"""The .chiplet of a board as the exporter in C++ writes it: named by the board's own
variables, with no interposer package. For the tests and scripts that call the writer
without an export around it."""


def names_of(board, interconnect_manifest=None):
    """What ``board`` calls its interposer (carrier_names.Names)."""
    from chiplet_export import carrier_names
    from chiplet_export.writers import chiplet_writer
    _interconnect, adapter = chiplet_writer.read_adapters(board, interconnect_manifest)
    return carrier_names.resolve(
        None, carrier_names.Stated(adapter, chiplet_writer.read_layer_sheet(board)))


def write_chiplet(board, path, interconnect_manifest=None, **given):
    from chiplet_export.writers import chiplet_writer
    return chiplet_writer.write_chiplet(
        board, path, names=names_of(board, interconnect_manifest),
        interconnect_manifest=interconnect_manifest, **given)
