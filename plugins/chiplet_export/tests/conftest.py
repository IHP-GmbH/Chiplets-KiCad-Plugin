# SPDX-License-Identifier: GPL-3.0-or-later
"""Test bootstrap: make ``chiplet_export.*`` and top-level ``hyp_to_gds``
imports resolve no matter what the checkout directory is called or how
pytest is invoked.

The canonical package dirname is ``chiplet_export`` (it lives at
``plugins/chiplet_export`` in this repo and is symlinked under that name into
KiCad's plugins folder). A raw clone of the upstream repository lands in
``Chiplets-KiCad-Plugin`` and CI checkouts use the repository name, neither of
which is the package name. Two shims make the absolute imports resolve:

1. Put the package root on ``sys.path`` so the top-level ``import hyp_to_gds``
   used by several tests resolves, and so ``chiplet_export`` is importable when
   the directory really is named ``chiplet_export``.
2. If the directory is named something else, alias the package root as
   ``chiplet_export`` in ``sys.modules`` before any test module imports.
"""

import functools
import hashlib
import json
import os
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

if (_ROOT.name != "chiplet_export"
        and "chiplet_export" not in sys.modules):
    _pkg = types.ModuleType("chiplet_export")
    _pkg.__path__ = [str(_ROOT)]
    sys.modules["chiplet_export"] = _pkg


import via_rules  # noqa: E402  (needs _ROOT on sys.path)

# An interposer PDK root holding only the technology package manifest, the
# stack descriptor it names and the DRC decks' rule values, all copied verbatim
# from the PDK (fixtures/intm4tm2_pdk/README.md), so a test reads the mount
# plane and the via rules from a known file and never from the host's PDK.
FIXTURE_PDK_ROOT = Path(__file__).resolve().parent / "fixtures" / "intm4tm2_pdk"
PACKAGE_MANIFEST = FIXTURE_PDK_ROOT.joinpath("libs.tech", "adk", "technology.json")
STACK_DESCRIPTOR = FIXTURE_PDK_ROOT / "libs.tech" / "intm4tm2_stack.json"
RULES_FILE = FIXTURE_PDK_ROOT.joinpath("libs.tech", "klayout", "tech", "drc",
                                       "rule_decks", "interposer_tech_default.json")
#: The layer sheet the package names; a worker run with this package takes no other.
LAYER_SHEET = FIXTURE_PDK_ROOT.joinpath("libs.tech", "klayout", "tech", "intm4tm2.lyp")
#: What a GDSGenerator built by a test draws with.
VIA_RULES = via_rules.read_via_rules(str(FIXTURE_PDK_ROOT))


def make_pdk_root(base, descriptor=STACK_DESCRIPTOR, manifest=PACKAGE_MANIFEST):
    """An interposer PDK root holding ``manifest`` as its technology package
    manifest, the marker the discovery accepts it by, and ``descriptor`` at
    the stack path that manifest names (the fixture's when there is none),
    with the fixture's rule values and layer sheet. Either of the first two is left out when
    None (no manifest: a root the discovery refuses)."""
    root = Path(base) / "intm4tm2_pdk"
    rules = root / RULES_FILE.relative_to(FIXTURE_PDK_ROOT)
    rules.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(RULES_FILE), str(rules))
    shutil.copyfile(str(LAYER_SHEET), str(root / LAYER_SHEET.relative_to(FIXTURE_PDK_ROOT)))
    stack = json.loads(PACKAGE_MANIFEST.read_text(encoding="utf-8"))
    if manifest is not None:
        (root / "libs.tech" / "adk").mkdir(exist_ok=True)
        shutil.copyfile(str(manifest),
                        str(root / "libs.tech" / "adk" / "technology.json"))
        stack = json.loads(Path(manifest).read_text(encoding="utf-8"))
    if descriptor is not None:
        target = root.joinpath(*stack["stack"]["path"].split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(descriptor), str(target))
    return root


def write_carrier_package(root, *, ident="intm4tm2",
                          lyp="libs.tech/klayout/tech/carrier.lyp",
                          stack="libs.tech/carrier_stack.json"):
    """A schema-valid technology package manifest at ``root``: the carrier
    role, ``ident``, and the member paths ``lyp`` and ``stack`` as given
    (the member files are the caller's). Another carrier than IntM4TM2 has to
    say its adapter: here ``ident``. Returns the manifest."""
    other = ident != "intm4tm2"
    manifest = Path(root).joinpath("libs.tech", "adk", "technology.json")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "schema": "technology-package", "schema_version": "1.1" if other else "1.0",
        "id": ident, "roles": ["carrier"], "revision": "test",
        **({"adapters": {"interposer": ident, "interconnect": "my_bumps"}} if other else {}),
        "layer_properties": {"lyp": lyp,
                             "lyt": "libs.tech/klayout/tech/carrier.lyt"},
        "stack": {"path": stack},
    }), encoding="utf-8")
    return manifest


