"""Individual circuit runs can be adjusted without moving their port anchors."""
import copy
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from manifold_studio import circuit, model
from manifold_studio.circuit_widget import CircuitWidget, shifted_wire_segment
from manifold_studio.symbol_library import SymbolLibrary


@pytest.fixture(scope='session')
def segment_app():
    return QApplication.instance() or QApplication([])


def snapshot(left):
    x = -4. if left else 4.
    return {'name': 'Original routing anchor',
            'primitives': [dict(type='polyline', points=[[0,-3],[x,-3],[x,3],[0,3]], closed=True)],
            'ports': [dict(id='P', name='Connection', x=0., y=0.)]}


@pytest.fixture
def segment_canvas(segment_app):
    widget = CircuitWidget(library=SymbolLibrary())
    widget.resize(1250, 800); widget.show()
    doc = circuit.CircuitDocument(name='Original editable route fixture')
    # Keep labels out of this fixture's permitted coarse movement envelope.
    # Separate coverage below checks that an actual label blocks a move.
    first = doc.add_component('original:left', 'L', snapshot(True), -40, 0)
    last = doc.add_component('original:right', 'R', snapshot(False), 40, 0)
    wire = doc.connect((first.id, 'P'), (last.id, 'P'), 'SUPPLY')
    widget.set_document(doc); widget.fit_view(); segment_app.processEvents()
    changes = []
    widget.document_changed.connect(lambda value: changes.append(copy.deepcopy(value)))
    yield widget, wire.id, changes
    widget.close(); widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); segment_app.processEvents()


def longest(widget, wire_id, horizontal=True):
    points = widget._display_routes[wire_id]
    candidates = []
    for index, (a,b) in enumerate(zip(points, points[1:])):
        if abs(a[1]-b[1]) < 1e-7 if horizontal else abs(a[0]-b[0]) < 1e-7:
            candidates.append((abs(b[0]-a[0])+abs(b[1]-a[1]), index))
    assert candidates
    return max(candidates)[1]


def selected_midpoint(widget):
    wire_id, index = widget._selected_segment
    a,b = widget._display_routes[wire_id][index:index+2]
    return QPointF((a[0]+b[0])/2, (a[1]+b[1])/2)


@pytest.mark.parametrize('points,index,dx,dy,expected', [
    ([(0,0),(10,0)],0,7,2,[(0,0),(2.5,0),(2.5,2),(7.5,2),(7.5,0),(10,0)]),
    ([(0,0),(0,10)],0,2,7,[(0,0),(0,2.5),(2,2.5),(2,7.5),(0,7.5),(0,10)]),
    ([(0,0),(10,0),(10,10),(20,10)],1,3,8,[(0,0),(13,0),(13,10),(20,10)]),
    ([(0,0),(10,0),(10,10)],0,0,-2,[(0,0),(2.5,0),(2.5,-2),(10,-2),(10,10)]),
    ([(0,0),(0,10),(10,10)],1,0,2,[(0,0),(0,12),(7.5,12),(7.5,10),(10,10)]),
])
def test_segment_shift_preserves_ports_and_orthogonal_jogs(points,index,dx,dy,expected):
    before = copy.deepcopy(points)
    assert shifted_wire_segment(points,index,dx,dy) == expected
    assert points == before


def test_select_and_arrow_keys_adjust_only_segment_with_fine_and_coarse_steps(segment_canvas,segment_app):
    widget, wire_id, changes = segment_canvas
    before = widget.document
    assert widget.select_wire_segment(wire_id,longest(widget,wire_id))
    initial = selected_midpoint(widget).y()
    for key, modifiers, delta in [(Qt.Key.Key_Up,Qt.KeyboardModifier.NoModifier,1),
                                  (Qt.Key.Key_Down,Qt.KeyboardModifier.ShiftModifier,-.1),
                                  (Qt.Key.Key_Up,Qt.KeyboardModifier.ControlModifier,10)]:
        QTest.keyClick(widget.view,key,modifiers); segment_app.processEvents()
        initial += delta
        assert selected_midpoint(widget).y() == pytest.approx(initial)
    assert len(changes) == 3
    assert widget.document.components == before.components
    assert widget.document.wire(wire_id).start == before.wire(wire_id).start
    assert widget.document.wire(wire_id).end == before.wire(wire_id).end
    assert widget.document.netlist() == before.netlist()
    assert widget._segment_handle_position(*widget._selected_segment) is not None


