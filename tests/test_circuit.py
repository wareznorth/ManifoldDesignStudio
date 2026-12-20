"""Circuit intent survives editing, export, library changes, and invalid input."""
import copy
import csv
import json

import pytest

from manifold_studio import circuit as c


def symbol():
    return {"id": "original:test-valve", "name": "Original two-port test symbol", "category": "Test",
            "primitives": [{"type": "line", "x1": -10, "y1": 0, "x2": 10, "y2": 0},
                           {"type": "circle", "cx": 0, "cy": 0, "r": 5},
                           {"type": "polyline", "points": [[0, 0], [3, 1], [3, -1]],
                            "closed": True, "fill": True}],
            "ports": [{"id": "1", "name": "Inlet", "x": -10, "y": 0},
                      {"id": "2", "name": "Outlet", "x": 10, "y": 0}],
            "sources": [{"title": "Original synthetic fixture"}]}


def design():
    doc = c.CircuitDocument("Original circuit fixture")
    for number, x in enumerate((0, 40, 80), 1):
        doc.add_component("original:test-valve", f"V{number}", symbol(), x=x, y=10)
    return doc


def endpoint(component, port="1"):
    return c.CircuitEndpoint(component.id, port)


def test_component_symbol_snapshots_are_detached_from_library_and_other_instances():
    original = symbol()
    doc = c.CircuitDocument()
    first = doc.add_component(original["id"], "V1", original)
    second = doc.add_component(original["id"], "V2", original)
    original["ports"][0]["x"] = -999
    original["primitives"][2]["fill"] = False
    assert doc.component(first.id).symbol_snapshot["ports"][0]["x"] == -10
    assert doc.component(first.id).symbol_snapshot["primitives"][2]["fill"]
    doc.component(first.id).symbol_snapshot["ports"][0]["x"] = -11
    assert doc.component(second.id).symbol_snapshot["ports"][0]["x"] == -10
    exposed = doc.component(second.id).ports
    exposed[0]["x"] = -200
    assert doc.component(second.id).ports[0]["x"] == -10


def test_move_rotation_and_port_coordinates_follow_dxf_y_up_without_identity_changes():
    doc = design()
    item = doc.components[0]
    before = copy.deepcopy(item.symbol_snapshot)
    assert c.port_position(item, "1") == (-10, 10)
    doc.move_component(item.id, 30, 50)
    doc.rotate_component(item.id)
    moved = doc.component(item.id)
    assert (moved.x, moved.y, moved.rotation) == (30, 50, 90)
    assert c.world_port(moved, "1") == pytest.approx((30, 40))
    assert c.world_port(moved, "2") == pytest.approx((30, 60))
    assert moved.tag == "V1" and moved.symbol_snapshot == before
    assert doc.rotate_component(item.id, -90).rotation == 270
    assert doc.rotate_component(item.id, 450).rotation == 90


def test_wire_connect_inherits_names_and_rejects_contradictory_merge_atomically():
    doc = design()
    a, b, d = doc.components
    first = doc.connect(endpoint(a), endpoint(b), "PRESSURE", bends=[(10, 20)])
    second = doc.connect(endpoint(b), endpoint(d))
    assert doc.wire(first.id).net == doc.wire(second.id).net == "PRESSURE"
    rows = doc.netlist()
    assert len(rows) == 1 and rows[0]["name"] == "PRESSURE"
    assert {p["tag"] for p in rows[0]["ports"]} == {"V1", "V2", "V3"}
    assert set(rows[0]["wire_ids"]) == {first.id, second.id}
    doc.assign_port_net(a.id, "2", "TANK")
    before = copy.deepcopy(doc)
    with pytest.raises(c.CircuitError, match="conflicting line"):
        doc.connect(endpoint(a, "2"), endpoint(d))
    assert doc == before


def test_explicit_net_rename_and_clear_propagate_to_connected_wires_and_labeled_ports():
    doc = design()
    a, b, d = doc.components
    doc.assign_port_net(a.id, "1", "P")
    first = doc.connect(endpoint(a), endpoint(b))
    second = doc.connect(endpoint(b), endpoint(d))
    doc.assign_net(second.id, "SUPPLY")
    assert {wire.net for wire in doc.wires} == {"SUPPLY"}
    assert doc.component(a.id).port_nets == {"1": "SUPPLY"}
    doc.assign_port_net(b.id, "1", "WORK_A")
    assert {wire.net for wire in doc.wires} == {"WORK_A"}
    assert doc.component(a.id).port_nets == {"1": "WORK_A"}
    assert doc.component(b.id).port_nets == {"1": "WORK_A"}
    doc.assign_net(first.id, "")
    assert all(not wire.net for wire in doc.wires)
    assert not doc.component(a.id).port_nets and not doc.component(b.id).port_nets
    assert doc.netlist()[0]["name"] == "N1"