def write_io_pads(path, pads, **envelope):
    """An io pad manifest at ``path`` as the export writes it: the
    envelope hyp_to_gds requires, any of its keys replaced by ``envelope``
    (None drops it), then ``pads``. Returns the path."""
    from chiplet_export import io_pads_manifest
    data = {"schema": io_pads_manifest.SCHEMA,
            "version": io_pads_manifest.VERSION,
            "frame": io_pads_manifest.FRAME}
    for key, value in envelope.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    data["io_pads"] = pads
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    return Path(path)


@pytest.fixture
def attach_frame_pdk(monkeypatch):
    """INTERPOSER_PDK_ROOT set to the fixture PDK root."""
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(FIXTURE_PDK_ROOT))
    return FIXTURE_PDK_ROOT


def sibling_workspace(tmp_path, markers, *names):
    """A start path for a case that asserts the sibling walk itself.

    The path lies in a workspace that holds the siblings ``names`` and
    nothing else, so the walk up from it finds them and never what lies
    above the checkout (a tiered runner refuses that walk, see the root
    conftest). ``markers`` maps a variable to its accepted directory names
    and marker subpath, as the discovery under test does. Each sibling is
    the root its variable names; when the variable is unset, outside a
    tiered runner, it is the checkout the walk finds from here. It is
    linked under its first accepted name. A sibling whose marker is missing
    skips the case, naming the file.
    """
    ws = tmp_path / "workspace"
    start = ws / "plugin" / "pipeline" / "module.py"
    start.parent.mkdir(parents=True)
    for name in names:
        dirnames, sub = markers[name]
        root = os.environ.get(name)
        if not root and not os.environ.get("HCDP_CI"):
            root = next((str(base / d) for base in Path(__file__).resolve().parents
                         for d in dirnames if (base / d).joinpath(*sub).exists()),
                        None)
        marker = Path(root or "${%s}" % name).joinpath(*sub)
        if not root or not marker.exists():
            pytest.skip("no sibling for the walk: %s is missing" % marker)
        (ws / dirnames[0]).symlink_to(Path(root).resolve(), target_is_directory=True)
    return start


def use_sibling_checkouts(*names):
    """The siblings ``names`` for a case that reads their trees.

    A set variable is the sibling, used as it is: it must hold the marker
    the discovery checks, or the discovery would walk past it to whatever
    lies beside the checkout, so a missing marker skips the case, naming the
    file. An unset variable leaves the discovery to walk to the checkouts
    beside this one on a host; a tiered runner refuses that walk, so there
    the case skips, naming the variable.
    """
    from chiplet_export.layer_map import PATH_VAR_MARKERS
    for name in names:
        value = os.environ.get(name)
        if value:
            marker = Path(value).joinpath(*PATH_VAR_MARKERS[name][1])
            if not marker.exists():
                pytest.skip("no sibling: %s is missing" % marker)
        elif os.environ.get("HCDP_CI"):
            pytest.skip("no sibling: %s is unset" % name)


#: chiplet-spec's record in this repo, in the format gds_to_kicad's copies use:
#: line one names the commit the copies came from and the reader's upstream
#: directory, each further line the sha256 of a copied file. Both chiplet-spec
#: copies (the reader and the top-level block oracle) record this one commit,
#: so their gates read it from here and a re-vendor rewrites one file, not a
#: constant per gate. How each lane reads it: ``check_spec_carries``.
SPEC_SOURCE = _ROOT / "vendor" / "chiplet_format_io.SOURCE"


def chiplet_spec_pin(source=SPEC_SOURCE):
    """``(commit, upstream directory, {file: sha256})`` as ``source`` states them."""
    head, *digests = source.read_text(encoding="utf-8").splitlines()
    marker, repo, commit, upstream = head.split()
    if (marker, repo) != ("#", "chiplet-spec"):
        raise ValueError("%s: line one must read '# chiplet-spec <commit> <dir>'"
                         % source)
    return commit, upstream, {name: sha for sha, name in (d.split() for d in digests)}