def test_parallel_arrow_noop_and_text_field_arrow_do_not_route(segment_canvas,segment_app):
    widget,wire_id,changes = segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    before=widget.document
    QTest.keyClick(widget.view,Qt.Key.Key_Right); segment_app.processEvents()
    widget.net_input.setFocus(); widget.net_input.setCursorPosition(0)
    QTest.keyClick(widget.net_input,Qt.Key.Key_Right); segment_app.processEvents()
    assert widget.net_input.cursorPosition() == 1
    assert widget.document == before and not changes


def test_vertical_segment_uses_left_right_without_moving_components(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    doc=widget.document
    target=doc.wire(wire_id).end.component_id
    doc.move_component(target,40,30)
    widget.set_document(doc)
    widget.select_wire_segment(wire_id,longest(widget,wire_id,horizontal=False))
    before=selected_midpoint(widget).x()
    # The initial automatic run lies on the left symbol's right clearance
    # boundary. Move outward first; moving inward must be blocked.
    QTest.keyClick(widget.view,Qt.Key.Key_Right); segment_app.processEvents()
    assert selected_midpoint(widget).x()==pytest.approx(before+1)
    QTest.keyClick(widget.view,Qt.Key.Key_Left,Qt.KeyboardModifier.ShiftModifier); segment_app.processEvents()
    assert selected_midpoint(widget).x()==pytest.approx(before+.9)
    assert len(changes)==2 and widget.document.components==doc.components


def test_vertical_run_cannot_slide_inside_its_component_clearance(segment_canvas, segment_app):
    widget, wire_id, changes = segment_canvas
    doc = widget.document
    doc.move_component(doc.wire(wire_id).end.component_id, 40, 30)
    widget.set_document(doc)
    widget.select_wire_segment(wire_id, longest(widget, wire_id, horizontal=False))
    before = widget._wire_items[wire_id].path()
    QTest.keyClick(widget.view, Qt.Key.Key_Left)
    segment_app.processEvents()
    assert widget.document == doc and not changes
    assert widget._wire_items[wire_id].path() == before
    assert 'component' in widget.status.text()


def test_repeated_nudges_accumulate_before_the_deferred_scene_render(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    assert widget.move_selected_segment(0,-2)
    assert widget.move_selected_segment(0,-3)
    segment_app.processEvents()
    assert selected_midpoint(widget).y()==pytest.approx(-5)
    assert len(changes)==2


def test_routing_rejection_restores_the_visible_route_without_history(segment_canvas,monkeypatch):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    original=widget._refresh_wire_paths
    before=widget.document; path=widget._wire_items[wire_id].path()
    def reject_preview(*args):
        if widget._route_preview:
            raise ValueError('No clear route for this segment.')
        return original(*args)
    monkeypatch.setattr(widget,'_refresh_wire_paths',reject_preview)
    assert not widget.move_selected_segment(0,-4)
    assert widget.document==before and not changes and not widget._route_preview
    assert widget._wire_items[wire_id].path()==path
    assert 'No clear route' in widget.status.text()


def test_dragged_span_cannot_be_rerouted_into_stairs_around_a_component_tag(segment_canvas, segment_app):
    widget, wire_id, changes = segment_canvas
    doc = widget.document
    component = doc.component(doc.wire(wire_id).start.component_id)
    component.tag = 'LEFT_BLOCKING_LABEL'
    widget.set_document(doc)
    widget.select_wire_segment(wire_id, longest(widget, wire_id))
    # MainWindow registers Windows fonts, so a label can be narrower after other
    # GUI tests run. Target the actual painted ink, beyond the short port lead,
    # instead of assuming a four-letter label reaches a fixed six-unit move.
    item = widget._component_items[component.id]
    font = QFont('Segoe UI'); font.setPixelSize(3); font.setBold(True)
    ink = QFontMetricsF(font).tightBoundingRect(component.tag)
    ink.translate(item.bounds.left() + 2, item.bounds.top() + 3)
    ink = item.mapRectToScene(ink)
    a, b = widget._display_routes[wire_id][widget._selected_segment[1]:widget._selected_segment[1]+2]
    assert min(a[0], b[0]) + 5 < ink.center().x() < max(a[0], b[0]) - 5
    target_y = -ink.center().y()
    assert target_y > widget._routing_obstacles()[component.id][3]
    original = widget._wire_items[wire_id].path()
    assert not widget.move_selected_segment(0, target_y - selected_midpoint(widget).y())
    segment_app.processEvents()
    assert widget.document == doc and not changes
    assert widget._wire_items[wire_id].path() == original
    assert 'label' in widget.status.text()


def test_drag_has_live_preview_one_release_edit_and_exact_port_anchors(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    midpoint=selected_midpoint(widget)
    start=QPointF(midpoint.x(),-midpoint.y())
    before=widget.document
    widget.start_segment_drag(start)
    assert widget.update_segment_drag(start+QPointF(0,-3))
    assert widget.update_segment_drag(start+QPointF(0,-6))
    assert widget.document==before and not changes
    assert selected_midpoint(widget).y()==pytest.approx(midpoint.y()+6)
    assert widget.finish_segment_drag()
    segment_app.processEvents()
    assert len(changes)==1 and widget.document.wire(wire_id).bends
    assert widget._display_routes[wire_id][0]==(-40,0)
    assert widget._display_routes[wire_id][-1]==(40,0)


def test_escape_cancels_drag_and_plain_click_adds_no_history(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    midpoint=selected_midpoint(widget); start=QPointF(midpoint.x(),-midpoint.y())
    before=widget.document; route=copy.deepcopy(widget._display_routes[wire_id])
    widget.start_segment_drag(start); widget.update_segment_drag(start+QPointF(0,-7))
    QTest.keyClick(widget.view,Qt.Key.Key_Escape); segment_app.processEvents()
    assert widget._segment_drag is None and widget._display_routes[wire_id]==route
    assert widget.document==before and not changes
    widget.start_segment_drag(start)
    assert not widget.finish_segment_drag() and not changes


def test_real_canvas_mouse_drag_selects_the_run_and_commits_once(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    points=widget._display_routes[wire_id]
    index=longest(widget,wire_id); a,b=points[index:index+2]
    source=QPointF((a[0]+b[0])/2,-(a[1]+b[1])/2)
    start=widget.view.mapFromScene(source); end=widget.view.mapFromScene(source+QPointF(0,5))
    QTest.mousePress(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=start)
    event=QMouseEvent(QEvent.Type.MouseMove,QPointF(end),QPointF(end),Qt.MouseButton.NoButton,
                      Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget.view.viewport(),event)
    assert not changes and widget._selected_segment
    QTest.mouseRelease(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=end)
    segment_app.processEvents()
    assert len(changes)==1
    assert selected_midpoint(widget).y()==pytest.approx(-5,abs=.5)


def test_invalid_move_is_rejected_and_auto_route_reset_is_one_edit(segment_canvas,segment_app):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    before=widget.document
    assert not widget.move_selected_segment(0,200001)
    assert widget.document==before and not changes
    assert widget.move_selected_segment(0,5)
    segment_app.processEvents()
    assert len(changes)==1
    widget.auto_route_selection(); segment_app.processEvents()
    assert len(changes)==2 and not widget.document.wire(wire_id).bends


def test_manual_route_survives_project_save_and_reload(segment_canvas,segment_app,tmp_path):
    widget,wire_id,changes=segment_canvas
    widget.select_wire_segment(wire_id,longest(widget,wire_id))
    assert widget.move_selected_segment(0,6)
    segment_app.processEvents()
    saved=copy.deepcopy(widget._display_routes[wire_id])
    path=tmp_path/'routed.manifold.json'
    model.save_project(model.Project(circuit=widget.document),path)
    restored=model.load_project(path)
    widget.set_document(restored.circuit)
    assert widget._display_routes[wire_id]==saved
    assert len(changes)==1
