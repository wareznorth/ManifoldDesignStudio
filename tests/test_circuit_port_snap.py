"""Connection insertion snaps to exact circuit ports in viewport pixels."""
import copy
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsItem

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget
from manifold_studio.symbol_library import SymbolLibrary


@pytest.fixture(scope='session')
def snap_app():
    return QApplication.instance() or QApplication([])


def snapshot(left):
    x = -4. if left else 4.
    return {'name': 'Original snap test anchor',
            'primitives': [dict(type='polyline', points=[[0,-3],[x,-3],[x,3],[0,3]], closed=True)],
            'ports': [dict(id='P', name='Connection', x=0., y=0.)]}


@pytest.fixture
def snap_canvas(snap_app):
    widget= CircuitWidget(library=SymbolLibrary())
    widget.resize(1250,800); widget.show()
    doc=circuit.CircuitDocument(name='Original port snapping fixture')
    first=doc.add_component('original:left','LEFT',snapshot(True),-40,0)
    last=doc.add_component('original:right','RIGHT',snapshot(False),40,0)
    widget.set_document(doc)
    widget.view.resetTransform(); widget.view.scale(4,4); widget.view.centerOn(0,0)
    snap_app.processEvents()
    changes=[]
    widget.document_changed.connect(lambda value: changes.append(copy.deepcopy(value)))
    yield widget, circuit.CircuitEndpoint(first.id,'P'), circuit.CircuitEndpoint(last.id,'P'), changes
    widget.close(); widget.deleteLater()
    QApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete); snap_app.processEvents()


def scene_offset(widget,endpoint,dx,dy):
    """Offset an exact port by logical viewport pixels, without rounding."""
    transform=widget.view.viewportTransform()
    inverse,valid=transform.inverted(); assert valid
    return inverse.map(transform.map(widget._port_position(endpoint))+QPointF(dx,dy))


def view_offset(widget,endpoint,dx,dy):
    point=widget.view.viewportTransform().map(widget._port_position(endpoint))+QPointF(dx,dy)
    return QPoint(round(point.x()),round(point.y()))


@pytest.mark.parametrize('scale',[.25,1.,4.,16.])
def test_snap_radius_is_constant_in_viewport_pixels_across_zoom(snap_canvas,scale):
    widget,start,_,changes=snap_canvas
    widget.view.resetTransform();widget.view.scale(scale,scale)
    widget.set_mode('wire')
    assert widget._nearest_port(scene_offset(widget,start,0,11.5))==start
    assert widget._nearest_port(scene_offset(widget,start,0,12.5)) is None
    assert not changes


def test_nearest_rotated_live_port_is_used_instead_of_saved_component_coordinates(snap_canvas):
    widget,start,_,changes=snap_canvas
    doc=widget.document
    component=doc.component(start.component_id)
    component.symbol_snapshot['ports'][0]['x']=4
    component.symbol_snapshot['ports'][0]['y']=-2
    component.rotation=90
    widget.set_document(doc);widget.set_mode('wire')
    item=widget._component_items[start.component_id]
    item.setPos(item.pos()+QPointF(25,10))
    port=item.childItems()[0].scenePos()
    assert widget._nearest_port(port)==start
    saved=circuit.port_position(component,'P')
    assert widget._nearest_port(QPointF(saved[0],-saved[1])) is None
    assert not changes and widget.document==doc


def test_dense_ports_choose_nearest_eligible_target_and_exclude_start(snap_canvas):
    widget,start,_,changes=snap_canvas
    doc=widget.document
    component=doc.component(start.component_id)
    component.symbol_snapshot['ports']=[dict(id='A',name='A',x=-3.,y=0.),dict(id='B',name='B',x=3.,y=0.)]
    widget.set_document(doc);widget.view.resetTransform();widget.view.scale(1,1);widget.set_mode('wire')
    a=circuit.CircuitEndpoint(component.id,'A');b=circuit.CircuitEndpoint(component.id,'B')
    assert widget._nearest_port(scene_offset(widget,a,1,0))==a
    assert widget._nearest_port(scene_offset(widget,b,-1,0))==b
    widget.port_clicked(a.component_id,a.port_id)
    assert widget._nearest_port(widget._port_position(a))==b
    midpoint=(widget._port_position(a)+widget._port_position(b))/2
    assert widget._nearest_port(midpoint)==b
    assert not changes


