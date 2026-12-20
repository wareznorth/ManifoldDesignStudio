"""Circuit routes remain readable around symbol artwork on canvas and in DXF."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QApplication, QFileDialog

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget, geometry_bounds, primitive_path
from manifold_studio.symbol_library import SymbolLibrary, read_dxf


@pytest.fixture(scope="session")
def obstacle_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def obstacle_canvas(obstacle_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1100, 760)
    widget.show()
    edits = []
    widget.document_changed.connect(lambda document: edits.append(copy.deepcopy(document)))
    yield widget, edits
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    obstacle_app.processEvents()


def original_anchor():
    # Text-only artwork keeps later DXF linework comparisons unambiguous.
    return {"name": "Original route anchor", "primitives": [
        {"type": "text", "x": -12., "y": 2., "text": "Anchor", "height": 1., "rotation": 0.}],
            "ports": [{"id": "P", "name": "Connection", "x": 0., "y": 0.}]}


def add_external_pressure(widget, doc, tag="P_OUT", x=0, y=0, rotation=0):
    entry = widget.library.get("basic:external-pressure")
    return doc.add_component(entry["id"], tag,
                             {**entry, "primitives": widget.library.geometry(entry["id"])},
                             x, y, rotation)


def foreign_line_document(widget, vertical=False, rotation=0, obstacle_y=0, bends=()):
    doc = circuit.CircuitDocument(name="Original symbol-obstacle routing fixture")
    endpoints = [doc.add_component("original:route-anchor", tag, original_anchor(),
                                  0 if vertical else position, position if vertical else 0)
                 for tag, position in (("START", -35), ("END", 35))]
    obstacle = add_external_pressure(widget, doc, y=obstacle_y, rotation=rotation)
    wire = doc.connect((endpoints[0].id, "P"), (endpoints[1].id, "P"), "PRESSURE", bends=bends)
    return doc, obstacle.id, wire.id


def stroke(path, width=.45):
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def rectangle_path(rectangle):
    path = QPainterPath()
    path.addRect(rectangle)
    return path


def body_rectangle(widget, component_id):
    item = widget._component_items[component_id]
    return item.mapRectToScene(geometry_bounds(item.primitives)).adjusted(-.5, -.5, .5, .5)


def assert_exact_ports(widget, wire_id):
    wire = widget.document.wire(wire_id)
    path = widget._wire_items[wire_id].path()
    assert stroke(path).contains(widget._port_position(wire.start))
    assert stroke(path).contains(widget._port_position(wire.end))


@pytest.mark.parametrize("vertical,rotation", [(False, 0), (True, 0), (False, 90), (True, 90)])
def test_foreign_line_detours_around_real_symbol_with_black_stroke_clearance(
        obstacle_canvas, vertical, rotation):
    widget, edits = obstacle_canvas
    doc, obstacle_id, wire_id = foreign_line_document(widget, vertical, rotation)
    before, nets_before = circuit.to_dict(doc), doc.netlist()
    widget.set_document(doc)
    path = widget._wire_items[wire_id].path()
    assert not stroke(path).intersects(rectangle_path(body_rectangle(widget, obstacle_id)))
    assert_exact_ports(widget, wire_id)
    # The route should remain a visible continuous line rather than hiding the
    # obscured section beneath the symbol or cutting out a piece of the wire.
    assert len(path.toSubpathPolygons()) == 1
    assert path.boundingRect().width() > .5 and path.boundingRect().height() > .5
    assert circuit.to_dict(widget.document) == before
    assert widget.document.netlist() == nets_before and not edits


def test_own_external_port_escapes_without_cutting_through_its_circle(obstacle_canvas):
    widget, edits = obstacle_canvas
    doc = circuit.CircuitDocument(name="External pressure owner escape")
    owner = add_external_pressure(widget, doc)
    other = doc.add_component("original:route-anchor", "END", original_anchor(), 0, 35)
    wire = doc.connect((owner.id, "P"), (other.id, "P"), "PRESSURE")
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    item = widget._component_items[owner.id]
    circle = next(primitive for primitive in item.primitives if primitive["type"] == "circle")
    circle_box = item.mapRectToScene(primitive_path(circle).boundingRect()).adjusted(-.5, -.5, .5, .5)
    assert not stroke(widget._wire_items[wire.id].path()).intersects(rectangle_path(circle_box))
    assert_exact_ports(widget, wire.id)
    assert circuit.to_dict(widget.document) == before and not edits


def test_foreign_route_avoids_the_component_tag_above_clear_artwork(obstacle_canvas):
    widget, edits = obstacle_canvas
    doc = circuit.CircuitDocument(name="Foreign line through a component tag")
    anchors = [doc.add_component("original:route-anchor", tag, original_anchor(), x, 9)
               for tag, x in (("START", -35), ("END", 35))]
    obstacle = add_external_pressure(widget, doc)
    wire = doc.connect((anchors[0].id, "P"), (anchors[1].id, "P"), "PRESSURE")
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    item = widget._component_items[obstacle.id]
    font = QFont("Segoe UI")
    font.setPixelSize(3)
    font.setBold(True)
    tag = QRectF(item.bounds.left() + 2, item.bounds.top(),
                 QFontMetricsF(font).horizontalAdvance(obstacle.tag), 4)
    tag = item.mapRectToScene(tag)
    path = widget._wire_items[wire.id].path()
    assert not stroke(path).intersects(rectangle_path(tag))
    assert_exact_ports(widget, wire.id)
    assert circuit.to_dict(widget.document) == before and not edits


def test_moving_an_unconnected_symbol_live_updates_the_foreign_route(obstacle_canvas, obstacle_app):
    widget, edits = obstacle_canvas
    doc, obstacle_id, wire_id = foreign_line_document(widget)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    detour = widget._wire_items[wire_id].path()
    obstacle = widget._component_items[obstacle_id]
    obstacle.setPos(0, -45)
    obstacle_app.processEvents()
    clear = widget._wire_items[wire_id].path()
    assert clear != detour and clear.boundingRect().height() == pytest.approx(0)
    obstacle.setPos(0, 0)
    obstacle_app.processEvents()
    assert widget._wire_items[wire_id].path() == detour
    assert not stroke(detour).intersects(rectangle_path(body_rectangle(widget, obstacle_id)))
    assert circuit.to_dict(widget.document) == before and not edits


def test_clear_manual_bends_remain_in_place_and_are_not_written_back(obstacle_canvas):
    widget, edits = obstacle_canvas
    bends = [(-25, 0), (-25, -25), (25, -25), (25, 0)]
    doc, _, wire_id = foreign_line_document(widget, bends=bends)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    expected = QPainterPath(QPointF(-35, 0))
    for x, y in [*bends, (35, 0)]:
        expected.lineTo(x, -y)
    actual = widget._wire_items[wire_id].path()
    assert stroke(actual, .1).subtracted(stroke(expected, .15)).isEmpty()
    assert stroke(expected, .1).subtracted(stroke(actual, .15)).isEmpty()
    assert_exact_ports(widget, wire_id)
    assert widget.document.wire(wire_id).bends == bends
    assert circuit.to_dict(widget.document) == before and not edits


def test_separated_overlap_lanes_also_avoid_a_symbol_in_their_path(obstacle_canvas):
    widget, edits = obstacle_canvas
    doc = circuit.CircuitDocument(name="Overlap lanes with an artwork obstacle")
    points = [(-35, 0), (35, 0), (-25, 0), (45, 0)]
    anchors = [doc.add_component("original:route-anchor", f"PORT{i}", original_anchor(), x, y)
               for i, (x, y) in enumerate(points)]
    obstacle = add_external_pressure(widget, doc, y=-5)
    wires = [doc.connect((anchors[index].id, "P"), (anchors[index + 1].id, "P"), name)
             for index, name in ((0, "PRESSURE"), (2, "TANK"))]
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    body = rectangle_path(body_rectangle(widget, obstacle.id))
    paths = [widget._wire_items[wire.id].path() for wire in wires]
    assert all(not stroke(path).intersects(body) for path in paths)
    # Both independent names must retain real geometry and separate selection
    # strokes even when both auto routes need to go around the same obstacle.
    assert not stroke(paths[0], .8).intersects(stroke(paths[1], .8))
    assert all(path.length() > 60 for path in paths)
    for wire in wires:
        assert_exact_ports(widget, wire.id)
    assert circuit.to_dict(widget.document) == before and not edits


def test_obstacle_detour_is_preserved_in_the_exported_dxf(obstacle_canvas, tmp_path, monkeypatch):
    widget, edits = obstacle_canvas
    doc, obstacle_id, wire_id = foreign_line_document(widget)
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    visible = widget._wire_items[wire_id].path()
    destination = tmp_path / "original-obstacle-detour.dxf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(destination), "DXF"))
    widget.export_circuit_dxf()
    assert destination.is_file(), widget.status.text()
    drawing = ezdxf.readfile(destination)
    assert drawing.layers.get("SYMBOL").dxf.color == 7
    # The real P_OUT symbol at the origin has one stem LINE and a CIRCLE. Only
    # that known stem is excluded; remaining line/arc geometry must match the
    # displayed foreign wire, including all bends that bypass the obstacle.
    exported = QPainterPath()
    for primitive in read_dxf(destination):
        if primitive["type"] == "line":
            if (abs(primitive["x1"]) < 1e-7 and abs(primitive["x2"]) < 1e-7
                    and {round(primitive["y1"], 6), round(primitive["y2"], 6)} == {-3.5, -10.}):
                continue
            exported.addPath(primitive_path(primitive))
        elif primitive["type"] in ("arc", "polyline"):
            exported.addPath(primitive_path(primitive))
    assert stroke(exported, .1).subtracted(stroke(visible, .15)).isEmpty()
    assert stroke(visible, .1).subtracted(stroke(exported, .15)).isEmpty()
    assert not stroke(exported).intersects(rectangle_path(body_rectangle(widget, obstacle_id)))
    labels = {item.dxf.text for item in drawing.modelspace().query("TEXT")}
    assert {"PRESSURE", "P_OUT", "START", "END"} <= labels
    assert circuit.to_dict(widget.document) == before and not edits


def test_a_buried_port_reports_failure_and_cannot_export_an_incomplete_drawing(
        obstacle_canvas, tmp_path, monkeypatch):
    widget, edits = obstacle_canvas
    doc = circuit.CircuitDocument(name='Original buried-port fixture')
    start = doc.add_component('original:route-anchor', 'START', original_anchor(), 0, 0)
    end = doc.add_component('original:route-anchor', 'END', original_anchor(), 35, 0)
    add_external_pressure(widget, doc)
    wire = doc.connect((start.id, 'P'), (end.id, 'P'), 'SUPPLY')
    before = circuit.to_dict(doc)
    widget.set_document(doc)
    assert wire.id in widget._routing_errors
    assert widget._wire_items[wire.id].path().isEmpty()
    assert 'Cannot route' in widget.status.text()
    widget.set_mode('wire')
    assert 'Cannot route' in widget.status.text()
    widget._render_after_edit()
    assert 'Cannot route' in widget.status.text()
    destination = tmp_path / 'preserved.dxf'
    destination.write_bytes(b'Existing drawing must stay intact')
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(destination), 'DXF'))
    widget.export_circuit_dxf()
    assert destination.read_bytes() == b'Existing drawing must stay intact'
    assert 'Cannot export' in widget.status.text()
    assert circuit.to_dict(widget.document) == before and not edits
