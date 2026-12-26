# SPDX-License-Identifier: GPL-3.0-or-later
"""Devices with terminals on the metals of the routed_t03 fixture, for the
tests that connect them. Plain KLayout Python; importing it registers
``TerminalDevices``, for the technology of the package only."""

import klayout.db as db

M5, TM1, TM1_PIN, NOTE = (67, 0), (126, 0), (126, 2), (63, 0)


class _Cell(db.PCellDeclarationHelper):
    def __init__(self):
        super().__init__()
        self.param("w", self.TypeString, "width", default="10u")
        self.param("l", self.TypeString, "length", default="10u")

    def display_text_impl(self):
        return type(self).__name__

    def coerce_parameters_impl(self):
        pass

    def size(self):
        return (round(float(text.rstrip("u")) * 1000) for text in (self.w, self.l))

    def box(self, pair, *corners):
        self.cell.shapes(self.layout.layer(*pair)).insert(db.Box(*corners))

    def terminal(self, name, *corners):
        self.box(TM1, *corners)
        self.box(TM1_PIN, *corners)
        middle = db.Box(*corners).center()
        self.cell.shapes(self.layout.layer(*NOTE)).insert(db.Text(name, middle.x, middle.y))


class Capacitor(_Cell):
    """PLUS above the lower plate, MINUS beside it; the plate below both."""

    def produce_impl(self):
        w, l = self.size()
        self.box(M5, -600, -600, w + 4600, l + 600)
        self.terminal("PLUS", 0, 0, w, l)
        self.terminal("MINUS", w + 2600, -600, w + 4600, l + 600)


class Resistor(_Cell):
    """A terminal at each end, each with its own metal below."""

    def produce_impl(self):
        w, l = self.size()
        for name, low in (("PLUS", -4000), ("MINUS", l)):
            self.box(M5, 0, low, w, low + 4000)
            self.terminal(name, 0, low, w, low + 4000)


class Coil(_Cell):
    def produce_impl(self):
        w, _l = self.size()
        self.terminal("LA", 0, 0, w, 20000)


class TerminalDevices(db.Library):
    def __init__(self):
        super().__init__()
        self.description = "carrier devices with terminals, for tests"
        self.technology = "terminaltech"
        for cell in (Capacitor, Resistor, Coil):
            self.layout().register_pcell(cell.__name__, cell())
        self.register("TerminalDevices")


TerminalDevices()
