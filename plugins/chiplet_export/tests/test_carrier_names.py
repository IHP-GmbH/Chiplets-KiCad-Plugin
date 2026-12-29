# SPDX-License-Identifier: GPL-3.0-or-later
"""The interposer's names in the .chiplet come from the package in use.

The board writer runs on a board without footprints and a stand-in for KiCad's module, so
the whole path from the text variables to the bytes of the .chiplet is read here without
KiCad.
"""

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

PLUGINS = Path(__file__).resolve().parents[2]
if str(PLUGINS) not in sys.path:
    sys.path.insert(0, str(PLUGINS))

from chiplet_export import carrier_names  # noqa: E402
from chiplet_export.layer_map import (  # noqa: E402
    CarrierPackageRefused, read_carrier_package)
from chiplet_export.pipeline import export_source, orchestrator  # noqa: E402

from .conftest import write_carrier_package  # noqa: E402

SHEET = "libs.tech/klayout/tech/carrier.lyp"


def package(root, ident="my_kit", *, version="2.0", adapter="my_adapter"):
    manifest = write_carrier_package(root, ident=ident)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["schema_version"] = version
    if version >= "2":
        data.update(outline_layer="Outline", assembly_rules="adk")
    if adapter:
        data["adapters"] = {"interposer": adapter, "interconnect": "my_bumps"}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    sheet = Path(root) / SHEET
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_text("<layer-properties>%s</layer-properties>" % ident)
    return read_carrier_package(root)


@pytest.fixture
def source(monkeypatch):
    """A function: the board source of a board with these text variables."""
    monkeypatch.delenv(carrier_names.LAYER_SHEET_VAR, raising=False)
    from chiplet_export.writers import intermediate_chiplet  # noqa: F401
    name = "chiplet_export.writers.chiplet_writer"
    monkeypatch.setitem(sys.modules, "pcbnew", SimpleNamespace(PCB_IU_PER_MM=1e6, F_Cu=0))
    monkeypatch.delitem(sys.modules, name, raising=False)
    box = SimpleNamespace(IsValid=lambda: True, GetX=lambda: 0, GetY=lambda: 0,
                          GetWidth=lambda: 2000000, GetHeight=lambda: 1000000,
                          GetBottom=lambda: 1000000)

    def make(**variables):
        return export_source.BoardSource(SimpleNamespace(
            GetProject=lambda: SimpleNamespace(GetTextVars=lambda: variables),
            GetProperties=dict, Footprints=list, GetFileName=lambda: "/project/demo.kicad_pcb",
            GetBoardEdgesBoundingBox=lambda: box,
            GetDesignSettings=lambda: SimpleNamespace(GetBoardThickness=lambda: 300000)))
    yield make
    sys.modules.pop(name, None)


def written(source, in_use, path):
    """The bytes of the .chiplet, through the two calls the export makes."""
    source.preflight_adapters(None, package=in_use, env={})
    assert source.write_chiplet(str(path), interconnect_manifest=None, export_report=None,
                                die_methods={}, package=in_use)
    return path.read_bytes()


def names(content):
    data = yaml.safe_load(content)
    interposer, = [c for c in data["components"] if c["id"] == "interposer"]
    return (data["interposer"]["adapter"], interposer.get("technology"),
            sorted(data.get("technologies") or {}))


def test_the_names_are_the_packages(tmp_path, source):
    kit = package(tmp_path / "kit")
    assert names(written(source(), kit, tmp_path / "a")) == ("my_adapter", None, [])
    named = source(INTERPOSER_LYP=str(tmp_path / "kit" / SHEET), INTERPOSER_ADAPTER="my_adapter")
    assert names(written(named, kit, tmp_path / "b")) == ("my_adapter", "my_kit", ["my_kit"])
    assert named.adapter_note == ""


@pytest.mark.parametrize("variables", [
    {}, {"INTERPOSER_LYP": "/pdk/any.lyp"}, {"INTERPOSER_ADAPTER": "own_adapter"},
    {"INTERPOSER_LYP": "/pdk/any.lyp", "INTERPOSER_ADAPTER": "own_adapter"}])
def test_intm4tm2_is_written_as_without_a_package(tmp_path, source, variables):
    """What the exporter in C++ writes, which knows no package: these bytes hold IntM4TM2
    to it whatever its package states."""
    without = written(source(**variables), None, tmp_path / "without")
    adapter = variables.get("INTERPOSER_ADAPTER", "intm4tm2")
    technology = "intm4tm2" if "INTERPOSER_LYP" in variables else None
    assert names(without) == (adapter, technology, [technology] if technology else [])
    for version, stated in (("1.0", None), ("1.5", "intm4tm2")):
        own = package(tmp_path / version, "intm4tm2", version=version, adapter=stated)
        assert written(source(**variables), own, tmp_path / "with") == without


def test_a_package_that_states_no_adapter_leaves_the_default(tmp_path, source):
    kit = package(tmp_path / "kit", version="1.5", adapter=None)
    assert source().preflight_adapters(None, package=kit, env={}) == "intm4tm2"
    own = source(INTERPOSER_ADAPTER="own_adapter")
    assert own.preflight_adapters(None, package=kit, env={}) == "own_adapter"
    assert own.adapter_note == ""


