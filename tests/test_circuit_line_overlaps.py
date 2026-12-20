"""Coincident circuit runs remain individually readable in monochrome drawings."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QApplication, QFileDialog

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget, primitive_path
from manifold_studio.symbol_library import SymbolLibrary, read_dxf


@pytest.fixture(scope="session")
def overlap_app():
    return QApplication.instance() or QApplication([])


def anchor_snapshot():
    return {"name": "Original overlap test anchor", "primitives": [
        {"type": "text", "x": -12., "y": 2., "text": "Anchor", "height": 1., "rotation": 0.}],
            "ports": [{"id": "P", "name": "Connection", "x": 0., "y": 0.}]}


def partial_overlap_document(vertical=False):
    doc = circuit.CircuitDocument(name="Original partially overlapping lines")
    anchors = []
    for tag, distance in (("A1", -30), ("A2", 40), ("B1", -10), ("B2", 60)):
        x, y = (0, distance) if vertical else (distance, 0)
        anchors.append(doc.add_component("original:overlap-anchor", tag, anchor_snapshot(), x, y))
    first = doc.connect((anchors[0].id, "P"), (anchors[1].id, "P"), "SUPPLY")
    second = doc.connect((anchors[2].id, "P"), (anchors[3].id, "P"), "RETURN")
    return doc, anchors, first.id, second.id


@pytest.fixture
def overlap_canvas(overlap_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1100, 760)
    widget.show()
    edits = []
    widget.document_changed.connect(lambda document: edits.append(copy.deepcopy(document)))
    yield widget, edits
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    overlap_app.processEvents()


def stroke(path, width=.8):
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def sample_straight_run(path, position=10, vertical=False):
    """Recover the displayed central run without assuming a lane's offset."""
    samples = []
    for polygon in path.toSubpathPolygons():
        for a, b in zip(polygon, list(polygon)[1:]):
            along_a, along_b = (a.y(), b.y()) if vertical else (a.x(), b.x())
            across_a, across_b = (a.x(), b.x()) if vertical else (a.y(), b.y())
            if abs(across_a - across_b) < 1e-7 and min(along_a, along_b) < position < max(along_a, along_b):
                samples.append(QPointF(across_a, position) if vertical else QPointF(position, across_a))
    assert samples, "No visible parallel run in the former overlap"
    return samples[0]


@pytest.mark.parametrize("vertical", [False, True])
def test_overlapping_runs_have_separate_black_strokes_and_independent_hit_targets(overlap_canvas, vertical):
    widget, edits = overlap_canvas
    doc, _, first_id, second_id = partial_overlap_document(vertical)
    before = circuit.to_dict(doc)
    nets_before = doc.netlist()
    widget.set_document(doc)
    first, second = (widget._wire_items[wire_id] for wire_id in (first_id, second_id))
    # Scene Y is inverted relative to the circuit's DXF coordinate convention.
    first_point = sample_straight_run(first.path(), -10 if vertical else 10, vertical)
    second_point = sample_straight_run(second.path(), -10 if vertical else 10, vertical)
    assert (first_point - second_point).manhattanLength() > .8
    for own, other, point in ((first, second, first_point), (second, first, second_point)):
        assert stroke(own.path()).contains(point)
        assert own.shape().contains(point)
        assert not other.shape().contains(point)
    middle = QPainterPath()
    middle.addRect(QRectF(-20, -20, 40, 20) if vertical else QRectF(0, -20, 20, 40))
    assert not stroke(first.path()).intersected(middle).intersects(stroke(second.path()).intersected(middle))
    for wire in doc.wires:
        path = widget._wire_items[wire.id].path()
        assert stroke(path).contains(widget._port_position(wire.start))
        assert stroke(path).contains(widget._port_position(wire.end))
    first.setSelected(True)
    assert first.shape().contains(first_point) and not second.shape().contains(first_point)
    assert circuit.to_dict(widget.document) == before
    assert widget.document.netlist() == nets_before and len(nets_before) == 2
    assert not edits


def test_adjacent_valve_pressure_and_tank_ports_fan_into_distinct_lines(overlap_canvas):
    widget, edits = overlap_canvas
    doc = circuit.CircuitDocument(name="Adjacent valve ports with coincident routes")
    entry = widget.library.get("basic:directional-4-3-closed")
    valve = doc.add_component(entry["id"], "V1", {**entry, "primitives": widget.library.geometry(entry["id"])})
    outlets = [doc.add_component("original:overlap-anchor", tag, anchor_snapshot(), x, y)
               for tag, x, y in (("SUP", 45, -40), ("RET", 60, -60))]
    port_y = circuit.port_position(valve, "P")[1]
    pressure = doc.connect((valve.id, "P"), (outlets[0].id, "P"), "PRESSURE", bends=[(45, port_y)])
    tank = doc.connect((valve.id, "T"), (outlets[1].id, "P"), "TANK", bends=[(60, port_y)])
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    first, second = (widget._wire_items[wire.id] for wire in (pressure, tank))
    first_point, second_point = (sample_straight_run(item.path(), 20) for item in (first, second))
    assert abs(first_point.y() - second_point.y()) > .8
    assert first.shape().contains(first_point) and not second.shape().contains(first_point)
    assert second.shape().contains(second_point) and not first.shape().contains(second_point)
    for wire in (pressure, tank):
        assert stroke(widget._wire_items[wire.id].path()).contains(widget._port_position(wire.start))
    assert not stroke(first.path()).contains(widget._port_position(tank.start))
    assert circuit.to_dict(widget.document) == before and not edits


