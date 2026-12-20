"""Editing real valve connections must not accumulate tiny stairs or loops."""
import copy
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QApplication, QMessageBox

from manifold_studio import circuit, model
from manifold_studio.circuit_widget import CircuitWidget, primitive_path, shifted_wire_segment
from manifold_studio.symbol_library import SymbolLibrary


@pytest.fixture(scope="session")
def cleanup_app():
    return QApplication.instance() or QApplication([])


def valve_cylinder_document(library):
    doc = circuit.CircuitDocument(name="Original valve segment cleanup regression")
    components = []
    for symbol_id, tag, x, y in (("basic:directional-4-3-closed", "DCV1", 8, 24),
                                ("basic:cylinder-double", "CYL1", 13, 72)):
        entry = library.get(symbol_id)
        component = doc.add_component(symbol_id, tag,
                                      {**entry, "primitives": library.geometry(symbol_id)}, x, y)
        components.append(component.id)
    first = doc.connect((components[0], "A"), (components[1], "A"), "WORK_A")
    second = doc.connect((components[0], "B"), (components[1], "B"), "WORK_B")
    return doc, first.id, second.id, components[0]


@pytest.fixture
def cleanup_canvas(cleanup_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1100, 760)
    doc, first_id, second_id, valve_id = valve_cylinder_document(widget.library)
    widget.set_document(doc)
    edits = []
    widget.document_changed.connect(lambda document: edits.append(copy.deepcopy(document)))
    yield widget, first_id, second_id, valve_id, edits
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    cleanup_app.processEvents()


def stroke(path, width=.45):
    stroker = QPainterPathStroker()
    stroker.setWidth(width)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return stroker.createStroke(path)


def assert_simple_route(points):
    """Check orthogonality, local cleanup, and nonadjacent self contacts."""
    assert len(points) >= 2
    segments = list(zip(points, points[1:]))
    for a, b in segments:
        assert math.dist(a, b) > 1e-7
        assert abs(a[0] - b[0]) < 1e-7 or abs(a[1] - b[1]) < 1e-7
    for a, b, c in zip(points, points[1:], points[2:]):
        # A collinear reversal is a retrace; a forward continuation is an
        # unnecessary retained bend. Neither belongs in the edited route.
        u, v = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        assert abs(u[0] * v[1] - u[1] * v[0]) > 1e-7
    for i, (a, b) in enumerate(segments):
        for c, d in segments[i + 2:]:
            ah, bh = abs(a[1] - b[1]) < 1e-7, abs(c[1] - d[1]) < 1e-7
            if ah == bh:
                along, across = (0, 1) if ah else (1, 0)
                if abs(a[across] - c[across]) < 1e-7:
                    assert min(max(a[along], b[along]), max(c[along], d[along])) < max(
                        min(a[along], b[along]), min(c[along], d[along])) - 1e-7
            else:
                h1, h2, v1, v2 = (a, b, c, d) if ah else (c, d, a, b)
                assert not (min(h1[0], h2[0]) - 1e-7 <= v1[0] <= max(h1[0], h2[0]) + 1e-7
                            and min(v1[1], v2[1]) - 1e-7 <= h1[1] <= max(v1[1], v2[1]) + 1e-7)


def assert_exact_ports(widget, wire_id):
    wire = widget.document.wire(wire_id)
    points = widget._display_routes[wire_id]
    first, last = widget._port_position(wire.start), widget._port_position(wire.end)
    assert points[0] == pytest.approx((first.x(), -first.y()))
    assert points[-1] == pytest.approx((last.x(), -last.y()))
    ink = stroke(widget._wire_items[wire_id].path())
    assert ink.contains(first) and ink.contains(last)


def longest_vertical(widget, wire_id):
    rows = [(math.dist(a, b), index) for index, (a, b) in enumerate(
        zip(widget._display_routes[wire_id], widget._display_routes[wire_id][1:]))
            if abs(a[0] - b[0]) < 1e-7]
    assert rows
    return max(rows)[1]


