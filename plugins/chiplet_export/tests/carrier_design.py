# SPDX-License-Identifier: GPL-3.0-or-later
"""Carrier devices in a test's .chiplet, stated as format 1.7 asks."""


def add_carrier_devices(design, components, at=None):
    """Put carrier_macro ``components`` into the assembly ``design``.

    What the reader asks of such a file and a test has no interest in is filled
    in: the format, the centre as anchor, an empty ``params``, and the revision
    of the interposer's technology package.
    """
    design["format_version"] = "1.7"
    interposer, = (c for c in design["components"] if c.get("type") == "interposer")
    name = interposer.setdefault("technology", "carrier")
    design.setdefault("technologies", {}).setdefault(name, {}).setdefault("package_revision", "1")
    for component in components:
        component.update(type="carrier_macro", anchor="bbox_center")
        component.setdefault("params", {})
    where = len(design["components"]) if at is None else at
    design["components"][where:where] = components
