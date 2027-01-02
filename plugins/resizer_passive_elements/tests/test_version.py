# SPDX-License-Identifier: GPL-3.0-or-later
"""The repository has one version number, stated in pyproject.toml.

This plugin repeats it because KiCad loads its folder without the repository
around it, and its log prints it. CITATION.cff repeats it for whoever cites the
tool.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

pytestmark = pytest.mark.skipif(not (ROOT / "pyproject.toml").is_file(),
                                reason="this folder was copied out of the repository")


def _stated(path, pattern):
    found = re.findall(pattern, (ROOT / path).read_text(encoding="utf-8"), re.M)
    assert len(found) == 1, "%s states its version %d times" % (path, len(found))
    return found[0]


@pytest.mark.parametrize("path, pattern", [
    ("plugins/resizer_passive_elements/__init__.py", r'^__version__ = "([^"]+)"$'),
    ("CITATION.cff", r'^version: "?([^"\s]+)"?$'),
], ids=["resizer", "citation"])
def test_the_repository_version_is_repeated_unchanged(path, pattern):
    assert _stated(path, pattern) == _stated("pyproject.toml", r'^version = "([^"]+)"$')
