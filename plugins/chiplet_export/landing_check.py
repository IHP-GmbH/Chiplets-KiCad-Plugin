# SPDX-License-Identifier: GPL-3.0-or-later
"""The landings the interposer PDK's own pad cell drew, held to what its package states.

A pad cell of a PDK draws one shape, and the package says which. When the two differ, the
router has kept its distances from another shape than the layout has.
"""

import klayout.db as db

try:
    from .layer_map import CarrierPackageRefused
except ImportError:  # Standalone worker script.
    from layer_map import CarrierPackageRefused

#: The part of its square that a pad of each shape fills. A circle drawn with corners and
#: an octagon rounded to the grid are both well inside the tolerance, and no two ranges meet.
AREA = {"square": 1.0, "octagon": 0.828, "circle": 0.785}
TOLERANCE = 0.02


def drawn_shape(polygons):
    """The name of the shape ``polygons`` have together, by their width in x and in y and
    their area; None for any other shape. Never by their corners, whose number is the
    cell's own choice."""
    region = db.Region(polygons)
    box = region.bbox()
    if box.empty() or not 0 < box.width() == box.height():
        return None
    part = region.merged().area() / box.area()
    return next((name for name, full in AREA.items() if abs(part - full) <= TOLERANCE), None)


def check(package, method, layout, pad_metal, openings):
    """Refuse (CarrierPackageRefused) a pad in ``layout`` whose shape is not the one
    ``package`` states for ``method``. A package of 1.x states none, and so does an
    interposer PDK without a package (None).

    ``layout`` holds the pads of ``method`` alone, one at least; ``pad_metal`` is the
    (layer, datatype) of the top metal and ``openings`` those of the anchor's other
    layers."""
    landing = package.landing(method) if package is not None else None
    if landing is None:
        return
    stated = [("pad metal", landing.pad_metal_shape, pad_metal)]
    stated += [("passivation opening", landing.passivation_opening_shape, pair)
               for pair in sorted(openings)]
    for what, shape, pair in stated:
        index = layout.find_layer(*pair)
        pads = [] if index is None else [
            cell.shapes(index) for cell in layout.each_cell() if not cell.shapes(index).is_empty()]
        if not pads:
            raise CarrierPackageRefused(
                "PACKAGE_LANDINGS",
                'The interposer package %s states "%s" for the %s of %s, but the pad cell '
                "of the PDK draws nothing on layer %d/%d. Nothing was written. Correct the pad "
                "cell, or what the package states." % (package.id, shape, what, method, *pair))
        for shapes in pads:
            drawn = drawn_shape(shapes)
            if drawn != shape:
                raise CarrierPackageRefused(
                    "PACKAGE_LANDINGS",
                    'The interposer package %s states "%s" for the %s of %s, but the pad cell '
                    "of the PDK draws %s. Correct attach.landings in the package. Nothing was "
                    "written." % (package.id, shape, what, method, _named(drawn)))


def _named(shape):
    if shape is None:
        return "another shape"
    return "%s %s" % ("an" if shape == "octagon" else "a", shape)