@pytest.mark.parametrize("at_start", [True, False])
def test_repeated_port_stub_edits_do_not_store_hidden_stairs_or_invisible_changes(
        cleanup_canvas, cleanup_app, at_start):
    widget, wire_id, other_id, _, edits = cleanup_canvas
    before = copy.deepcopy(widget.document)
    other_path = widget._wire_items[other_id].path()
    for _ in range(8):
        index = 0 if at_start else len(widget._display_routes[wire_id]) - 2
        assert widget.select_wire_segment(wire_id, index)
        prior = copy.deepcopy(widget.document)
        old_path = widget._wire_items[wire_id].path()
        count = len(edits)
        changed = widget.move_selected_segment(-1, 0)
        cleanup_app.processEvents()
        points = widget._display_routes[wire_id]
        assert_simple_route(points)
        assert len(points) <= 8
        assert_exact_ports(widget, wire_id)
        if changed:
            assert len(edits) == count + 1
            assert widget._wire_items[wire_id].path() != old_path
            assert widget.document.wire(wire_id).bends == points[1:-1]
        else:
            assert widget.document == prior and len(edits) == count
            assert widget._wire_items[wire_id].path() == old_path
    assert widget.document.components == before.components
    assert widget.document.wire(other_id) == before.wire(other_id)
    assert widget._wire_items[other_id].path() == other_path
    assert widget.document.netlist() == before.netlist()


def test_inner_move_that_erases_the_entire_selected_span_is_rejected():
    points = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 20), (20, 20)]
    before = copy.deepcopy(points)
    with pytest.raises(ValueError, match="collaps"):
        shifted_wire_segment(points, 2, 0, 15)
    assert points == before


def test_inner_move_removes_a_partial_loop_and_keeps_the_surviving_requested_run():
    points = [(0, 0), (10, 0), (10, 20), (0, 20), (0, 30), (20, 30), (20, 40)]
    before = copy.deepcopy(points)
    moved = shifted_wire_segment(points, 4, 0, -20)
    assert moved[0] == points[0] and moved[-1] == points[-1]
    assert_simple_route(moved)
    assert len(moved) <= len(points)
    assert any(abs(a[1] - 10) < 1e-7 and abs(b[1] - 10) < 1e-7
               and min(a[0], b[0]) <= 15 <= max(a[0], b[0])
               for a, b in zip(moved, moved[1:]))
    assert all(0 <= x <= 20 and 0 <= y <= 40 for x, y in moved)
    assert points == before


def test_many_back_and_forth_nudges_have_a_stable_bend_count_and_restore_the_route(
        cleanup_canvas, cleanup_app):
    widget, wire_id, other_id, _, _ = cleanup_canvas
    before = copy.deepcopy(widget.document)
    original_route = copy.deepcopy(widget._display_routes[wire_id])
    other_path = widget._wire_items[other_id].path()
    assert widget.select_wire_segment(wire_id, longest_vertical(widget, wire_id))
    for _ in range(12):
        for delta in (-1, 1):
            assert widget.move_selected_segment(delta, 0)
            cleanup_app.processEvents()
            points = widget._display_routes[wire_id]
            assert_simple_route(points)
            assert len(points) <= len(original_route) + 2
            assert_exact_ports(widget, wire_id)
        assert widget._display_routes[wire_id] == original_route
    assert widget.document.components == before.components
    assert widget.document.wire(other_id) == before.wire(other_id)
    assert widget._wire_items[other_id].path() == other_path
    assert widget.document.netlist() == before.netlist()


def test_dragging_a_short_run_through_its_valve_body_is_clear_or_rejected(cleanup_canvas, cleanup_app):
    widget, wire_id, other_id, valve_id, edits = cleanup_canvas
    points = widget._display_routes[wire_id]
    horizontal = next(index for index, (a, b) in enumerate(zip(points, points[1:]))
                      if abs(a[1] - b[1]) < 1e-7)
    assert widget.select_wire_segment(wire_id, horizontal)
    before = copy.deepcopy(widget.document)
    old_path = widget._wire_items[wire_id].path()
    other_path = widget._wire_items[other_id].path()
    changed = widget.move_selected_segment(0, -35)
    cleanup_app.processEvents()
    if changed:
        assert len(edits) == 1
        assert_simple_route(widget._display_routes[wire_id])
        item = widget._component_items[valve_id]
        box = next(p for p in item.primitives if p["type"] == "polyline" and p.get("closed") and not p.get("fill"))
        body = QPainterPath()
        body.addRect(item.mapRectToScene(primitive_path(box).boundingRect()).adjusted(-.5, -.5, .5, .5))
        assert not stroke(widget._wire_items[wire_id].path()).intersects(body)
        assert widget.document.wire(wire_id).bends == widget._display_routes[wire_id][1:-1]
    else:
        assert widget.document == before and not edits
        assert widget._wire_items[wire_id].path() == old_path
    assert_exact_ports(widget, wire_id)
    assert widget.document.wire(other_id) == before.wire(other_id)
    assert widget._wire_items[other_id].path() == other_path
    assert widget.document.netlist() == before.netlist()