def test_near_clicks_on_canvas_insert_one_exact_connection_and_preview_snaps(snap_canvas,snap_app):
    widget,start,end,changes=snap_canvas
    widget.set_mode('wire')
    # Ten pixels lies outside the tiny port artwork at the ordinary4x zoom.
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=view_offset(widget,start,0,-10))
    snap_app.processEvents()
    assert widget._wire_start==start and widget._wire_preview is not None
    assert not changes and not widget.document.wires
    QTest.mouseMove(widget.view.viewport(),view_offset(widget,end,0,10));snap_app.processEvents()
    assert widget._port_snap==end
    assert widget._wire_preview.path().currentPosition()==widget._port_position(end)
    marker=widget._port_snap_item
    assert marker is not None
    assert marker.acceptedMouseButtons()==Qt.MouseButton.NoButton
    assert marker.flags() & QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=view_offset(widget,end,0,10))
    snap_app.processEvents()
    assert len(changes)==1 and len(widget.document.wires)==1
    wire=widget.document.wires[0]
    assert (wire.start,wire.end)==(start,end)
    assert widget._wire_start is None and widget._wire_preview is None
    assert widget._port_snap is None and widget._port_snap_item is None


def test_empty_click_does_not_use_previous_hover_target(snap_canvas,snap_app):
    widget,start,end,changes=snap_canvas
    widget.set_mode('wire');widget.port_clicked(start.component_id,start.port_id)
    widget._draw_wire_preview(scene_offset(widget,end,0,9))
    assert widget._port_snap==end
    empty=widget.view.mapFromScene(QPointF(0,-30))
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=empty);snap_app.processEvents()
    assert not changes and not widget.document.wires and widget._wire_start==start
    assert widget._port_snap is None
    # Complete without a preceding mouse move, proving click-time recomputation.
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=view_offset(widget,end,0,9))
    snap_app.processEvents()
    assert len(changes)==1 and widget.document.wires[0].end==end


@pytest.mark.parametrize('cancel',['escape','mode','document'])
def test_cancel_removes_snap_marker_preview_and_pending_start_without_edit(snap_canvas,snap_app,cancel):
    widget,start,end,changes=snap_canvas
    widget.set_mode('wire');widget.port_clicked(start.component_id,start.port_id)
    widget._draw_wire_preview(scene_offset(widget,end,0,9))
    assert widget._port_snap==end
    before=widget.document
    if cancel=='escape':
        QTest.keyClick(widget.view,Qt.Key.Key_Escape)
    elif cancel=='mode':
        widget.set_mode('select')
    else:
        widget.set_document(before)
    snap_app.processEvents()
    assert widget._wire_start is None and widget._wire_preview is None
    assert widget._port_snap is None and widget._port_snap_item is None
    assert widget.document==before and not changes


def test_leaving_zooming_and_panning_refresh_hover_without_committing(snap_canvas,snap_app):
    widget,start,end,changes=snap_canvas
    widget.set_mode('wire');widget.port_clicked(start.component_id,start.port_id)
    for action in ('leave','wheel','pan'):
        widget._draw_wire_preview(scene_offset(widget,end,0,9))
        assert widget._port_snap==end
        if action=='leave':
            QApplication.sendEvent(widget.view,QEvent(QEvent.Type.Leave))
            expected=None
            assert not widget._wire_preview.isVisible()
        elif action=='wheel':
            location=QPointF(view_offset(widget,end,0,9))
            event=QWheelEvent(location,location,QPoint(0,0),QPoint(0,120),Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier,Qt.ScrollPhase.ScrollUpdate,False)
            QApplication.sendEvent(widget.view.viewport(),event)
            expected=widget._nearest_port(widget.view.mapToScene(location.toPoint()))
        else:
            location=view_offset(widget,end,0,9)
            QTest.mousePress(widget.view.viewport(),Qt.MouseButton.MiddleButton,pos=location)
            assert widget._port_snap is None and not widget._wire_preview.isVisible()
            QTest.mouseRelease(widget.view.viewport(),Qt.MouseButton.MiddleButton,pos=location)
            expected=widget._nearest_port(widget.view.mapToScene(location))
        snap_app.processEvents()
        assert widget._port_snap==expected
        assert (widget._port_snap_item is None)==(expected is None)
        assert widget._wire_start==start and not changes and not widget.document.wires


def test_conflicting_names_remain_rejected_after_a_snapped_click(snap_canvas,snap_app):
    widget,start,end,changes=snap_canvas
    doc=widget.document
    doc.assign_port_net(start.component_id,start.port_id,'PRESSURE')
    doc.assign_port_net(end.component_id,end.port_id,'TANK')
    widget.set_document(doc);widget.set_mode('wire')
    for endpoint in (start,end):
        QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=view_offset(widget,endpoint,0,9))
        snap_app.processEvents()
    assert widget.document==doc and not changes
    assert 'line' in widget.status.text().lower()


def test_near_port_click_in_select_mode_does_not_start_a_connection(snap_canvas,snap_app):
    widget,start,_,changes=snap_canvas
    widget.set_mode('select')
    before=widget.document
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=view_offset(widget,start,0,9))
    snap_app.processEvents()
    assert widget._wire_start is None and widget.document==before and not changes
