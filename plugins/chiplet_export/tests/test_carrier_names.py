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
from chiplet_export.writers.connection_stacks import (  # noqa: E402
    InterconnectManifestSnapshot)

from .conftest import write_carrier_package  # noqa: E402

SHEET = "libs.tech/klayout/tech/carrier.lyp"


def package(root, ident="my_kit", *, version="2.0", adapter="my_adapter"):
    manifest = write_carrier_package(root, ident=ident)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["schema_version"] = version
    if version >= "2":
        data.update(outline_layer="Outline", assembly_rules="adk")
    data.pop("adapters", None)
    if adapter:
        data["adapters"] = {"interposer": adapter, "interconnect": "my_bumps"}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    sheet = Path(root) / SHEET
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_text(
        "<layer-properties><!-- %s --><properties><name>TM.drawing</name>"
        "<source>126/0</source></properties></layer-properties>" % ident)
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


#: What an export has read when the machine has no interconnect PDK.
NO_INTERCONNECT = InterconnectManifestSnapshot(None)


def resolved(board, in_use, **given):
    return carrier_names.resolve(
        in_use, board.read_stated_names(NO_INTERCONNECT), **{"env": {}, **given})


def written(board, in_use, path):
    """The bytes of the .chiplet, through the calls the export makes."""
    assert board.write_chiplet(
        str(path), interconnect_manifest=NO_INTERCONNECT, export_report=None, die_methods={},
        names=resolved(board, in_use, folder=str(path.parent), env={
            "INTERPOSER_PDK_ROOT": str(in_use.root)} if in_use else {}))
    return path.read_bytes()


def names(content):
    data = yaml.safe_load(content)
    interposer, = [c for c in data["components"] if c["id"] == "interposer"]
    return (data["interposer"]["adapter"], interposer.get("technology"),
            {ident: entry["layer_properties"]
             for ident, entry in (data.get("technologies") or {}).items()})


def test_the_names_are_the_packages(tmp_path, source, capsys):
    """The board needs no variable, and one that says the same changes nothing."""
    kit = package(tmp_path / "kit")
    entry = {"my_kit": "${INTERPOSER_PDK_ROOT}/" + SHEET}
    for variables in ({}, {"INTERPOSER_LYP": str(tmp_path / "kit" / SHEET),
                           "INTERPOSER_ADAPTER": "my_adapter"}):
        board = source(**variables)
        assert names(written(board, kit, tmp_path / "a")) == ("my_adapter", "my_kit", entry)
        assert resolved(board, kit).note == ""
    assert "INTERPOSER_LYP" not in capsys.readouterr().err


OWN_SHEET = {"INTERPOSER_LYP": "${INTERPOSER_PDK_ROOT}/" + SHEET}


@pytest.mark.parametrize("variables", [
    {}, OWN_SHEET, {"INTERPOSER_ADAPTER": "own_adapter"},
    {**OWN_SHEET, "INTERPOSER_ADAPTER": "own_adapter"}])
def test_intm4tm2_is_written_as_without_a_package(tmp_path, source, variables):
    """What the exporter in C++ writes, which knows no package, for IntM4TM2's packages
    that state no adapter or its own."""
    without = written(source(**variables), None, tmp_path / "without")
    adapter = variables.get("INTERPOSER_ADAPTER", "intm4tm2")
    sheet = variables.get("INTERPOSER_LYP")
    assert names(without) == (adapter, "intm4tm2" if sheet else None,
                              {"intm4tm2": sheet} if sheet else {})
    for version, stated in (("1.0", None), ("1.5", "intm4tm2")):
        own = package(tmp_path / version, "intm4tm2", version=version, adapter=stated)
        assert written(source(**variables), own, tmp_path / "with") == without


@pytest.mark.parametrize("ident", ["my_kit", "intm4tm2"])
@pytest.mark.parametrize("variables", [{}, OWN_SHEET])
def test_a_package_of_2_0_names_its_layer_sheet(tmp_path, source, ident, variables):
    """IntM4TM2's too: its exception ends with its packages of 1.x."""
    kit = package(tmp_path / "kit", ident)
    assert names(written(source(**variables), kit, tmp_path / "a")) == (
        "my_adapter", ident, {ident: "${INTERPOSER_PDK_ROOT}/" + SHEET})


