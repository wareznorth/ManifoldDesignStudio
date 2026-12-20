"""A realistic branched circuit keeps every original connection visible."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QApplication

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget, geometry_bounds
from manifold_studio.symbol_library import SymbolLibrary


@pytest.fixture(scope="session")
def branch_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def branch_canvas(branch_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1100, 760)
    edits = []
    widget.document_changed.connect(lambda document: edits.append(copy.deepcopy(document)))
    yield widget, edits
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    branch_app.processEvents()


def connection_demo(library, named=False):
    """Reproduce the native connection workflow using bundled original assets."""
    doc = circuit.CircuitDocument(name="Original seven-connection branch regression")
    components = {}
    for tag, symbol_id, x, y in (
            ("T1", "basic:reservoir", -14, -38),
            ("P1", "basic:pump-fixed", -54, 30),
            ("CYL1", "basic:cylinder-double", 13, 72),
            ("RV1", "basic:relief-valve", 36, -22),
            ("DCV1", "basic:directional-4-3-closed", 8, 24)):
        entry = library.get(symbol_id)
        component = doc.add_component(symbol_id, tag,
                                      {**entry, "primitives": library.geometry(symbol_id)}, x, y)
        # Independent deterministic IDs make this a self-contained reproduction,
        # without depending on a saved user project or random UUID ordering.
        component.id = "branch-component-" + tag
        components[tag] = component.id
    wires = {}
    for key, start_tag, start_port, end_tag, end_port in (
            ("pump_to_tank", "P1", "P", "T1", "T"),
            ("relief_to_tank", "RV1", "P", "T1", "T"),
            ("relief_to_pump", "RV1", "P", "P1", "P"),
            ("work_a", "DCV1", "A", "CYL1", "A"),
            ("work_b", "DCV1", "B", "CYL1", "B"),
            ("suction_to_tank", "P1", "S", "T1", "T"),
            ("pump_to_valve", "P1", "P", "DCV1", "P")):
        net = ("WORK_A" if key == "work_a" else "WORK_B" if key == "work_b" else "COMMON") if named else ""
        wire = doc.connect((components[start_tag], start_port), (components[end_tag], end_port), net)
        wire.id = "branch-wire-" + key
        wires[key] = wire.id
    return doc, components, wires


def stroke(path, width=.45):
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def assert_visible_at_exact_ports(widget, wire_id):
    wire = widget.document.wire(wire_id)
    path = widget._wire_items[wire_id].path()
    assert not path.isEmpty(), widget._routing_errors
    assert path.length() > 5, widget._routing_errors
    assert stroke(path).contains(widget._port_position(wire.start))
    assert stroke(path).contains(widget._port_position(wire.end))


@pytest.mark.parametrize("named", [False, True])
def test_all_seven_original_connections_remain_visible_and_keep_their_ports(branch_canvas, named):
    widget, edits = branch_canvas
    doc, _, wires = connection_demo(widget.library, named)
    before, nets_before = circuit.to_dict(doc), doc.netlist()
    widget.set_document(doc)
    assert not widget._routing_errors, widget._routing_errors
    assert len(widget._wire_items) == 7
    for wire_id in wires.values():
        assert_visible_at_exact_ports(widget, wire_id)
    assert circuit.to_dict(widget.document) == before
    assert widget.document.netlist() == nets_before and not edits


def test_branch_routes_stay_clear_of_foreign_component_artwork(branch_canvas):
    widget, edits = branch_canvas
    doc, _, wires = connection_demo(widget.library)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    for wire_id in wires.values():
        assert_visible_at_exact_ports(widget, wire_id)
        wire = doc.wire(wire_id)
        own = {wire.start.component_id, wire.end.component_id}
        ink = stroke(widget._wire_items[wire_id].path())
        for component_id, item in widget._component_items.items():
            if component_id in own:
                continue  # Only the exact owning-port escape is permitted there.
            bounds = item.mapRectToScene(geometry_bounds(item.primitives)).adjusted(-.5, -.5, .5, .5)
            body = QPainterPath()
            body.addRect(bounds)
            assert not ink.intersects(body), (wire_id, component_id)
    assert circuit.to_dict(widget.document) == before and not edits


def test_shared_reservoir_branches_do_not_alias_the_pump_pressure_and_suction_ports(branch_canvas):
    widget, edits = branch_canvas
    doc, _, wires = connection_demo(widget.library, named=True)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    pressure_id, suction_id = wires["pump_to_tank"], wires["suction_to_tank"]
    pressure, suction = (widget._wire_items[wire_id].path() for wire_id in (pressure_id, suction_id))
    assert_visible_at_exact_ports(widget, pressure_id)
    assert_visible_at_exact_ports(widget, suction_id)
    assert pressure != suction
    assert not stroke(pressure).contains(widget._port_position(doc.wire(suction_id).start))
    assert not stroke(suction).contains(widget._port_position(doc.wire(pressure_id).start))
    # Those two connections really do share the same reservoir endpoint.
    joint = widget._port_position(doc.wire(pressure_id).end)
    assert joint == widget._port_position(doc.wire(suction_id).end)
    assert stroke(pressure).contains(joint) and stroke(suction).contains(joint)
    assert circuit.to_dict(widget.document) == before and not edits


def test_unrelated_cylinder_connections_stay_visible_when_a_pump_port_is_blocked(branch_canvas):
    widget, edits = branch_canvas
    doc, components, wires = connection_demo(widget.library)
    pump = doc.component(components["P1"])
    blocked_x, blocked_y = circuit.port_position(pump, "P")
    entry = widget.library.get("basic:external-pressure")
    doc.add_component(entry["id"], "OBSTRUCTION",
                      {**entry, "primitives": widget.library.geometry(entry["id"])}, blocked_x, blocked_y)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    assert wires["pump_to_tank"] in widget._routing_errors
    for key in ("work_a", "work_b"):
        assert wires[key] not in widget._routing_errors
        assert_visible_at_exact_ports(widget, wires[key])
    assert circuit.to_dict(widget.document) == before and not edits
