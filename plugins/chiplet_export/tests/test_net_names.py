# SPDX-License-Identifier: GPL-3.0-or-later
"""The design's net names in the layout, and the wires against the devices.

The devices are drawn from tests/fixtures/terminal_package, whose metals are
the ones the routed_t03 fixture draws on. What a layout must hold is computed
here from the design's files and the sizes that package draws, never from the
wires. What the export refuses, it refuses with no file left.
"""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

db = pytest.importorskip("klayout.db")
yaml = pytest.importorskip("yaml")

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
for folder in (PLUGIN_ROOT, PLUGIN_ROOT.parent):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import hyp_to_gds as h  # noqa: E402
from chiplet_export import carrier_devices, net_names  # noqa: E402
from chiplet_export.pipeline.orchestrator import ExportOptions, build_cli_args  # noqa: E402

from .conftest import use_sibling_checkouts  # noqa: E402
from .routed_t03_stage import DIES, INPUTS, IO_PADS  # noqa: E402
from .test_carrier_record import LYP, Case  # noqa: E402
from .test_routed_export import _cli, _routed_argv, no_kicad  # noqa: E402,F401

PACKAGE = Path(__file__).parent / "fixtures" / "terminal_package"
LIBRARY = {"module": "python/terminal_devices/__init__.py", "path": []}
TEXT = {"TopMetal1": (126, 25), "TopMetal2": (134, 25)}
CAP, RES = {"w": 10, "l": 5}, {"w": 4, "l": 20}

#: Two equal capacitors turned 90 and 270 on different nets, a resistor, two
#: capacitors joined by a net without a die pad, and one on no net.
DEVICES = [("C1", "cap_cmim", CAP, [600, 200], 90), ("C2", "cap_cmim", CAP, [650, 200], 270),
           ("R1", "tfr", RES, [700, 200], None), ("C3", "cap_cmim", CAP, [750, 200], None),
           ("C4", "cap_cmim", CAP, [800, 200], None), ("C5", "cap_cmim", CAP, [850, 200], 180)]
ENDS = [("VDD", "C1", "PLUS"), ("VSS", "C1", "MINUS"), ("U1_ext[0]", "C2", "PLUS"),
        ("VSS", "C2", "MINUS"), ("VDD", "R1", "PLUS"), ("U2_ext[1]", "R1", "MINUS"),
        ("VDD", "C4", "PLUS"), ("mid", "C4", "MINUS"), ("mid", "C5", "PLUS"),
        ("VSS", "C5", "MINUS")]
#: (net, component, pad_index, x, y); two pads of a rail on one die, and a
#: place beside the manufacturing grid.
BUMPS = [("VSS", "U1", 7, 1280.0, 177.561), ("VSS", "U1", 8, 1290.0, 177.56),
         ("VDD", "U1", 2, 780.0, 875.0), ("U1_ext[0]", "U1", 0, 485.0, 630.0),
         ("lane0", "U1", 3, 1075.0, 528.0), ("lane0", "U2", 0, 1488.0, 528.0)]
