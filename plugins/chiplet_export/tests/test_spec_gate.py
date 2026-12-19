# SPDX-License-Identifier: GPL-3.0-or-later
"""The gate each chiplet-spec copy has (``check_spec_carries`` in conftest.py),
run against throwaway chiplet-spec repositories in both lanes: a tiered runner
(HCDP_CI) and a host."""

from __future__ import annotations

import hashlib
import os
import subprocess

import pytest

from .conftest import check_spec_carries

PATH = "reference/python/chiplet_format_io/__init__.py"
COPY = b"__version__ = '9.9.9'\n"
MOVED = COPY + b"# moved upstream\n"
#: A full commit id no throwaway repository holds.
UNRECORDED = "0123456789abcdef0123456789abcdef01234567"


def _sha256(blob):
    return hashlib.sha256(blob).hexdigest()


def _git_env():
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _spec(base, *history):
    """A chiplet-spec whose commits hold ``history`` at PATH, oldest first.
    Returns its root and the commit ids, in the same order."""
    root = base / "chiplet-spec"
    git = ["git", "-C", str(root), "-c", "user.name=spec", "-c", "user.email=spec@invalid",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    env = _git_env()
    subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
    target = root.joinpath(*PATH.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    commits = []
    for n, blob in enumerate(history):
        target.write_bytes(blob)
        subprocess.run(git + ["add", "-f", PATH], check=True, env=env)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "c%d" % n],
                       check=True, env=env)
        commits.append(subprocess.run(git + ["rev-parse", "HEAD"], check=True, env=env,
                                      capture_output=True, text=True).stdout.strip())
    return root, commits


@pytest.fixture
def lane(monkeypatch):
    """Point the gate at ``root``, as a tiered runner (``ci``) or a host."""
    def use(root, ci):
        monkeypatch.setenv("CHIPLET_SPEC_ROOT", str(root))
        if ci:
            monkeypatch.setenv("HCDP_CI", "1")
        else:
            monkeypatch.delenv("HCDP_CI", raising=False)
    return use


def test_a_staged_spec_with_the_copied_bytes_passes_whatever_its_commit(tmp_path, lane):
    root, _ = _spec(tmp_path, COPY)
    lane(root, ci=True)
    check_spec_carries(UNRECORDED, PATH, _sha256(COPY))


def test_a_staged_spec_that_moved_the_bytes_fails_on_the_hash(tmp_path, lane):
    root, _ = _spec(tmp_path, MOVED)
    lane(root, ci=True)
    with pytest.raises(AssertionError, match="the staged chiplet-spec [0-9a-f]{12}:%s does "
                       "not hash to the copy's sha256: re-vendor it" % PATH):
        check_spec_carries(UNRECORDED, PATH, _sha256(COPY))


def test_a_staged_spec_without_the_file_fails(tmp_path, lane):
    root, _ = _spec(tmp_path, COPY)
    lane(root, ci=True)
    with pytest.raises(pytest.fail.Exception, match="the staged chiplet-spec has no"):
        check_spec_carries(UNRECORDED, "conformance/absent.json", _sha256(COPY))


def test_a_host_reads_the_recorded_commit_not_its_checkout(tmp_path, lane):
    """A checkout parked on a later commit is not evidence the copy drifted."""
    root, (recorded, _) = _spec(tmp_path, COPY, MOVED)
    lane(root, ci=False)
    check_spec_carries(recorded, PATH, _sha256(COPY))


def test_a_host_fails_a_record_that_names_other_bytes(tmp_path, lane):
    root, (_, other) = _spec(tmp_path, COPY, MOVED)
    lane(root, ci=False)
    with pytest.raises(AssertionError, match="SOURCE records the wrong commit"):
        check_spec_carries(other, PATH, _sha256(COPY))


def test_a_host_without_the_recorded_commit_skips(tmp_path, lane):
    root, _ = _spec(tmp_path, COPY)
    lane(root, ci=False)
    with pytest.raises(pytest.skip.Exception):
        check_spec_carries(UNRECORDED, PATH, _sha256(COPY))


def test_a_staged_history_that_holds_the_record_holds_it_to_the_copy(tmp_path, lane):
    """A cheap partial check of SOURCE under a tiered runner: when the staged
    history holds the recorded commit, its bytes must be the copy's too. A
    tiered runner stages chiplet-spec one commit deep, so there it holds only
    when the record is the staged commit; on a full checkout it catches a
    re-vendor that left SOURCE naming the commit before."""
    root, (recorded, _) = _spec(tmp_path, MOVED, COPY)
    lane(root, ci=True)
    with pytest.raises(AssertionError, match="chiplet-spec %s:%s does not hash to the copy's "
                       "sha256: SOURCE records the wrong commit" % (recorded, PATH)):
        check_spec_carries(recorded, PATH, _sha256(COPY))


def test_a_staged_history_whose_record_is_the_staged_commit_passes(tmp_path, lane):
    root, (recorded,) = _spec(tmp_path, COPY)
    lane(root, ci=True)
    check_spec_carries(recorded, PATH, _sha256(COPY))


@pytest.mark.parametrize("ci", [True, False], ids=["staged", "host"])
def test_the_callers_git_variables_do_not_redirect_the_gate(tmp_path, lane, monkeypatch, ci):
    """A GIT_DIR exported by a hook or wrapper must not make the gate read
    another repository than the chiplet-spec it names."""
    root, (recorded,) = _spec(tmp_path / "spec", COPY)
    other, _ = _spec(tmp_path / "other", MOVED)
    lane(root, ci=ci)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    try:
        check_spec_carries(recorded, PATH, _sha256(COPY))
    except pytest.skip.Exception as skipped:
        # The other repository lacks the recorded commit: a skip here is the leak.
        pytest.fail("the gate read another repository and skipped: %s" % skipped)
