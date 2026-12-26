# SPDX-License-Identifier: GPL-3.0-or-later
"""Found only through the second folder the package's library needs."""


def nm(text):
    if not text.endswith("u"):
        raise ValueError("%r has no unit" % text)
    return round(float(text[:-1]) * 1000)