@pytest.mark.parametrize("has_valid_preview", [False, True])
def test_invalid_drag_position_keeps_the_last_clean_preview_or_makes_no_edit(
        cleanup_canvas, cleanup_app, has_valid_preview):
    widget, wire_id, other_id, _, edits = cleanup_canvas
    points = widget._display_routes[wire_id]
    index = next(index for index, (a, b) in enumerate(zip(points, points[1:]))
                 if abs(a[1] - b[1]) < 1e-7)
    assert widget.select_wire_segment(wire_id, index)
    a, b = points[index:index + 2]
    start = QPointF((a[0] + b[0]) / 2, -(a[1] + b[1]) / 2)
    before = copy.deepcopy(widget.document)
    original = copy.deepcopy(widget._display_routes[wire_id])
    assert widget.start_segment_drag(start)
    if has_valid_preview:
        assert widget.update_segment_drag(start + QPointF(0, 4))
        clean = copy.deepcopy(widget._display_routes[wire_id])
        assert clean != original
    else:
        clean = original
    # This puts the requested short horizontal span inside the valve body.
    assert not widget.update_segment_drag(start + QPointF(0, 35))
    assert widget.document == before and not edits
    assert widget._display_routes[wire_id] == clean
    changed = widget.finish_segment_drag()
    cleanup_app.processEvents()
    assert changed is has_valid_preview
    assert len(edits) == int(has_valid_preview)
    assert widget._display_routes[wire_id] == clean
    assert_simple_route(clean)
    assert_exact_ports(widget, wire_id)
    if has_valid_preview:
        assert widget.document.wire(wire_id).bends == clean[1:-1]
    else:
        assert widget.document == before
    assert widget.document.wire(other_id) == before.wire(other_id)
    assert widget.document.netlist() == before.netlist()


def test_cleaned_drag_preview_commit_reload_and_single_undo_match(cleanup_app, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[2])))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    from manifold_studio.gui import MainWindow
    window = MainWindow()
    try:
        widget = window.circuit_widget
        doc, wire_id, other_id, _ = valve_cylinder_document(widget.library)
        assert window._commit_circuit(doc)
        widget.set_document(doc)
        cleanup_app.processEvents()
        before = copy.deepcopy(window.project)
        count = window._history.state_count
        assert widget.select_wire_segment(wire_id, longest_vertical(widget, wire_id))
        a, b = widget._display_routes[wire_id][widget._selected_segment[1]:widget._selected_segment[1] + 2]
        start = QPointF((a[0] + b[0]) / 2, -(a[1] + b[1]) / 2)
        assert widget.start_segment_drag(start)
        for offset in (-1, -3, -4):
            assert widget.update_segment_drag(start + QPointF(offset, 0))
        preview = copy.deepcopy(widget._display_routes[wire_id])
        assert_simple_route(preview)
        assert window.project == before and window._history.state_count == count
        assert widget.finish_segment_drag()
        cleanup_app.processEvents()
        after = copy.deepcopy(window.project)
        assert window._history.state_count == count + 1
        assert widget._display_routes[wire_id] == preview
        assert after.circuit.wire(wire_id).bends == preview[1:-1]
        assert after.circuit.wire(other_id) == before.circuit.wire(other_id)
        assert after.circuit.netlist() == before.circuit.netlist()
        destination = tmp_path / "cleaned-segment.manifold.json"
        model.save_project(after, destination)
        restored = model.load_project(destination)
        assert restored == after
        widget.set_document(restored.circuit)
        assert widget._display_routes[wire_id] == preview
        assert window.undo_project() and window.project == before
        assert window.redo_project() and window.project == after
        assert not warnings
    finally:
        window.project_name.setText(window.project.name)
        window.dirty = False
        window.close()
        window.deleteLater()
        cleanup_app.processEvents()