def test_unwired_named_ports_share_logical_intent_without_inventing_wires():
    doc = design()
    a, b, _ = doc.components
    doc.assign_port_net(a.id, "1", "PRESSURE")
    doc.assign_port_net(b.id, "2", "pressure")
    assert not doc.wires
    row, = doc.netlist()
    assert row["name"] == "PRESSURE" and row["wire_ids"] == [] and row["wire_groups"] == 2
    assert {(p["tag"], p["port_id"]) for p in row["ports"]} == {("V1", "1"), ("V2", "2")}
    assert len(doc.components) == 3 and not doc.is_empty


def test_symbol_linework_and_other_ports_do_not_connect_valve_internals():
    doc = design()
    a, b, d = doc.components
    doc.connect(endpoint(a, "2"), endpoint(b, "1"), "P")
    doc.connect(endpoint(b, "2"), endpoint(d, "1"), "T")
    rows = {row["name"]: row for row in doc.netlist()}
    assert {p["port_id"] for p in rows["P"]["ports"] if p["tag"] == "V2"} == {"1"}
    assert {p["port_id"] for p in rows["T"]["ports"] if p["tag"] == "V2"} == {"2"}


def test_generated_names_do_not_collide_with_user_net_names():
    doc = design()
    a, b, d = doc.components
    doc.assign_port_net(a.id, "1", "N1")
    doc.connect(endpoint(b), endpoint(d))
    assert {row["name"] for row in doc.netlist()} == {"N1", "N2"}


def test_coincident_symbol_geometry_does_not_create_a_connection():
    doc = design()
    a, b, d = doc.components
    doc.move_component(d.id, a.x, a.y)
    doc.connect(endpoint(a), endpoint(b), "P")
    doc.assign_port_net(d.id, "1", "T")
    assert {row["name"] for row in doc.netlist()} == {"P", "T"}
    assert len(doc.wires) == 1


def test_removing_component_removes_only_incident_wires_and_retains_others():
    doc = design()
    a, b, d = doc.components
    doc.connect(endpoint(a), endpoint(b))
    remaining = doc.connect(endpoint(b, "2"), endpoint(d))
    doc.remove_component(a.id)
    assert {item.id for item in doc.components} == {b.id, d.id}
    assert [wire.id for wire in doc.wires] == [remaining.id]
    doc.remove_wire(remaining.id)
    assert not doc.wires and not doc.is_empty
    doc.remove_component(b.id)
    doc.remove_component(d.id)
    assert doc.is_empty and not doc.netlist()


def test_manifold_links_are_stable_metadata_and_validate_only_when_feature_ids_supplied():
    doc = design()
    a = doc.components[0]
    doc.link_component(a.id, "original-feature-1")
    assert doc.validate() is doc
    assert not c.validate_document(doc, {"original-feature-1"})
    assert "missing manifold feature" in c.validate_document(doc, set())[0]
    before = copy.deepcopy(doc)
    with pytest.raises(c.CircuitError):
        doc.link_component(a.id, "invalid\nlinked id")
    assert doc == before
    doc.link_component(a.id, None)
    assert not c.validate_document(doc, set())
    # Existing manifold files permit readable IDs as well as UUIDs.
    doc.link_component(a.id, "Original bore 1")
    assert not c.validate_document(doc, {"Original bore 1"})


def test_save_load_and_detached_json_snapshot_preserve_full_circuit(tmp_path):
    doc = design()
    a, b, _ = doc.components
    doc.link_component(a.id, "fixture-bore")
    doc.assign_port_net(a.id, "1", "SUPPLY")
    doc.connect(endpoint(a), endpoint(b), bends=[(20, 10), (20, 30)])
    path = tmp_path / "circuit.json"
    c.save_circuit(doc, path)
    assert c.load_circuit(path) == doc
    exported = c.to_dict(doc)
    assert exported["format"] == c.CIRCUIT_FORMAT
    exported["components"][0]["symbol_snapshot"]["primitives"].clear()
    assert doc.component(a.id).symbol_snapshot["primitives"]


def test_save_failure_preserves_old_file_and_removes_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "circuit.json"
    path.write_bytes(b"original file")
    monkeypatch.setattr(c.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("fixture replace failure")))
    with pytest.raises(OSError, match="fixture replace"):
        c.save_circuit(design(), path)
    assert path.read_bytes() == b"original file"
    assert list(tmp_path.iterdir()) == [path]


def test_oversized_symbol_cannot_partially_add_a_component(monkeypatch):
    doc = c.CircuitDocument()
    monkeypatch.setattr(c, "MAX_SNAPSHOT_BYTES", 64)
    with pytest.raises(c.CircuitError, match="size limit"):
        doc.add_component("original:test", "V1", symbol())
    assert doc.is_empty