def test_live_movement_removes_overlap_and_refreshes_the_unmoved_line(overlap_canvas, overlap_app):
    widget, edits = overlap_canvas
    doc, anchors, first_id, second_id = partial_overlap_document()
    widget.set_document(doc)
    original = widget._wire_items[first_id].path()
    for anchor in anchors[2:]:
        widget._component_items[anchor.id].setPos(anchor.x, -15)
    overlap_app.processEvents()
    moved = widget._wire_items[first_id].path()
    assert moved != original
    assert moved.boundingRect().height() == pytest.approx(0)
    assert widget._wire_items[second_id].path().boundingRect().top() == pytest.approx(-15)
    assert not edits and widget.document == doc
    widget.set_document(doc)
    assert widget._wire_items[first_id].path() == original


def test_branches_keep_their_real_shared_port_and_joined_trunk(overlap_canvas):
    widget, edits = overlap_canvas
    doc = circuit.CircuitDocument(name="Connected branches with a common departure")
    hub = doc.add_component("original:overlap-anchor", "HUB", anchor_snapshot(), 0, 0)
    outlets = [doc.add_component("original:overlap-anchor", tag, anchor_snapshot(), x, y)
               for tag, x, y in (("ONE", 60, -30), ("TWO", 80, -50))]
    wires = [doc.connect((hub.id, "P"), (outlet.id, "P"), "SUPPLY") for outlet in outlets]
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    paths = [widget._wire_items[wire.id].path() for wire in wires]
    port = widget._port_position(wires[0].start)
    assert all(stroke(path).contains(port) for path in paths)
    # These branches share the same exact port, so their common departure is
    # a real joined trunk rather than an unrelated overlap needing two lanes.
    shared = stroke(paths[0]).intersected(stroke(paths[1])).boundingRect()
    assert max(shared.width(), shared.height()) > 5
    assert len(widget.document.netlist()) == 1
    assert len(widget.document.netlist()[0]["ports"]) == 3
    assert circuit.to_dict(widget.document) == before and not edits


def test_horizontal_line_names_follow_their_displayed_lane(overlap_canvas):
    widget, edits = overlap_canvas
    doc, _, first_id, second_id = partial_overlap_document()
    widget.set_document(doc)
    positions = []
    for wire_id in (first_id, second_id):
        wire = doc.wire(wire_id)
        path = widget._wire_items[wire_id].path()
        lane = sample_straight_run(path).y()
        position = widget._wire_label_position(wire)
        # A horizontal label baseline sits just above its own displaced run.
        assert position.y() == pytest.approx(lane - 1.5)
        assert widget._wire_items[wire_id]._label_position == position
        positions.append(position)
    assert abs(positions[0].y() - positions[1].y()) > .8
    assert not edits


def test_vertical_lane_labels_do_not_cover_each_other_or_either_line(overlap_canvas):
    widget, edits = overlap_canvas
    doc, anchors, first_id, second_id = partial_overlap_document(vertical=True)
    # Distinct extents with an equal midpoint expose competing label anchors
    # after the formerly coincident routes become adjacent vertical lanes.
    doc.move_component(anchors[2].id, 0, -20)
    doc.move_component(anchors[3].id, 0, 30)
    widget.set_document(doc)
    font = QFont("Segoe UI")
    font.setPixelSize(3)
    metrics = QFontMetricsF(font)
    labels = []
    paths = [widget._wire_items[wire_id].path() for wire_id in (first_id, second_id)]
    for wire_id in (first_id, second_id):
        wire = doc.wire(wire_id)
        anchor = widget._wire_label_position(wire)
        bounds = QRectF(anchor.x(), anchor.y() - 3, metrics.horizontalAdvance(wire.net), 4)
        label_path = QPainterPath()
        label_path.addRect(bounds)
        assert all(not stroke(path, .45).intersects(label_path) for path in paths)
        labels.append(bounds)
    assert not labels[0].intersects(labels[1])
    assert not edits


def test_exported_dxf_keeps_the_same_separate_routes_and_names(overlap_canvas, tmp_path, monkeypatch):
    widget, edits = overlap_canvas
    doc, _, first_id, second_id = partial_overlap_document()
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    destination = tmp_path / "original-separated-lines.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), "DXF"))
    widget.export_circuit_dxf()
    assert destination.is_file(), widget.status.text()
    exported = ezdxf.readfile(destination)
    assert exported.layers.get("SYMBOL").dxf.color == 7
    paths = QPainterPath()
    for primitive in read_dxf(destination):
        if primitive["type"] in ("line", "arc", "polyline"):
            paths.addPath(primitive_path(primitive))
    # Anchor artwork contains only text. Read-back line geometry therefore
    # must cover every displayed route, including all of its offsets.
    displayed = QPainterPath()
    for wire_id in (first_id, second_id):
        displayed.addPath(widget._wire_items[wire_id].path())
    assert stroke(paths, .1).subtracted(stroke(displayed, .15)).isEmpty()
    assert stroke(displayed, .1).subtracted(stroke(paths, .15)).isEmpty()
    labels = {item.dxf.text: item.dxf.insert for item in exported.modelspace().query("TEXT")}
    assert {"SUPPLY", "RETURN", "A1", "A2", "B1", "B2"} <= set(labels)
    for wire in doc.wires:
        position = widget._wire_label_position(wire)
        assert tuple(labels[wire.net])[:2] == pytest.approx((position.x(), -position.y()))
    assert circuit.to_dict(widget.document) == before and not edits