def spec_root():
    """CHIPLET_SPEC_ROOT (or HCDP_ROOT/chiplet-spec, see the root conftest),
    else the sibling walk, which a tiered runner (HCDP_CI) refuses."""
    env = os.environ.get("CHIPLET_SPEC_ROOT")
    if env and os.path.isdir(env):
        return env
    if os.environ.get("HCDP_CI"):
        return None
    sibling = _ROOT.parents[2] / "chiplet-spec"
    return str(sibling) if (sibling / ".git").exists() else None


@functools.lru_cache(maxsize=None)
def _repo_env_vars():
    """The variables git itself names as binding it to a repository
    (``git rev-parse --local-env-vars``): GIT_DIR, GIT_INDEX_FILE and the
    like. Global settings such as GIT_CONFIG_GLOBAL are not among them."""
    out = subprocess.run(["git", "rev-parse", "--local-env-vars"],
                         capture_output=True, text=True, check=True).stdout
    return frozenset(out.split())


def spec_git_env():
    """The environment for git in chiplet-spec: the caller's, without the
    variables that would point git at another repository than the one named,
    as a GIT_DIR set by a hook or wrapper does."""
    drop = _repo_env_vars()
    return {k: v for k, v in os.environ.items() if k not in drop}


def spec_git(root, *args):
    """git in chiplet-spec's ``root`` (``spec_git_env``)."""
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                          env=spec_git_env())


def _spec_show(root, rev, path):
    """chiplet-spec's ``rev:path`` as bytes, or None when ``rev`` lacks it."""
    proc = spec_git(root, "show", "%s:%s" % (rev, path))
    return proc.stdout if proc.returncode == 0 else None


def spec_blob(root, commit, path):
    """The bytes of chiplet-spec's ``path`` that this repo is held to.

    A tiered runner (HCDP_CI) stages chiplet-spec one commit deep, and the
    copies are held to that commit, whichever it is: ``commit``, SOURCE's
    record of where the copies came from, is not read there. A spec move that
    leaves the copied bytes alone then passes, and one that changes them fails
    on the bytes until they are re-vendored.

    A host checkout may sit on any commit, so there the blob is read from
    ``commit`` in its history, and the case skips when that history does not
    have it. Either way a commit is read, never the working tree.
    """
    if os.environ.get("HCDP_CI"):
        blob = _spec_show(root, "HEAD", path)
        if blob is None:
            pytest.fail("the staged chiplet-spec has no %s" % path)
        return blob
    blob = _spec_show(root, commit, path)
    if blob is None:
        pytest.skip("chiplet-spec checkout does not have %s:%s" % (commit, path))
    return blob


def check_spec_carries(commit, upstream, *, sha256):
    """The gate each chiplet-spec copy has: chiplet-spec's ``upstream`` hashes
    to ``sha256``, the copy's. ``commit`` is the commit SOURCE records. A
    missing checkout skips.

    A host reads ``upstream`` at ``commit``, and skips when its history does
    not have it. A tiered runner reads it at the staged commit; when the
    staged history also holds ``commit``, it reads it there too and both must
    agree. That second read is a cheap partial check of SOURCE, not tier
    coverage: a tiered runner stages chiplet-spec one commit deep, so there it
    holds the record only when the record is the staged commit. It bites on a
    full checkout run with HCDP_CI. A SOURCE naming the wrong commit is
    otherwise caught by a host run whose checkout holds that commit.
    """
    root = spec_root()
    if root is None:
        pytest.skip("chiplet-spec checkout not found (set CHIPLET_SPEC_ROOT)")
    ci = bool(os.environ.get("HCDP_CI"))
    if ci:
        staged = spec_blob(root, commit, upstream)
        head = spec_git(root, "rev-parse", "--short=12", "HEAD").stdout.decode().strip()
        assert hashlib.sha256(staged).hexdigest() == sha256, (
            "the staged chiplet-spec %s:%s does not hash to the copy's sha256: "
            "re-vendor it." % (head, upstream))
        if spec_git(root, "cat-file", "-e", "%s^{commit}" % commit).returncode != 0:
            return
    recorded = _spec_show(root, commit, upstream)
    if recorded is None and not ci:
        pytest.skip("chiplet-spec checkout does not have %s:%s" % (commit, upstream))
    assert recorded is not None and hashlib.sha256(recorded).hexdigest() == sha256, (
        "chiplet-spec %s:%s does not hash to the copy's sha256: SOURCE records "
        "the wrong commit, or the copy came from somewhere else." % (commit, upstream))


def settings_with_stackup():
    """A board's design settings, from a KiCad that gives the layer stack."""
    return types.SimpleNamespace(
        GetStackupDescriptor=lambda: types.SimpleNamespace(GetList=list))