def test_invalid_document_cannot_overwrite_a_saved_circuit(tmp_path):
    path = tmp_path / "circuit.json"
    path.write_bytes(b"original saved file")
    doc = design()
    doc.components[0].symbol_snapshot["primitives"][2].update(closed=False)
    with pytest.raises(c.CircuitError, match="filled polyline"):
        c.save_circuit(doc, path)
    assert path.read_bytes() == b"original saved file"


def test_netlist_json_and_csv_export_reference_real_component_ports(tmp_path):
    doc = design()
    a, b, _ = doc.components
    doc.link_component(a.id, "manifold-bore-1")
    doc.connect(endpoint(a, "2"), endpoint(b, "1"), "LOAD_A")
    c.export_netlist(doc, tmp_path / "nets.json")
    data = json.loads((tmp_path / "nets.json").read_text())
    assert data["format"] == "manifold-studio.circuit-netlist"
    assert data["nets"][0]["name"] == "LOAD_A"
    c.export_netlist(doc, tmp_path / "nets.csv")
    with (tmp_path / "nets.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [(row["Component"], row["Port"]) for row in rows] == [("V1", "2"), ("V2", "1")]
    assert rows[0]["Manifold feature ID"] == "manifold-bore-1"


@pytest.mark.parametrize("change", [
    lambda doc: setattr(doc.components[1], "id", doc.components[0].id),
    lambda doc: setattr(doc.components[1], "tag", "v1"),
    lambda doc: setattr(doc.components[0], "x", float("nan")),
    lambda doc: setattr(doc.components[0], "x", True),
    lambda doc: setattr(doc.components[0], "rotation", 45),
    lambda doc: setattr(doc.components[0], "rotation", True),
    lambda doc: doc.components[0].port_nets.update({"missing": "P"}),
    lambda doc: doc.components[0].port_nets.update({"1": " P "}),
    lambda doc: doc.components[0].symbol_snapshot["ports"].append(copy.deepcopy(doc.components[0].ports[0])),
    lambda doc: doc.components[0].symbol_snapshot["primitives"][1].update(r=-1),
    lambda doc: doc.components[0].symbol_snapshot["primitives"][2].update(fill="yes"),
    lambda doc: doc.components[0].symbol_snapshot.update(primitives=[]),
    lambda doc: doc.components[0].symbol_snapshot.update(primitives=[{"type": "executable", "code": "bad"}]),
])
def test_invalid_records_are_reported_without_mutation(change):
    doc = design()
    change(doc)
    before = copy.deepcopy(doc)
    assert c.validate_document(doc)
    assert doc == before
    with pytest.raises(c.CircuitError):
        c.to_dict(doc)


@pytest.mark.parametrize("kind", ["same", "duplicate", "missing-port", "missing-component", "conflict"])
def test_invalid_connections_are_transactional(kind):
    doc = design()
    a, b, d = doc.components
    doc.connect(endpoint(a), endpoint(b), "P")
    before = copy.deepcopy(doc)
    endpoints = {"same": (endpoint(a), endpoint(a), ""),
                 "duplicate": (endpoint(b), endpoint(a), ""),
                 "missing-port": (endpoint(a, "missing"), endpoint(d), ""),
                 "missing-component": (c.CircuitEndpoint("missing", "1"), endpoint(d), ""),
                 "conflict": (endpoint(b), endpoint(d), "T")}
    start, end, name = endpoints[kind]
    with pytest.raises(c.CircuitError):
        doc.connect(start, end, name)
    assert doc == before


@pytest.mark.parametrize("operation", [
    lambda doc: doc.move_component(doc.components[0].id, float("inf"), 0),
    lambda doc: doc.rotate_component(doc.components[0].id, 12),
    lambda doc: doc.rename_component(doc.components[0].id, doc.components[1].tag),
    lambda doc: doc.rename_component(doc.components[0].id, ""),
    lambda doc: doc.remove_component("missing"),
    lambda doc: doc.remove_wire("missing"),
    lambda doc: doc.assign_port_net(doc.components[0].id, "missing", "P"),
])
def test_failed_edits_preserve_current_document(operation):
    doc = design()
    before = copy.deepcopy(doc)
    with pytest.raises(c.CircuitError):
        operation(doc)
    assert doc == before


@pytest.mark.parametrize("change", [
    lambda data: data.update(version=True),
    lambda data: data.update(version=99),
    lambda data: data.update(format="other-format"),
    lambda data: data.update(unexpected="field"),
    lambda data: data["components"][0].pop("id"),
    lambda data: data["components"][0].update(executable="bad"),
])
def test_invalid_serialized_formats_and_records_are_rejected(change):
    data = c.to_dict(design())
    change(data)
    with pytest.raises(c.CircuitError):
        c.from_dict(data)


def test_saved_wire_cannot_silently_regenerate_its_identity():
    doc = design()
    doc.connect(endpoint(doc.components[0]), endpoint(doc.components[1]))
    data = c.to_dict(doc)
    data["wires"][0].pop("id")
    with pytest.raises(c.CircuitError, match="stable ID"):
        c.from_dict(data)
