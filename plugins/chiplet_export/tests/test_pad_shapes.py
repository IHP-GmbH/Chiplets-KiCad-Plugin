# SPDX-License-Identifier: GPL-3.0-or-later
"""The outline of a pad by the name of its shape."""
import math

import klayout.db as db
import pytest

from chiplet_export import pad_shapes
from chiplet_export.pad_domains import BOARD_WORDS
from chiplet_export.pad_shapes import SHAPES, outline, space
from chiplet_export.vendor.package_rules import technology_package_landings as stated

CORNERS = {"square": 4, "octagon": 8, "circle": 64}


def test_every_shape_a_package_can_state_can_be_drawn_checked_and_read_from_a_board():
    assert set(SHAPES) == set(stated.SHAPES) == set(BOARD_WORDS)


def points(polygon):
    return [(p.x, p.y) for p in polygon.each_point_hull()]


@pytest.mark.parametrize("grid", [1, 5, 10])
@pytest.mark.parametrize("width", [35, 60, 80, 200, 220, 47.5 + 2 * 0.25])
@pytest.mark.parametrize("shape", SHAPES)
def test_the_outline_is_as_wide_as_stated_and_on_the_grid(shape, width, grid):
    drawn = outline(shape, width, grid)
    half = width * 500
    assert drawn.bbox() == db.Box(-half, -half, half, half)
    corners = points(drawn)
    assert len(corners) == CORNERS[shape] and drawn.is_convex()
    assert all(v % grid == 0 for corner in corners for v in corner)
    assert drawn.transformed(db.Trans.R90) == drawn == drawn.transformed(db.Trans.M45)


def test_a_width_added_up_from_lengths_is_the_stated_one():
    width = 60 + 2 * 2.3
    assert width * 100 < 6460  # what the sum leaves behind
    assert outline("square", width, 5).bbox() == db.Box(-32300, -32300, 32300, 32300)


@pytest.mark.parametrize("grid", [1, 5])
@pytest.mark.parametrize("width", [35, 80, 220])
def test_a_circle_has_four_corners_on_the_axes_and_the_rest_beside_the_circle(width, grid):
    corners, radius = points(outline("circle", width, grid)), width * 500
    assert {(radius, 0), (0, radius), (-radius, 0), (0, -radius)} <= set(corners)
    assert max(abs(math.hypot(x, y) - radius) for x, y in corners) <= grid / math.sqrt(2)


def test_an_octagon_has_straight_and_45_degree_sides_of_one_length():
    drawn = outline("octagon", 80, 5)
    sides = [(abs(e.dx()), abs(e.dy())) for e in drawn.each_edge()]
    assert all(0 in side or side[0] == side[1] for side in sides)
    lengths = [math.hypot(*side) for side in sides]
    assert max(lengths) - min(lengths) < 4 * 5


@pytest.mark.parametrize("opening,pad", [(60, 80), (200, 220), (35, 50)])
def test_an_opening_in_its_pad_keeps_the_margin_the_text_states(opening, pad):
    inner, outer = (db.Region(outline("circle", width, 5)) for width in (opening, pad))
    margin = (pad - opening) * 500
    least = math.floor(margin * math.cos(math.pi / 64) - 2 * 5 / math.sqrt(2))
    assert inner.enclosed_check(outer, least).is_empty()
    assert not inner.enclosed_check(outer, margin).is_empty()


def test_a_circle_with_corners_on_one_line_is_still_a_circle():
    """On a coarse grid some of its corners fall between two others."""
    drawn = outline("circle", 20, 50)
    assert drawn.num_points() < 64 and drawn.is_convex()
    assert drawn.area() / 20000 ** 2 == pytest.approx(pad_shapes.filled("circle"), abs=0.01)


@pytest.mark.parametrize("shape", SHAPES)
def test_a_width_whose_half_is_off_the_grid_is_refused_by_name(shape):
    with pytest.raises(ValueError) as refused:
        outline(shape, 220.005, 5)
    assert str(refused.value) == (
        "no %s of 220.005 um can be drawn: half of it, 110.0025 um, is not on the "
        "manufacturing grid of 0.005 um" % shape)


@pytest.mark.parametrize("shape,width,said", [
    ("round", 80, "a pad's shape is 'round'; known are square, octagon, circle"),
    (None, 80, "a pad's shape is None; known are square, octagon, circle"),
    ("circle", 0, "a pad's width is 0; it has to be a number greater than 0"),
    ("circle", math.nan, "a pad's width is nan; it has to be a number greater than 0"),
    ("circle", True, "a pad's width is True; it has to be a number greater than 0"),
    ("circle", "80", "a pad's width is '80'; it has to be a number greater than 0"),
    ("circle", 0.1, "no circle of 0.1 um can be drawn: it is too small for the "
                    "manufacturing grid of 0.005 um"),
    # Its 64 corners are there, but on the grid they turn inwards.
    ("circle", 1.77, "no circle of 1.77 um can be drawn: it is too small for the "
                     "manufacturing grid of 0.005 um"),
    ("circle", 1e-9, "no circle of 1e-09 um can be drawn: it is too small for the "
                     "manufacturing grid of 0.005 um"),
    ("octagon", 0.01, "no octagon of 0.01 um can be drawn: it is too small for the "
                      "manufacturing grid of 0.005 um"),
])
def test_what_cannot_be_drawn_is_refused(shape, width, said):
    with pytest.raises(ValueError) as refused:
        outline(shape, width, 5)
    assert str(refused.value) == said


@pytest.mark.parametrize("shape", SHAPES)
def test_the_space_is_the_one_between_the_drawn_shapes(shape):
    """Against KLayout's own measure, in every direction around a pad."""
    pad = outline(shape, 40, 1)
    for angle in range(0, 360, 7):
        dx, dy = (round(70000 * part(math.radians(angle))) for part in (math.cos, math.sin))
        edges = db.Region(pad).edges()
        apart = min(a.euclidian_distance(p) for a in edges.each()
                    for e in db.Region(pad.moved(dx, dy)).edges().each() for p in (e.p1, e.p2))
        back = min(e.euclidian_distance(p) for e in db.Region(pad.moved(dx, dy)).edges().each()
                   for a in edges.each() for p in (a.p1, a.p2))
        # A drawn circle's sides run inside the circle, by up to 0.12 % of its radius each.
        assert space(shape, 40, dx / 1000, dy / 1000) == pytest.approx(
            min(apart, back) / 1000, abs=0.05 if shape == "circle" else 0.003)


@pytest.mark.parametrize("shape", SHAPES)
def test_pads_that_touch_or_overlap_have_no_space(shape):
    assert space(shape, 40, 40, 0) == space(shape, 40, 10, 10) == 0
