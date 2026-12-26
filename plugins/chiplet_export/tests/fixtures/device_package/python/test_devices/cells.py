# SPDX-License-Identifier: GPL-3.0-or-later
"""The cells. Every one reads its lengths as text with the unit, "10u".
``Plate`` takes the size it is asked only when ``sizing`` says so, and prints
nothing when it does not: a cell that corrects its own arguments."""

import os

import klayout.db as db
from device_units import nm as _nm

MA, MA_PIN = (10, 0), (10, 2)
MB, MB_PIN = (20, 0), (20, 2)
BODY, NOTE, UNNAMED = (30, 0), (63, 0), (99, 0)
HOLE = [db.Point(x, y) for x, y in ((3001, 2000), (2503, 11001), (9003, 17003), (17000, 9002))]


class _Cell(db.PCellDeclarationHelper):
    def __init__(self):
        super().__init__()
        self.param("w", self.TypeString, "width", default="4u")
        self.param("l", self.TypeString, "length", default="4u")

    def display_text_impl(self):
        return type(self).__name__

    def coerce_parameters_impl(self):
        pass

    def box(self, pair, left, bottom, right, top):
        self.cell.shapes(self.layout.layer(*pair)).insert(db.Box(left, bottom, right, top))

    def text(self, pair, string, x, y):
        self.cell.shapes(self.layout.layer(*pair)).insert(db.Text(string, x, y))


class Plate(_Cell):
    """Two plates; TOP over BOTTOM, BOTTOM's text in its rim."""

    def __init__(self):
        super().__init__()
        self.param("sizing", self.TypeString, "sizing", default="own")

    def produce_impl(self):
        w, l = (_nm(self.w), _nm(self.l)) if self.sizing == "asked" else (7000, 7000)
        self.box(BODY, 0, 0, w, l)
        for pair in (MB, MB_PIN):
            self.box(pair, 0, 0, w, l)
        for pair in (MA, MA_PIN):
            self.box(pair, -600, -600, w + 600, l + 600)
        self.text(NOTE, "TOP", w // 2, l // 2)
        self.text(NOTE, "BOTTOM", -300, l // 2)
        self.text(NOTE, "Plate", w // 2, 0)


class Strip(_Cell):
    """Both terminals on one metal, and a centre that is negative and off the grid."""

    def produce_impl(self):
        w, l = _nm(self.w), _nm(self.l)
        self.box(BODY, -w - 5, 0, 0, l)
        for name, low in (("P", -200), ("N", l - 200)):
            for pair in (MA, MA_PIN):
                self.box(pair, -w - 5, low, 0, low + 400)
            self.text(NOTE, name, -w // 2, low + 200)


class Coil(_Cell):
    """The same box for every number of turns, a ring whose hole has edges
    that are neither straight nor at 45 degrees."""

    def __init__(self):
        super().__init__()
        self.param("turns", self.TypeInt, "turns", default=1)

    def produce_impl(self):
        ring = db.Region(db.Box(0, 0, 20000, 20000)) - db.Region(db.Polygon(HOLE))
        if self.turns > 1:
            ring += db.Region(db.Box(8000, 8000, 12000, 12000))
        self.cell.shapes(self.layout.layer(*MB)).insert(ring)
        self.box(MB_PIN, 0, 0, 1000, 1000)
        self.text(NOTE, "A", 500, 500)


class Fickle(_Cell):
    """Draws by ``w``: 1 nothing, 2 fails first, 3 only a text, 4 no text,
    5 one shape for both names, 6 fails when all is drawn, 7 as 6 but the
    cell catches it and prints, as some libraries do, 8 as 7 past Python's
    own stdout, 9 whole, with a layer the sheet does not name."""

    def produce_impl(self):
        case = _nm(self.w) // 1000
        if case == 2:
            raise ValueError("not this size")
        if case >= 4:
            self.box(MA, 0, 0, 1000, 1000)
            self.box(MA_PIN, 0, 0, 1000, 1000)
        if case in (3, 5, 6, 7, 8, 9):
            self.text(NOTE, "A", 500, 500)
        if case == 5:
            self.text(NOTE, "B", 400, 400)
        if case == 6:
            raise ValueError("late failure")
        if case == 7:
            print("\033[91m ERROR: Traceback (most recent call last):\033[00m")
            print("\033[91m ValueError: late failure\033[00m")
        if case == 8:
            os.write(2, b"ERROR: late failure\n")
        if case == 9:
            print("a note that is no ERROR")
            self.box(UNNAMED, 0, 0, 3000, 1000)


class Capped(_Cell):
    """No wider than 8 um, and silent about it."""

    def produce_impl(self):
        self.box(BODY, 0, 0, min(_nm(self.w), 8000), 1000)


class Single(_Cell):
    """One legal width, 4 um; any other is refused."""

    def produce_impl(self):
        if _nm(self.w) != 4000:
            raise ValueError("4 um only")
        self.box(BODY, 0, 0, 4000, 1000)


class Fixed(_Cell):
    """Always 7 um wide, whatever it is asked, and refuses more than 15 um."""

    def produce_impl(self):
        if _nm(self.w) > 15000:
            raise ValueError("15 um at most")
        self.box(BODY, 0, 0, 7000, 1000)


CELLS = (Plate, Strip, Coil, Fickle, Capped, Single, Fixed)