def test_intm4tm2s_package_without_an_adapter_leaves_the_boards(tmp_path, source):
    own = package(tmp_path / "i", "intm4tm2", version="1.0", adapter=None)
    assert resolved(source(), own).adapter == "intm4tm2"
    named = resolved(source(INTERPOSER_ADAPTER="own_adapter"), own)
    assert (named.adapter, named.note) == ("own_adapter", "")


@pytest.mark.parametrize("ident, version", [
    ("my_kit", "1.0"), ("my_kit", "2.0"), ("intm4tm2", "2.0")])
@pytest.mark.parametrize("variables", [{}, {"INTERPOSER_ADAPTER": "own_adapter"}])
def test_a_package_that_has_to_say_its_adapter_and_does_not_is_refused(
        tmp_path, source, ident, version, variables):
    kit = package(tmp_path / "kit", ident, version=version, adapter=None)
    with pytest.raises(carrier_names.NamesRefused) as refused:
        resolved(source(**variables), kit)
    assert str(refused.value) == (
        "The interposer package %s (%s) does not say which adapter the assembly check takes "
        "for it. The adapter gives the check its layers, and without a name the check would "
        "use the ones of IntM4TM2. State the id of its adapter as adapters.interposer in the "
        "package's libs.tech/adk/technology.json, then export again." % (ident, kit.root))


@pytest.mark.parametrize("version", ["1.5", "2.0"])
def test_another_adapter_than_the_packages_is_refused(tmp_path, source, version):
    kit = package(tmp_path / "kit", version=version)
    with pytest.raises(carrier_names.NamesRefused) as refused:
        resolved(source(INTERPOSER_ADAPTER="intm4tm2"), kit)
    assert str(refused.value) == (
        "A text variable of the board cannot be used: INTERPOSER_ADAPTER is intm4tm2, and the "
        "interposer package my_kit (%s) states the adapter my_adapter. The assembly check takes "
        "its layers from the adapter, so it would check for another interposer. Remove the "
        "variable, or set it to my_adapter. If the board is for another interposer, set "
        "INTERPOSER_PDK_ROOT to the package of that one instead.\nThen export again." % kit.root)


def test_intm4tm2s_package_under_another_id_takes_its_own_adapter(tmp_path, source):
    kit = package(tmp_path / "kit", version="1.5", adapter="intm4tm2")
    for variables in ({}, {"INTERPOSER_ADAPTER": "intm4tm2"}):
        assert resolved(source(**variables), kit).adapter == "intm4tm2"


def test_intm4tm2s_package_of_1_x_keeps_the_boards_adapter_and_says_so(tmp_path, source):
    kit = package(tmp_path / "kit", "intm4tm2", version="1.5")
    board = source(INTERPOSER_ADAPTER="own_adapter")
    own = resolved(board, kit)
    assert own.adapter == "own_adapter"
    assert own.note == (
        "The interposer adapter is own_adapter, from the board's text variable "
        "INTERPOSER_ADAPTER. The interposer package intm4tm2 (%s) states my_adapter. The "
        "board's value is used, because the package is of schema_version 1.5. With a package "
        "of 2.0 or later such a board is refused." % kit.root)
    # That a board can say it ends with the package, by its version alone.
    with pytest.raises(carrier_names.NamesRefused, match="^A text variable of the board"):
        resolved(board, package(tmp_path / "next", "intm4tm2", version="2.0"))


#: What a refusal says for each way to give a layer sheet, with the path given, the
#: package's folder and the package's own sheet to fill in.
OF_A_VARIABLE = (
    "%s names the layer file {given}, and the interposer package my_kit ({root}) has its own, "
    "{own}. %s Remove the variable: the export then uses the package's file. If the board is "
    "for another interposer, set INTERPOSER_PDK_ROOT to the package of that one instead.\n"
    "Then export again.")
SAID = {
    "board": OF_A_VARIABLE % (
        "A text variable of the board cannot be used: INTERPOSER_LYP",
        "The .chiplet could show this interposer with the layers of another."),
    "environment": OF_A_VARIABLE % (
        "INTERPOSER_LYP of the environment",
        "The layers of another interposer do not fit this one."),
    "export": (
        "The layer file {given} is not the one of the interposer package my_kit ({root}), "
        "{own}. The layout takes its layer numbers from this file, so pads and wires could be "
        "drawn on other layers. Use the file of the package. If the design is for another "
        "interposer, set INTERPOSER_PDK_ROOT to the package of that one instead.\n"
        "Then export again."),
    "system": (
        "The system file names the layer file {given} for its interposer, and the interposer "
        "package my_kit ({root}) has its own, {own}. The .chiplet could show this interposer "
        "with the layers of another. In the system file, name the package's file in the entry "
        "my_kit under technologies, or remove layer_properties from it. If the design is for "
        "another interposer, set INTERPOSER_PDK_ROOT to the package of that one instead.\n"
        "Then export again."),
    "chiplet": (
        "The .chiplet names the layer file {given} for its interposer, and the interposer "
        "package my_kit ({root}) has its own, {own}. A viewer could show this interposer with "
        "the layers of another. Write the .chiplet again with this package. If the design is "
        "for another interposer, set INTERPOSER_PDK_ROOT to the package of that one instead.\n"
        "Then export again."),
}