def test_another_adapter_than_a_package_of_2_x_states_is_refused(tmp_path, source):
    kit = package(tmp_path / "kit")
    with pytest.raises(carrier_names.NamesRefused) as refused:
        source(INTERPOSER_ADAPTER="intm4tm2").preflight_adapters(None, package=kit, env={})
    assert str(refused.value) == (
        "A text variable of the board cannot be used: INTERPOSER_ADAPTER is intm4tm2, and the "
        "interposer package my_kit (%s) states the adapter my_adapter. The assembly check takes "
        "its layers from the adapter, so it would check for another interposer. Remove the "
        "variable, or set it to my_adapter. If the board is for another interposer, set "
        "INTERPOSER_PDK_ROOT to the package of that one instead.\nThen export again." % kit.root)


def test_a_package_of_1_x_keeps_the_boards_adapter_and_says_so(tmp_path, source):
    kit = package(tmp_path / "kit", version="1.5")
    board = source(INTERPOSER_ADAPTER="own_adapter")
    assert board.preflight_adapters(None, package=kit, env={}) == "own_adapter"
    assert board.adapter_note == (
        "The interposer adapter is own_adapter, from the board's text variable "
        "INTERPOSER_ADAPTER. The interposer package my_kit (%s) states my_adapter. The board's "
        "value is used, because the package is of schema_version 1.5. With a package of 2.0 or "
        "later such a board is refused." % kit.root)


def test_the_layer_sheet_of_another_interposer_is_refused(tmp_path, source):
    kit = package(tmp_path / "kit")
    other = tmp_path / "other.lyp"
    ending = (" Remove the variable: the export then uses the package's file. If the board is "
              "for another interposer, set INTERPOSER_PDK_ROOT to the package of that one "
              "instead.\nThen export again.")
    said = ("%%s names the layer file %s, and the interposer package my_kit (%s) has its own, "
            "%s. %%s" % (other, kit.root, Path(kit.root) / SHEET)) + ending
    for content in (None, "<layer-properties/>"):  # Not there, and there with other layers.
        if content:
            other.write_text(content)
        with pytest.raises(carrier_names.NamesRefused) as refused:
            source(INTERPOSER_LYP=str(other)).preflight_adapters(None, package=kit, env={})
        assert str(refused.value) == said % (
            "A text variable of the board cannot be used: INTERPOSER_LYP",
            "The .chiplet would show this interposer with the layers of another.")
        with pytest.raises(carrier_names.NamesRefused) as refused:
            source().preflight_adapters(None, package=kit, env={"INTERPOSER_LYP": str(other)})
        assert str(refused.value) == said % (
            "INTERPOSER_LYP of the environment",
            "The layers of another interposer do not fit this one.")


def test_a_copy_of_the_packages_sheet_and_a_path_with_its_root_are_taken(tmp_path, source):
    kit = package(tmp_path / "kit")
    copy = tmp_path / "copy.lyp"
    copy.write_bytes((Path(kit.root) / SHEET).read_bytes())
    env = {"INTERPOSER_PDK_ROOT": str(kit.root)}
    for value in (str(copy), "${INTERPOSER_PDK_ROOT}/" + SHEET):
        source(INTERPOSER_LYP=value).preflight_adapters(None, package=kit, env=env)
    with pytest.raises(carrier_names.NamesRefused, match=r"file \$\{NO_SUCH_ROOT\}/a.lyp, and"):
        source(INTERPOSER_LYP="${NO_SUCH_ROOT}/a.lyp").preflight_adapters(
            None, package=kit, env=env)


def test_the_environment_of_this_process_counts_when_the_export_changes_none(
        tmp_path, source, monkeypatch):
    kit = package(tmp_path / "kit")
    monkeypatch.setenv("INTERPOSER_LYP", "/pdk/other.lyp")
    with pytest.raises(carrier_names.NamesRefused, match="^INTERPOSER_LYP of the environment"):
        source().preflight_adapters(None, package=kit, env=None)


def test_a_path_as_the_packages_adapter_is_refused_as_the_packages(tmp_path, source):
    kit = package(tmp_path / "kit", version="1.5", adapter="../other.drc")
    with pytest.raises(CarrierPackageRefused, match="^PACKAGE_SCHEMA_INVALID: invalid adapter "
                       r"id '../other.drc' \(adapters.interposer of the technology package"):
        source().preflight_adapters(None, package=kit, env={})


def test_the_dialog_offers_the_sheet_of_the_package(tmp_path, monkeypatch):
    kit = package(tmp_path / "kit")
    other = tmp_path / "other.lyp"
    other.write_text("<layer-properties/>")
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(kit.root))
    monkeypatch.setenv("INTERPOSER_LYP", str(other))
    assert orchestrator.discover_interposer_lyp() == os.path.join(str(kit.root), SHEET)
    own = package(tmp_path / "intm4tm2", "intm4tm2", version="1.5", adapter="intm4tm2")
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(own.root))
    assert orchestrator.discover_interposer_lyp() == str(other)