#: Of each terminal the middle, from the device's centre, unturned, in um.
MIDDLES = {("cap_cmim", "PLUS"): (-2.0, 0.0), ("cap_cmim", "MINUS"): (6.6, 0.0),
           ("tfr", "PLUS"): (0.0, -12.0), ("tfr", "MINUS"): (0.0, 12.0)}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Wired(Case):
    """A Case whose devices are on nets, with its bumps file and its wires."""

    def __init__(self, tmp_path, package, devices=DEVICES, ends=ENDS):
        super().__init__(tmp_path, package, devices, PACKAGE, LIBRARY)
        self.bumps = tmp_path / "bumps.json"
        self.bumps_data = {
            "format": "interposer_pnr.bumps", "version": 1,
            "bumps": [{"net": net, "component": die, "pad_index": pad, "x_um": x, "y_um": y}
                      for net, die, pad, x, y in BUMPS]}
        self.wires, self.vias, self.board_names = [], [], {}
        for end in ends:
            self.connect(*end)

    def connect(self, net, device, terminal, wire=True, layer="TopMetal1"):
        nets = self.design_data["netlist"]["nets"]
        if net not in [n["name"] for n in nets]:
            nets.append({"name": net, "connections": []})
        next(n for n in nets if n["name"] == net)["connections"].append(
            {"component": device, "pin": terminal, "layer": layer})
        if wire:
            x, y = self.middle(device, terminal)
            self.wires.append((net, "TopMetal1", x, y, x, y + 0.5))

    def middle(self, device, terminal):
        entry = self.placed[device]
        x, y = MIDDLES[entry["device"], terminal]
        for _ in range(entry["rotation"]["z"] // 90):
            x, y = -y, x
        return entry["position"]["x"] + x, entry["position"]["y"] + y

    def edit(self, document):
        document["inputs"]["bumps"]["sha256"] = sha256(self.bumps)
        nets = {net["name"]: net for net in document["nets"]}
        for net, *_ in self.wires + self.vias:
            if net not in nets:
                nets[net] = dict(copy.deepcopy(document["nets"][0]), name=net, board_name=net,
                                 segments=[], vias=[], drawn=[])
                document["nets"].append(nets[net])
        for net, layer, x0, y0, x1, y1 in self.wires:
            nets[net]["segments"].append({"layer": layer, "width": 2.0, "x0": x0, "y0": y0,
                                          "x1": x1, "y1": y1})
        for net, bottom, x, y in self.vias:
            top, name, cut, edge = {"TopMetal1": ("TopMetal2", "TopVia2_C", 0.9, 0.5),
                                    "Metal5": ("TopMetal1", "TopVia1_C", 0.42, 0.42)}[bottom]
            via = {"bottom_layer": bottom, "top_layer": top, "via": name, "x": x, "y": y}
            nets[net]["vias"].append(dict(via, size=None))
            nets[net]["drawn"].append(dict(via, cut=cut, enclosure=edge, k=1, pitch=None,
                                           pad=[cut + 2 * edge] * 2))
        for net, name in self.board_names.items():
            nets[net]["board_name"] = name

    def run(self, with_bumps=True, **options):
        self.bumps.write_text(self.bumps_data if isinstance(self.bumps_data, str)
                              else json.dumps(self.bumps_data))
        if with_bumps:
            options.setdefault("bumps_json", str(self.bumps))
        return super().run(edit=options.pop("edit", self.edit), **options)

    def expected(self, io_pads=()):
        """(net, metal, x, y) of every name, from the design's files alone."""
        names = {(net, "TopMetal2", x, round(round(y / 0.005) * 0.005, 3))
                 for net, _die, _pad, x, y in BUMPS}
        names |= {(pad["net"], "TopMetal2", pad["x_um"], pad["y_um"]) for pad in io_pads}
        for net in self.design_data["netlist"]["nets"]:
            for end in net["connections"]:
                if end["component"] in self.placed:
                    names.add((net["name"], "TopMetal1",
                               *self.middle(end["component"], end["pin"])))
        return {(net, metal, round(x * 1000), round(y * 1000)) for net, metal, x, y in names}

    def names(self, name="carrier.gds"):
        return names(self.read(name))

    def refused_saying(self, capsys, *parts, **options):
        """Refused, with one line that holds all ``parts``, and nothing left."""
        capsys.readouterr()
        assert self.run(**options) is False
        said = capsys.readouterr().err
        assert any(all(part in line for part in parts) for line in said.splitlines()), said
        assert list(self.layout.iterdir()) == []
        return said


def names(layout, top="INTERPOSER"):
    """The texts of the top cell itself on the layers of net names."""
    found = []
    for metal, pair in TEXT.items():
        index = layout.find_layer(*pair)
        if index is not None:
            found += [(shape.text.string, metal, shape.text.x, shape.text.y)
                      for shape in layout.cell(top).shapes(index).each() if shape.is_text()]
    assert len(found) == len(set(found))
    return set(found)


@pytest.fixture
def wired(tmp_path, attach_frame_pdk):
    return lambda *args, **kwargs: Wired(tmp_path, attach_frame_pdk, *args, **kwargs)


# --- the names ----------------------------------------------------------------

def test_the_layout_holds_the_names_of_the_design(wired, capsys):
    made = wired()
    assert made.run(with_chiplets=True, complete_output_path=str(
        made.layout / "complete.gds")), capsys.readouterr().err
    assert made.names() == made.expected()
    complete = made.read("complete.gds")
    top, = complete.top_cells()
    assert names(complete, top.name) >= made.expected()
    report = json.loads((made.layout / "carrier_net_names.json").read_text())
    assert report == {
        "schema": "adk-net-names", "version": "1.0.0",
        "layout": {"sha256": sha256(made.layout / "carrier.gds")}, "nets": 6,
        "names": [{"layer": "TopMetal1", "kind": "device_terminal", "count": 10},
                  {"layer": "TopMetal2", "kind": "bump", "count": 6}]}


def sibling(name):
    """The checkout the variable ``name`` stands for; without one the case is skipped."""
    use_sibling_checkouts(name)
    root = h._discover_path_var(name)
    if root is None:
        pytest.skip("no sibling: %s is not found" % name)
    return Path(root)


@pytest.fixture
def on_the_pdk(tmp_path):
    """The case with the interposer PDK's own pads, and what draws them."""
    sibling("INTERCONNECT_PDK_ROOT")
    return Wired(tmp_path, sibling("INTERPOSER_PDK_ROOT")), dict(
        io_pads_json=str(IO_PADS), connection_type="cupillar_opt1", pad_locations={
            die: str(INPUTS / "pins" / ("%s.pins.json" % name)) for die, name in DIES.items()})


@pytest.mark.needs_sibling_sources
def test_the_names_stand_beside_drawn_landings_and_io_pads(on_the_pdk, capsys):
    made, pads_drawn = on_the_pdk
    assert made.run(**pads_drawn), capsys.readouterr().err
    pads = json.loads(IO_PADS.read_text())["io_pads"]
    assert len(pads) == 6
    assert made.names() == made.expected(pads)
    assert [cell.name for cell in made.read().each_cell() if cell.name.startswith("CUPILLARS_")]


def test_every_name_lies_on_metal_of_its_layer(wired, capsys):
    """A name off the metal names nothing."""
    made = wired()
    assert made.run(), capsys.readouterr().err
    layout = made.read()
    metal = db.Region(layout.top_cell().begin_shapes_rec(layout.layer(126, 0))).merged()
    on = [name for name in made.names() if name[1] == "TopMetal1"]
    assert len(on) == 10
    for _net, _metal, x, y in on:
        assert not metal.interacting(db.Region(db.Box(x - 1, y - 1, x + 1, y + 1))).is_empty()


def test_the_names_are_the_designs_when_the_board_has_others(wired, capsys):
    """A drawing that renames nets renames none in the layout."""
    made = wired()
    made.board_names = {"VDD": "SUPPLY", "mid": "Net-(C4-Pad2)"}
    assert made.run(), capsys.readouterr().err
    assert made.names() == made.expected()


def test_a_moved_wire_changes_no_name(wired, capsys):
    """The LVS finds a wire on the wrong pad only if the pad keeps its name."""
    made = wired()
    made.wires = [wire if wire[0] != "VDD" else ("VDD", "TopMetal1", 500, 150 + i, 501, 150 + i)
                  for i, wire in enumerate(made.wires)]
    assert made.run(), capsys.readouterr().err
    assert made.names() == made.expected()


def test_the_order_of_the_bumps_changes_nothing(attach_frame_pdk, tmp_path, capsys):
    layouts = []
    for turn in (1, -1):
        folder = tmp_path / str(turn)
        folder.mkdir()
        made = Wired(folder, attach_frame_pdk)
        made.bumps_data["bumps"] = made.bumps_data["bumps"][::turn]
        assert made.run(), capsys.readouterr().err
        layout = made.read()
        layouts.append([(s.text.string, s.text.x, s.text.y) for pair in TEXT.values()
                        for s in layout.top_cell().shapes(layout.layer(*pair)).each()])
    assert layouts[0] == layouts[1] != []


def test_a_bumps_file_with_shapes_gives_the_same_names(wired, capsys):
    """The second format says the shape of a landing that is no circle."""
    made = wired()
    made.bumps_data["format"] = "interposer_pnr.bumps_shaped"
    for bump in made.bumps_data["bumps"]:
        bump.update(landing_um=80.0, landing_shape="square")
    assert made.run(), capsys.readouterr().err
    assert made.names() == made.expected()


def test_a_design_with_no_device_on_a_net_gets_no_name(wired, capsys):
    made, layouts = wired(ends=()), []
    for given in (False, True):
        assert made.run(with_bumps=given), capsys.readouterr().err
        assert made.names() == set()
        assert not (made.layout / "carrier_net_names.json").exists()
        layouts.append(made.read())
    assert db.LayoutDiff().compare(*layouts)


def test_the_report_of_an_earlier_export_does_not_stay(wired, capsys):
    made = wired()
    assert made.run(), capsys.readouterr().err
    report = made.layout / "carrier_net_names.json"
    assert report.exists()
    for net in made.design_data["netlist"]["nets"]:
        net["connections"] = [end for end in net["connections"]
                              if end["component"] not in made.placed]
    assert made.run(), capsys.readouterr().err
    assert made.names() == set() and not report.exists()


def test_a_report_that_cannot_be_written_fails_the_export(wired, capsys):
    made = wired()
    (made.layout / "carrier_net_names.json").mkdir()
    assert made.run() is False
    assert "could not write the net names report" in capsys.readouterr().err
    assert not (made.layout / "carrier_via_check.json").exists()


def test_a_net_named_with_a_number_is_known_by_its_text(wired, capsys):
    """YAML reads the name 5 as a number; the bumps file holds it as text."""
    made = wired()
    made.design_data["netlist"]["nets"].append({"name": 5, "connections": []})
    made.bumps_data["bumps"][0]["net"] = "5"
    assert made.run(), capsys.readouterr().err
    assert "5" in {name[0] for name in made.names()}


def test_a_connection_of_another_form_connects_nothing(wired, capsys):
    made = wired([], ())
    made.design_data["netlist"]["nets"].append({"name": "x", "connections": [None, "U1.1"]})
    assert made.run(given=False, with_bumps=False), capsys.readouterr().err


def test_the_io_pads_get_the_names_of_their_nets():
    design = {"netlist": {"nets": [{"name": "VDD"}, {"name": "IN"}]}}
    pads = [{"ref": "J1", "net": "IN", "x_um": 1.0, "y_um": 2.001},
            {"ref": "J2", "net": "", "x_um": 3.0, "y_um": 2.0},
            {"ref": "J3", "net": "None", "x_um": 4.0, "y_um": 2.0}]
    wired = net_names.Wired({}, [])
    assert net_names.collect(design, "d", wired, {}, pads, "TopMetal2", dbu=0.001, grid=5) == [
        net_names.Name("TopMetal2", "IN", 1000, 2000, "io_pad")]
    pads[1]["net"] = "Net-(J2-Pad1)"
    with pytest.raises(net_names.NamesRefused, match=r"I/O pad J2 is on net Net-\(J2-Pad1\)"):
        net_names.collect(design, "d", wired, {}, pads, "TopMetal2", dbu=0.001, grid=5)


def test_the_name_of_a_bent_terminal_lies_on_it():
    bent = db.Region(db.Polygon([db.Point(*p) for p in (
        (0, 0), (0, 10000), (10000, 10000), (10000, 9000), (1000, 9000), (1000, 0))]))
    point = net_names._point_on(bent, 5)
    assert not bent.interacting(db.Region(db.Box(point, point + db.Vector(1, 1)))).is_empty()
    assert point.x % 5 == point.y % 5 == 0
    assert net_names._point_on(db.Region(db.Box(1, 1, 4, 4)), 5) is None


def test_the_layers_are_the_ones_the_sheet_names():
    sheet = h.LayerMap(LYP)
    assert net_names.layers(sheet, ["Metal4", "Metal5", "TopMetal1", "TopMetal2"]) == {
        "Metal4": (50, 25), "Metal5": (67, 25), "TopMetal1": (126, 25), "TopMetal2": (134, 25)}
    del sheet.layers["TopMetal1:text"]
    with pytest.raises(net_names.NamesRefused, match="names no TopMetal1.text"):
        net_names.layers(sheet, ["TopMetal1"])


@pytest.mark.needs_sibling_sources
def test_the_layers_are_the_ones_the_router_names():
    """The PDK's layer sheet and its routing technologies agree on them."""
    root = sibling("INTERPOSER_PDK_ROOT")
    manifest = json.loads((root / "libs.tech/adk/technology.json").read_text())
    sheet = h.LayerMap(str(root / manifest["layer_properties"]["lyp"]))
    for variant in manifest["routing"]["variants"].values():
        layers = json.loads((root / variant["path"]).read_text())["gds_layermap"]
        named = {metal: tuple(map(int, pairs["NAME"].split("/")))
                 for metal, pairs in layers.items()
                 if isinstance(pairs, dict) and "NAME" in pairs and metal in sheet.layers}
        assert len(named) >= 4
        assert net_names.layers(sheet, named) == named


# --- the wires and vias against the devices -----------------------------------

def test_exchanged_wires_are_refused(wired, capsys):
    made = wired()
    plus, minus = made.wires[:2]
    made.wires[:2] = [(minus[0], *plus[1:]), (plus[0], *minus[1:])]
    said = made.refused_saying(capsys, "wire or pad of net VSS touches the terminal PLUS of the "
                               "device C1 on TopMetal1, which is on net VDD")
    assert "wire or pad of net VDD touches the terminal MINUS of the device C1" in said


def test_a_wire_of_a_third_net_is_refused_without_any_via(wired, capsys):
    made = wired()
    x, y = made.middle("C2", "PLUS")
    made.wires.append(("lane0", "TopMetal1", x, y - 3, x, y - 4))

    def edit(document):
        made.edit(document)
        for net in document["nets"]:
            net["vias"], net["drawn"] = [], []
    made.refused_saying(capsys, "net lane0 touches the terminal PLUS of the device C2",
                        "which is on net U1_ext[0] (Net-(J1-Pad1) on the board)", edit=edit)


def test_a_wire_on_an_open_terminal_is_refused(wired, capsys):
    made = wired()
    x, y = made.middle("C3", "PLUS")
    made.wires.append(("VDD", "TopMetal1", x, y, x, y + 1))
    made.refused_saying(capsys, "net VDD touches the terminal PLUS of the device C3",
                        "which is on no net")


def test_the_fault_is_found_when_the_board_has_other_names(wired, capsys):
    made = wired()
    made.board_names = {"VDD": "SUPPLY"}
    x, y = made.middle("C1", "PLUS")
    made.wires.append(("lane0", "TopMetal1", x, y - 3, x, y - 4))
    made.refused_saying(capsys, "net lane0 touches the terminal PLUS",
                        "which is on net VDD (SUPPLY on the board)")


def test_a_net_without_wires_owns_no_wire(wired, capsys):
    """Its terminal is held against every wire."""
    made = wired(ends=[("VDD", "C1", "PLUS")])
    made.connect("alone", "C2", "PLUS", wire=False)
    assert made.run(), capsys.readouterr().err
    x, y = made.middle("C2", "PLUS")
    made.wires.append(("VDD", "TopMetal1", x, y, x, y - 1))
    for path in made.layout.iterdir():
        path.unlink()
    made.refused_saying(capsys, "net VDD touches the terminal PLUS of the device C2",
                        "which is on net alone")


@pytest.mark.parametrize("gap, touches", [(0, True), (0.005, False)])
def test_a_wire_touches_where_only_the_edges_or_the_corners_meet(wired, capsys, gap, touches):
    made = wired([("C3", "cap_cmim", {"w": 10, "l": 10}, [750, 200], None)], ())
    made.connect("VDD", "C3", "PLUS", wire=False)
    x, y = made.middle("C3", "PLUS")
    # The terminal ends 5 um from its middle, the wire 1 um around its own.
    x, y = x + 6 + gap, y + 6 + gap
    made.wires.append(("lane0", "TopMetal1", x, y, x, y + 6))
    if touches:
        made.refused_saying(capsys, "net lane0 touches the terminal PLUS of the device C3")
    else:
        assert made.run(), capsys.readouterr().err


def test_a_wire_on_the_plate_below_a_terminal_is_refused(wired, capsys):
    made = wired([("C3", "cap_cmim", {"w": 10, "l": 10}, [750, 200], None)], ())
    made.connect("VDD", "C3", "PLUS", wire=False)
    x, y = made.middle("C3", "PLUS")
    made.wires.append(("VDD", "Metal5", x, y, x, y + 1))
    made.refused_saying(capsys, "net VDD touches metal of the device C3 on Metal5")


def test_a_via_at_the_minimum_space_from_a_device_is_drawn(wired, capsys):
    made = wired([("C3", "cap_cmim", {"w": 10, "l": 10}, [750, 200], None)], ())
    made.connect("VDD", "C3", "PLUS", wire=False)
    x, y = made.middle("C3", "PLUS")
    made.vias.append(("lane0", "TopMetal1", x - 5 - 1.64 - 0.95, y))
    assert made.run(), capsys.readouterr().err


def test_a_fault_between_two_nets_is_said_beside_one_at_a_device(wired, capsys):
    made = wired()
    x, y = made.middle("C3", "PLUS")
    made.wires += [("VDD", "TopMetal1", x, y, x, y + 1), ("VDD", "TopMetal1", 300, 40, 300, 41)]
    made.vias.append(("lane0", "TopMetal1", 300, 40))
    said = made.refused_saying(capsys, "net VDD touches the terminal PLUS of the device C3")
    assert "touches net VDD on TopMetal1" in said


@pytest.mark.parametrize("net, bottom, offset, parts", [
    ("lane0", "TopMetal1", 0, ("touches the terminal PLUS of the device C3",)),
    ("lane0", "Metal5", 0, ("touches metal of the device C3 on Metal5",)),
    # The pad is 1.9 um wide and PLUS ends at 5 um: 1.05 um, and the rule asks for 1.64.
    ("lane0", "TopMetal1", 7.0, ("is 1.050 um away from the terminal PLUS of the device C3",
                                 "asks for at least 1.64 um")),
    # The net's own via, down to the plate under PLUS.
    ("VDD", "Metal5", 0, ("touches metal of the device C3 on Metal5",
                          "that belongs to no terminal")),
])
def test_a_via_on_a_device_is_refused(wired, capsys, net, bottom, offset, parts):
    made = wired([("C3", "cap_cmim", {"w": 10, "l": 10}, [750, 200], None)], ())
    made.connect("VDD", "C3", "PLUS", wire=False)
    x, y = made.middle("C3", "PLUS")
    made.vias.append((net, bottom, x, y + offset))
    said = made.refused_saying(capsys, "In the layout, the via of net %s" % net, *parts)
    assert "touches net" not in said and "um from net" not in said


def test_metal_without_a_net_on_a_device_is_refused(wired, capsys, monkeypatch):
    """A pad that no pin and no wire names is copper all the same."""
    made = wired()
    x, y = made.middle("C3", "PLUS")
    drawn = h.GDSGenerator.add_carrier_devices

    def and_a_pad(self, drawing):
        drawn(self, drawing)
        self.top_cell.shapes(self.layout.layer(126, 0)).insert(db.DBox(x, y, x + 2, y + 20))
    monkeypatch.setattr(h.GDSGenerator, "add_carrier_devices", and_a_pad)
    made.refused_saying(capsys, "wire or pad without a net touches the terminal PLUS",
                        "the device C3")


def test_the_nets_own_via_on_its_terminal_is_drawn(wired, capsys):
    made = wired([("C3", "cap_cmim", {"w": 10, "l": 10}, [750, 200], None)],
                 [("VDD", "C3", "PLUS")])
    made.vias.append(("VDD", "TopMetal1", *made.middle("C3", "PLUS")))
    assert made.run(), capsys.readouterr().err


def test_a_design_with_no_device_on_a_net_is_not_held_against_them(wired, capsys):
    """Its export is the one it always was: the via check counts the devices
    among the metal it cannot name."""
    made = wired(ends=())
    x, y = made.middle("C3", "PLUS")
    made.wires.append(("VDD", "TopMetal1", x, y, x, y + 1))
    assert made.run(with_bumps=False), capsys.readouterr().err
    report = json.loads((made.layout / "carrier_via_check.json").read_text())
    assert [entry["reason"] for entry in report["not_judged"]].count("pad_not_named") == 1


# --- what is refused before anything is drawn ---------------------------------

def test_a_wired_design_without_the_bumps_is_refused(wired, capsys):
    made = wired()
    made.refused(capsys, net_names.NOT_GIVEN.format(
        chiplet=made.design, ids="C1, C2, C4, C5, R1"), with_bumps=False)


@pytest.mark.parametrize("change", [
    lambda data: data["bumps"].pop(),
    lambda data: data["bumps"][0].update(net="VDD")])
def test_another_bumps_file_is_refused(wired, capsys, monkeypatch, change):
    made = wired()
    monkeypatch.setattr(h.GDSGenerator, "__init__", lambda *_a, **_k: pytest.fail("drawn"))

    def edit(document):
        made.edit(document)
        change(made.bumps_data)
        made.bumps.write_text(json.dumps(made.bumps_data))
    made.refused_saying(capsys, "is not the bumps file the routed geometry was written from",
                        edit=edit)


@pytest.mark.parametrize("data, reason", [
    ("{", "it is not JSON"), ("[]", "its format is not interposer_pnr.bumps or interposer_pnr.bumps_shaped"),
    ({"format": "interposer_pnr.bumps", "version": 2},
     "it has version 2, and this export reads version 1"),
    ({"format": "interposer_pnr.bumps_shaped", "version": 2},
     "it has version 2, and this export reads version 1"),
    ({"format": "interposer_pnr.bumps", "version": 1}, "it has no list of bumps"),
    ({"format": "interposer_pnr.bumps", "version": 1, "bumps": [{"net": "VDD"}]},
     "a bump has no net, component or place"),
    ({"format": "interposer_pnr.bumps", "version": 1, "bumps": [
        {"net": "VDD", "component": "U1", "pad_index": 1, "x_um": x, "y_um": 2} for x in (1, 2)]},
     "the pad 1 of U1 is listed twice"),
    ({"format": "interposer_pnr.bumps", "version": 1, "bumps": [
        {"net": "VDD", "component": "U1", "pad_index": [1], "x_um": 1, "y_um": 2}]},
     "a pad of U1 has no index"),
])
def test_a_file_that_is_no_bumps_file_is_refused(wired, capsys, data, reason):
    made = wired()
    made.bumps_data = data
    made.refused_saying(capsys, "is not a bumps file this export can read", reason)


def test_a_missing_bumps_file_is_refused(wired, capsys):
    made = wired()
    made.refused_saying(capsys, "No such file", bumps_json=str(made.folder / "none.json"))


def test_a_coil_on_a_net_is_refused_by_name(wired, capsys):
    made = wired([("L1", "inductor2", {"w": 4}, [750, 200], None)], ())
    made.connect("VDD", "L1", "LA", wire=False)
    made.refused(capsys, net_names.OTHER_KIND.format(net="VDD", device="L1", kind="inductor2"))


def test_a_terminal_on_two_nets_is_refused(wired, capsys):
    made = wired()
    made.connect("VSS", "C1", "PLUS", wire=False)
    made.refused_saying(capsys, "C1.PLUS is on net", "VDD", "VSS", "A terminal has one net.")


def test_a_terminal_the_record_does_not_hold_is_refused(wired, capsys):
    made = wired()
    del made.device("C1")["terminals"]["PLUS"]
    made.refused_saying(capsys, "The net VDD ends on C1.PLUS", "It holds: MINUS.")


def test_a_terminal_on_another_metal_is_refused(wired, capsys):
    made = wired()
    made.connect("VDD", "C3", "PLUS", wire=False, layer="Metal5")
    made.refused_saying(capsys, "C3.PLUS is on Metal5 in the design and on TopMetal1")


def test_a_bump_on_a_net_the_design_does_not_have_is_refused(wired, capsys):
    made = wired()
    made.bumps_data["bumps"][0]["net"] = "other"
    made.refused_saying(capsys, "The pad 7 of U1 is on net other, which", "does not have")


@pytest.mark.needs_sibling_sources
def test_a_refusal_after_the_pads_are_drawn_leaves_no_report_of_them(on_the_pdk, capsys):
    made, pads_drawn = on_the_pdk
    made.bumps_data["bumps"][0]["net"] = "other"
    made.refused_saying(capsys, "The pad 7 of U1 is on net other, which", **pads_drawn)


# --- the option ---------------------------------------------------------------

def test_the_option_is_only_for_the_routed_path(tmp_path, capsys, no_kicad):  # noqa: F811
    cli = _cli()
    with pytest.raises(SystemExit) as stop:
        cli.main(["--board", "b", "--output-dir", str(tmp_path / "o"), "--bumps", "b.json"])
    assert stop.value.code == 2
    assert "--bumps only with --routed-geometry" in capsys.readouterr().err


def test_a_missing_file_ends_the_command_with_its_own_code(tmp_path, capsys, no_kicad):  # noqa: F811
    missing = str(tmp_path / "none.json")
    assert _cli().main(_routed_argv(tmp_path, extra=("--bumps", missing))) == 2
    assert "bumps file not found: " + missing in capsys.readouterr().err


def test_the_worker_gets_the_option(tmp_path):
    options = ExportOptions(output_dir=str(tmp_path), bumps_json="/run/bumps.json")
    argv = build_cli_args("/w.py", "/b.hyp", "board", options)
    assert argv[argv.index("--bumps") + 1] == "/run/bumps.json"
    assert "--bumps" not in build_cli_args("/w.py", "/b.hyp", "board",
                                           ExportOptions(output_dir=str(tmp_path)))