@pytest.fixture
def with_sheet(source, monkeypatch):
    """A function: the names of an export that is given the layer sheet ``path`` in ``way``."""
    def make(way, path, in_use, *, folder=""):
        env = {"INTERPOSER_PDK_ROOT": str(in_use.root),
               **({"INTERPOSER_LYP": path} if way == "environment" else {})}
        if way == "chiplet":
            monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(in_use.root))
            handed = {"technologies": {in_use.id: {"layer_properties": path}}}
            carrier_names.check_chiplet(handed, in_use, folder=folder)
            # With a system file the entry comes from there, and this one is not used.
            carrier_names.check_chiplet({"technologies": {in_use.id: {
                "layer_properties": "/no/such.lyp"}}}, in_use, with_system=True)
            return resolved(source(), in_use, env=env)
        if way == "system":
            monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(in_use.root))
            sheet = carrier_names.sheet_of_system(path, in_use, folder=folder)
            return carrier_names.Names(in_use.id, "", sheet)
        return resolved(source(**({"INTERPOSER_LYP": path} if way == "board" else {})), in_use,
                        env=env, sheet_given=path if way == "export" else "", folder=folder)
    return make


@pytest.mark.parametrize("way", SAID)
def test_another_layer_sheet_than_the_packages_is_refused(tmp_path, with_sheet, way):
    kit = package(tmp_path / "kit")
    other = tmp_path / "other.lyp"
    own = Path(kit.root) / SHEET
    # A file that is not there, one of other layers, and one of the same names in which the
    # top metal has another number.
    for content in (None, "<layer-properties/>", own.read_text().replace("126/0", "134/0")):
        if content:
            assert content != own.read_text()
            other.write_text(content)
        with pytest.raises(carrier_names.NamesRefused) as refused:
            with_sheet(way, str(other), kit)
        assert str(refused.value) == SAID[way].format(given=other, root=kit.root, own=own)
    # IntM4TM2 too: a variable forgotten in the shell would change the layer numbers of its
    # layout without a word.
    own = package(tmp_path / "i", "intm4tm2", version="1.5", adapter="intm4tm2")
    with pytest.raises(carrier_names.NamesRefused):
        with_sheet(way, str(other), own)


def test_an_export_without_a_package_takes_any_layer_sheet(source):
    given = resolved(source(INTERPOSER_LYP="/pdk/other.lyp"), None,
                     env={"INTERPOSER_LYP": "/pdk/third.lyp"}, sheet_given="/pdk/fourth.lyp")
    assert given.technologies == {"intm4tm2": "/pdk/other.lyp"}


def test_the_sheet_of_an_intm4tm2_board_is_written_as_the_board_has_it(tmp_path, with_sheet):
    own = package(tmp_path / "i", "intm4tm2", version="1.5", adapter="intm4tm2")
    assert with_sheet("export", "", own).technologies == {}
    named = "${INTERPOSER_PDK_ROOT}/" + SHEET
    assert with_sheet("board", named, own).technologies == {"intm4tm2": named}


def test_the_sheet_a_system_file_names_for_intm4tm2_is_written_as_there(
        tmp_path, with_sheet):
    own = package(tmp_path / "i", "intm4tm2", version="1.5", adapter="intm4tm2")
    (tmp_path / "copy.lyp").write_bytes((Path(own.root) / SHEET).read_bytes())
    for value, wanted in (("", ""), (str(tmp_path / "copy.lyp"),) * 2,
                          ("copy.lyp", "${INTERPOSER_PDK_ROOT}/" + SHEET)):
        assert with_sheet("system", value, own, folder=str(tmp_path)).layer_sheet == wanted


