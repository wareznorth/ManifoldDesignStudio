"""Visible circuit crossings stay separate on screen and in monochrome DXF."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QApplication, QFileDialog

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget, primitive_path
from manifold_studio.symbol_library import SymbolLibrary, read_dxf


@pytest.fixture(scope="session")
def jump_app():
    return QApplication.instance() or QApplication([])


def original_anchor():
    # Keep symbol artwork at the four distant endpoints, away from the crossing.
    return {"name": "Original line-jump anchor", "primitives": [
        {"type": "line", "x1": -10., "y1": 0., "x2": -9., "y2": 0.}],
        "ports": [{"id": "P", "name": "Connection", "x": 0., "y": 0.}]}


def crossing_document():
    doc = circuit.CircuitDocument(name="Original monochrome crossing fixture")
    anchors = {}
    for tag, x, y in (("H1", -20, 0), ("H2", 20, 0), ("V1", 0, -20), ("V2", 0, 20)):
        anchors[tag] = doc.add_component("original:jump-anchor", tag, original_anchor(), x, y)
    horizontal = doc.connect((anchors["H1"].id, "P"), (anchors["H2"].id, "P"), "PRESSURE")
    vertical = doc.connect((anchors["V1"].id, "P"), (anchors["V2"].id, "P"), "TANK")
    return doc, anchors, horizontal.id, vertical.id


@pytest.fixture
def crossed_canvas(jump_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1100, 760)
    doc, anchors, horizontal_id, vertical_id = crossing_document()
    widget.set_document(doc)
    widget.show()
    jump_app.processEvents()
    edits = []
    widget.document_changed.connect(lambda document: edits.append(copy.deepcopy(document)))
    yield widget, doc, anchors, horizontal_id, vertical_id, edits
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    jump_app.processEvents()


def stroke(path, width=.45):
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def has_curve(path):
    return any(path.elementAt(index).isCurveTo() for index in range(path.elementCount()))


def uppermost_point(path):
    points = [point for polygon in path.toSubpathPolygons() for point in polygon]
    return min(points, key=lambda point: point.y())


def test_crossing_has_a_real_jump_and_clearance_without_changing_connectivity(crossed_canvas):
    widget, doc, _, horizontal_id, vertical_id, edits = crossed_canvas
    before = circuit.to_dict(doc)
    lines_before = doc.netlist()
    horizontal = widget._wire_items[horizontal_id].path()
    vertical = widget._wire_items[vertical_id].path()
    assert has_curve(horizontal)
    assert horizontal.boundingRect().top() < -.5
    assert horizontal.boundingRect().bottom() == pytest.approx(0, abs=1e-7)
    # Test both lines as equal black strokes: their visibility cannot rely on color
    # or painting one opaque object over another.
    assert not stroke(horizontal).intersects(stroke(vertical))
    assert stroke(horizontal).contains(QPointF(-6, 0))
    assert stroke(horizontal).contains(QPointF(6, 0))
    assert stroke(vertical).contains(QPointF(0, -8))
    assert stroke(vertical).contains(QPointF(0, 8))
    peak = uppermost_point(horizontal)
    assert widget._wire_items[horizontal_id].shape().contains(peak)
    assert not widget._wire_items[vertical_id].shape().contains(peak)
    assert circuit.to_dict(widget.document) == before
    assert widget.document.netlist() == lines_before
    assert len(lines_before) == 2 and not edits


def test_highlighting_or_selecting_crossing_wire_keeps_drawing_and_document_stable(crossed_canvas):
    widget, doc, _, horizontal_id, vertical_id, edits = crossed_canvas
    horizontal = widget._wire_items[horizontal_id]
    before = circuit.to_dict(doc)
    original = horizontal.path()
    horizontal.setSelected(True)
    assert horizontal.path() == original
    item = next(widget.net_tree.topLevelItem(i) for i in range(widget.net_tree.topLevelItemCount())
                if widget.net_tree.topLevelItem(i).text(0) == "PRESSURE")
    widget._highlight_net(item, 0)
    assert has_curve(widget._wire_items[horizontal_id].path())
    assert not stroke(widget._wire_items[horizontal_id].path(), .8).intersects(
        stroke(widget._wire_items[vertical_id].path(), .45))
    assert circuit.to_dict(widget.document) == before and not edits


def test_midpoint_line_label_moves_clear_of_the_jump_and_uses_the_same_dxf_anchor(
        crossed_canvas, tmp_path, monkeypatch):
    widget, _, _, horizontal_id, vertical_id, edits = crossed_canvas
    wire = widget.document.wire(horizontal_id)
    position = widget._wire_label_position(wire)
    top = widget._wire_items[horizontal_id].path().boundingRect().top()
    assert position.y() < top - .5
    vertical = widget.document.wire(vertical_id)
    vertical_position = widget._wire_label_position(vertical)
    assert vertical_position.y() > 0
    font = QFont('Segoe UI'); font.setPixelSize(3)
    metrics = QFontMetricsF(font)
    assert not metrics.boundingRect(wire.net).translated(position).intersects(
        metrics.boundingRect(vertical.net).translated(vertical_position))
    destination = tmp_path / "original-labelled-jump.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), "DXF"))
    widget.export_circuit_dxf()
    exported = ezdxf.readfile(destination)
    labels = [item for item in exported.modelspace().query("TEXT") if item.dxf.text == "PRESSURE"]
    assert len(labels) == 1
    assert tuple(labels[0].dxf.insert)[:2] == pytest.approx((position.x(), -position.y()))
    assert not edits


def test_live_move_recalculates_crossings_on_other_components_wires(crossed_canvas, jump_app):
    widget, doc, anchors, horizontal_id, _, edits = crossed_canvas
    old = widget._wire_items[horizontal_id].path()
    assert uppermost_point(old).x() == pytest.approx(0, abs=.15)
    for tag in ("V1", "V2"):
        component = anchors[tag]
        widget._component_items[component.id].setPos(7, -component.y)
    jump_app.processEvents()
    moved = widget._wire_items[horizontal_id].path()
    assert moved != old and has_curve(moved)
    assert uppermost_point(moved).x() == pytest.approx(7, abs=.15)
    # Moving the crossing beyond the horizontal line removes its jump. Neither
    # endpoint of that horizontal line was moved, so incident-only refresh fails.
    for tag in ("V1", "V2"):
        component = anchors[tag]
        widget._component_items[component.id].setPos(35, -component.y)
    jump_app.processEvents()
    clear = widget._wire_items[horizontal_id].path()
    assert not has_curve(clear) and clear.boundingRect().height() == pytest.approx(0)
    assert widget.document == doc and not edits
    widget.set_document(doc)
    assert has_curve(widget._wire_items[horizontal_id].path())
    assert uppermost_point(widget._wire_items[horizontal_id].path()).x() == pytest.approx(0, abs=.15)


def test_shared_port_endpoint_is_a_connection_without_a_jump(crossed_canvas):
    widget, _, _, _, _, edits = crossed_canvas
    doc = circuit.CircuitDocument(name="Original connected elbow")
    left = doc.add_component("original:jump-anchor", "LEFT", original_anchor(), -20, 0)
    joint = doc.add_component("original:jump-anchor", "JOINT", original_anchor(), 0, 0)
    top = doc.add_component("original:jump-anchor", "TOP", original_anchor(), 0, 20)
    doc.connect((left.id, "P"), (joint.id, "P"), "SUPPLY")
    doc.connect((joint.id, "P"), (top.id, "P"), "SUPPLY")
    widget.set_document(doc)
    paths = [item.path() for item in widget._wire_items.values()]
    assert all(not has_curve(path) for path in paths)
    assert all(stroke(path).contains(QPointF(0, 0)) for path in paths)
    assert len(widget.document.netlist()) == 1
    assert len(widget.document.netlist()[0]["ports"]) == 3
    assert widget.document == doc and not edits


def test_parallel_cylinder_work_line_labels_remain_on_opposite_sides(crossed_canvas):
    widget, _, _, _, _, _ = crossed_canvas
    doc = circuit.CircuitDocument()
    components = []
    for symbol_id, tag, y in [('basic:directional-4-3-closed', 'V1', 0),
                              ('basic:cylinder-double', 'CYL1', 45)]:
        entry = widget.library.get(symbol_id)
        components.append(doc.add_component(symbol_id, tag,
                          {**entry, 'primitives': widget.library.geometry(symbol_id)}, 0, y))
    work_a = doc.connect((components[0].id, 'A'), (components[1].id, 'A'), 'WORK_A')
    work_b = doc.connect((components[0].id, 'B'), (components[1].id, 'B'), 'WORK_B')
    widget.set_document(doc)
    font = QFont('Segoe UI'); font.setPixelSize(3)
    width = QFontMetricsF(font).horizontalAdvance('WORK_A')
    assert widget._wire_label_position(work_a).x() + width < 0
    assert widget._wire_label_position(work_b).x() > 0


def test_dxf_preserves_true_arc_and_underpass_gap_for_black_and_white_printing(
        crossed_canvas, tmp_path, monkeypatch):
    widget, doc, _, horizontal_id, vertical_id, edits = crossed_canvas
    destination = tmp_path / "original-monochrome-crossing.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), "DXF"))
    widget.export_circuit_dxf()
    assert destination.is_file(), widget.status.text()
    exported = ezdxf.readfile(destination)
    assert exported.layers.get("SYMBOL").dxf.color == 7
    arcs = list(exported.modelspace().query("ARC"))
    assert len(arcs) == 1
    arc = arcs[0]
    assert tuple(arc.dxf.center)[:2] == pytest.approx((0, 0))
    assert arc.dxf.radius > .5
    assert (arc.dxf.end_angle - arc.dxf.start_angle) % 360 == pytest.approx(180)
    primitives = read_dxf(destination)
    texts = {item["text"] for item in primitives if item["type"] == "text"}
    assert {"H1", "H2", "V1", "V2", "PRESSURE", "TANK", "P"} <= texts
    arc_path = primitive_path(next(item for item in primitives if item["type"] == "arc"))
    underpass = QPainterPath()
    for item in primitives:
        if item["type"] == "line" and abs(item["x1"]) < 1e-7 and abs(item["x2"]) < 1e-7:
            underpass.addPath(primitive_path(item))
        elif item["type"] == "polyline":
            points = item["points"]
            for (x1, y1), (x2, y2) in zip(points, points[1:]):
                if abs(x1) < 1e-7 and abs(x2) < 1e-7:
                    underpass.addPath(primitive_path(dict(type="line", x1=x1, y1=y1, x2=x2, y2=y2)))
    assert not underpass.isEmpty()
    assert not stroke(arc_path).intersects(stroke(underpass))
    assert stroke(underpass).contains(QPointF(0, -8))
    assert stroke(underpass).contains(QPointF(0, 8))
    assert widget.document == doc and not edits
    assert len(widget.document.netlist()) == 2
