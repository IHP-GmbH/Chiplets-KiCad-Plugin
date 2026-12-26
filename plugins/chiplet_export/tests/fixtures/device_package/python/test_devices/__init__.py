# SPDX-License-Identifier: GPL-3.0-or-later
"""A small package's own cell library, plain KLayout Python. Importing it
registers ``TestDevices``, for the technology of the package only."""

import klayout.db as db

from .cells import CELLS


class TestDevices(db.Library):
    def __init__(self):
        super().__init__()
        self.description = "carrier devices for tests"
        self.technology = "testtech"
        for cell in CELLS:
            self.layout().register_pcell(cell.__name__, cell())
        self.register("TestDevices")


TestDevices()