@pytest.mark.parametrize("ident, version", [("my_kit", "2.0"), ("intm4tm2", "1.5")])
def test_a_handed_chiplet_names_the_technology_in_use(tmp_path, ident, version):
    """Or none, as the exporter in C++ writes a board without a layer sheet."""
    kit = package(tmp_path / "kit", ident, version=version)

    def check(technology, **given):
        carrier_names.check_chiplet({"components": [
            {"id": "U1", "type": "die", "technology": "sg13g2"},
            {"id": "interposer", "type": "interposer", "technology": technology}]}, kit, **given)

    for technology in (None, ident):
        check(technology)
    check("other", with_system=True)
    with pytest.raises(carrier_names.NamesRefused, match=(
            "^CARRIER_UNSUPPORTED_TECHNOLOGY: the .chiplet says the carrier's technology is "
            "'other', but INTERPOSER_PDK_ROOT holds the package '%s'" % ident)):
        check("other")


@pytest.mark.parametrize("way", SAID)
def test_a_copy_of_the_packages_sheet_and_a_path_with_its_root_are_taken(tmp_path, with_sheet, way):
    kit = package(tmp_path / "kit")
    copy = tmp_path / "copy.lyp"
    copy.write_bytes((Path(kit.root) / SHEET).read_bytes())
    for value in (str(copy), "${INTERPOSER_PDK_ROOT}/" + SHEET):
        assert with_sheet(way, value, kit).layer_sheet == (
            "${INTERPOSER_PDK_ROOT}/" + SHEET)
    with pytest.raises(carrier_names.NamesRefused, match=r"file \$\{NO_SUCH_ROOT\}/a.lyp"):
        with_sheet(way, "${NO_SUCH_ROOT}/a.lyp", kit)


@pytest.mark.parametrize("way", ["board", "system", "chiplet"])
@pytest.mark.parametrize("written", ["carrier.lyp", "../carrier.lyp"])
def test_a_relative_path_starts_at_the_folder_of_its_file(
        tmp_path, with_sheet, monkeypatch, way, written):
    """Of the .chiplet for the board, which need not exist yet, of the system file, and of a
    .chiplet handed to the worker."""
    kit = package(tmp_path / "kit")
    monkeypatch.chdir(tmp_path)
    copy = (tmp_path / "work/out" / written).resolve()
    copy.parent.mkdir(parents=True)
    copy.write_bytes((Path(kit.root) / SHEET).read_bytes())
    assert (tmp_path / "work/out").exists() is (written == "carrier.lyp")
    with_sheet(way, written, kit, folder="work/out")
    copy.rename(tmp_path / "carrier.lyp")
    with pytest.raises(carrier_names.NamesRefused, match="names the layer file %s" % copy):
        with_sheet(way, written, kit, folder="work/out")


def test_the_environment_of_this_process_counts_when_the_export_changes_none(
        tmp_path, source, monkeypatch):
    kit = package(tmp_path / "kit")
    monkeypatch.setenv("INTERPOSER_LYP", "/pdk/other.lyp")
    with pytest.raises(carrier_names.NamesRefused, match="^INTERPOSER_LYP of the environment"):
        resolved(source(), kit, env=None)


def test_a_path_as_the_packages_adapter_is_refused_as_the_packages(tmp_path, source):
    kit = package(tmp_path / "kit", version="1.5", adapter="../other.drc")
    with pytest.raises(CarrierPackageRefused, match="^PACKAGE_SCHEMA_INVALID: invalid adapter "
                       r"id '../other.drc' \(adapters.interposer of the technology package"):
        resolved(source(), kit)


def test_the_dialog_offers_the_sheet_of_the_package(tmp_path, monkeypatch):
    kit = package(tmp_path / "kit")
    other = tmp_path / "other.lyp"
    other.write_text("<layer-properties/>")
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(kit.root))
    monkeypatch.setenv("INTERPOSER_LYP", str(other))
    assert orchestrator.discover_interposer_lyp() == os.path.join(str(kit.root), SHEET)
    own = package(tmp_path / "intm4tm2", "intm4tm2", version="1.5", adapter="intm4tm2")
    monkeypatch.setenv("INTERPOSER_PDK_ROOT", str(own.root))
    assert orchestrator.discover_interposer_lyp() == os.path.join(str(own.root), SHEET)
    # The interposer the dialog names counts, not the one found first.
    assert orchestrator.discover_interposer_lyp(root=str(kit.root)) == os.path.join(
        str(kit.root), SHEET)
