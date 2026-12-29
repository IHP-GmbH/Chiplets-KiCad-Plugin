# SPDX-License-Identifier: GPL-3.0-or-later
"""The outline of a pad by the name of its shape: under a die or for the outside.

One function draws every shape, so a pad and the opening in it, and the pads of
two kinds, are never drawn by two rules. The width is measured across the shape,
through its centre. Every corner is on the manufacturing grid, and the shape is
the same after a quarter turn and in a mirror.
"""

import math
from typing import Callable, NamedTuple

import klayout.db as db

NM_PER_UM = 1000
CIRCLE_CORNERS = 64  # four of them on the axes, so the width is the stated one


def outline(shape, width_um, grid_nm):
    """``shape``, ``width_um`` across and centred on 0, 0: a db.Polygon in nm.

    A circle's corners are on the circle, or on the grid point nearest to it, so
    its sides run up to 0.12 % of the radius inside. Between a pad and its
    opening, both circles, the margin is therefore up to 0.12 % and a grid step
    less than half the difference of the two widths. A deck that asks for all of
    it needs a wider pad.

    ValueError for a shape that is not known, and for a width that has no such
    outline on the grid. The caller puts the file and the entry in front.
    """
    facts = _facts(shape)
    half = _half_nm(shape, width_um, grid_nm)
    eighth = facts.eighth(half, grid_nm)
    quarter = eighth + [(y, x) for x, y in reversed(eighth) if x != y]
    points = []
    for _turn in range(4):
        points += [db.Point(x, y) for x, y in quarter]
        quarter = [(-y, x) for x, y in quarter]
    polygon = db.Polygon(points)
    # On a coarse grid a corner of a circle may lie on the line between its neighbours,
    # or two may meet; the outline is still a circle while it has more sides than an octagon.
    if polygon.num_points() < facts.least_corners or not polygon.is_convex():
        raise ValueError("no %s of %.10g um can be drawn: it is too small for the "
                         "manufacturing grid of %g um"
                         % (shape, width_um, grid_nm / NM_PER_UM))
    return polygon


def space(shape, width_um, dx_um, dy_um):
    """The distance in um between two pads of this shape and width whose centres are
    ``dx_um`` and ``dy_um`` apart; 0 where they touch or overlap."""
    return _facts(shape).space(width_um, abs(dx_um), abs(dy_um))


def filled(shape):
    """The part of its square that a pad of ``shape`` fills."""
    steps = 100000
    return outline(shape, steps / NM_PER_UM, 1).area() / steps ** 2


def half_steps(width_um, grid_nm):
    """Half of ``width_um`` in steps of the manufacturing grid; None when it is not a
    whole number of them, so that a pad centred on its place has edges off the grid."""
    steps = width_um * NM_PER_UM / 2 / grid_nm
    # 1e-4 nm is far above what adding lengths in um leaves behind.
    return None if abs(steps - round(steps)) * grid_nm > 1e-4 else round(steps)


class _Facts(NamedTuple):
    """What the drawing and the checks know of one shape. ``eighth`` gives the corners from
    0 up to 45 degrees for half a width in nm; the rest are their mirror images."""
    eighth: Callable
    least_corners: int
    space: Callable


def _facts(shape):
    if shape not in _SHAPES:
        raise ValueError("a pad's shape is %r; known are %s" % (shape, ", ".join(_SHAPES)))
    return _SHAPES[shape]


def _circle_eighth(half, grid_nm):
    return [tuple(_on_grid(half * part(2 * math.pi * k / CIRCLE_CORNERS), grid_nm)
                  for part in (math.cos, math.sin))
            for k in range(CIRCLE_CORNERS // 8 + 1)]


def _octagon_space(width_um, dx, dy):
    # Two octagons are as far apart as a point is from one of twice the width.
    along, across = max(dx, dy), min(dx, dy)
    flat = width_um * math.tan(math.pi / 8)
    if across <= flat:
        return max(along - width_um, 0.0)
    if (along - across) * math.sqrt(0.5) <= flat:
        return max((along + across) * math.sqrt(0.5) - width_um, 0.0)
    return math.hypot(along - width_um, across - flat)


def _half_nm(shape, width_um, grid_nm):
    """Half of ``width_um``, a whole number of grid steps."""
    if (type(width_um) not in (int, float) or not math.isfinite(width_um)
            or width_um <= 0):
        raise ValueError("a pad's width is %r; it has to be a number greater than 0"
                         % (width_um,))
    steps = half_steps(width_um, grid_nm)
    if steps is None:
        raise ValueError(
            "no %s of %.10g um can be drawn: half of it, %.10g um, is not on the "
            "manufacturing grid of %g um"
            % (shape, width_um, width_um / 2, grid_nm / NM_PER_UM))
    return steps * grid_nm


def _on_grid(value_nm, grid_nm):
    return round(value_nm / grid_nm) * grid_nm


#: Every shape a package may state (the format's ``SHAPES``), and the only place that
#: tells one from another.
_SHAPES = {
    "square": _Facts(
        lambda half, grid_nm: [(half, half)], 4,
        lambda width, dx, dy: math.hypot(max(dx - width, 0.0), max(dy - width, 0.0))),
    "octagon": _Facts(
        lambda half, grid_nm: [(half, _on_grid(half * math.tan(math.pi / 8), grid_nm))], 8,
        _octagon_space),
    "circle": _Facts(
        _circle_eighth, 9, lambda width, dx, dy: max(math.hypot(dx, dy) - width, 0.0)),
}
SHAPES = tuple(_SHAPES)
