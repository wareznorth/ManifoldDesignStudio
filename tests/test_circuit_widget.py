"""Circuit canvas transactions, editable DXF symbols, ports, and 3D links."""
import copy
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from manifold_studio import circuit
from manifold_studio.circuit_widget import CircuitWidget, ComponentItem, WireItem
from manifold_studio.symbol_editor import SymbolEditorDialog, translated_primitive
from manifold_studio.symbol_library import SymbolLibrary, read_dxf


@pytest.fixture(scope='session')
def circuit_app(): return QApplication.instance() or QApplication([])


@pytest.fixture
def canvas(circuit_app, tmp_path, monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    library=SymbolLibrary.user_default()
    entry=library.save_symbol('Original canvas fixture','Testing',[
        dict(type='polyline',points=[[-10,-7],[10,-7],[10,7],[-10,7]],closed=True),
        dict(type='polyline',points=[[-2,-2],[3,0],[-2,2]],closed=True,fill=True),
    ],[dict(id='A',name='Left',x=-10,y=0),dict(id='B',name='Right',x=10,y=0)],reference_prefix='V')
    widget=CircuitWidget(library=library);widget.resize(1100,760);widget.show();circuit_app.processEvents()
    changes=[];widget.document_changed.connect(lambda doc:changes.append(copy.deepcopy(doc)))
    yield widget,entry,changes
    widget.close();widget.deleteLater();circuit_app.processEvents()


def place(widget,entry,circuit_app,x=-30,y=0):
    result=widget.place_symbol_at(x,y,entry['id']);circuit_app.processEvents()
    assert result is not None,widget.status.text()
    return result


def select_component(widget,component_id):
    widget.scene.clearSelection();widget._component_items[component_id].setSelected(True)


def connect_pair(widget,first,second,circuit_app):
    widget.set_mode('wire');widget.port_clicked(first.id,'B');widget.port_clicked(second.id,'A');circuit_app.processEvents()
    assert len(widget.document.wires)==1,widget.status.text()
    return widget.document.wires[0]


def test_palette_search_category_and_snapshot_place(canvas,circuit_app):
    widget,entry,changes=canvas
    widget.search.setText('canvas fixture')
    assert widget.symbol_list.count()==1
    widget.category.setCurrentText('Testing');assert widget.symbol_list.count()==1
    item=widget.symbol_list.item(0);widget._symbol_chosen(item)
    component=widget.place_symbol_at(13.4,-7.6);circuit_app.processEvents()
    assert (component.x,component.y)==(13,-8)
    assert component.tag=='V1' and component.symbol_snapshot['ports']==entry['ports']
    assert any(p.get('fill') for p in component.symbol_snapshot['primitives'])
    assert len(changes)==1 and len(widget._component_items)==1
    # Later library editing cannot mutate the snapshot already on the circuit.
    before=widget.document
    widget.library.save_symbol('Changed fixture','Testing',[dict(type='circle',cx=0,cy=0,r=4)],[],symbol_id=entry['id'])
    assert widget.document==before


def test_real_canvas_click_places_once_without_destroying_scene_callback(canvas,circuit_app):
    widget,entry,changes=canvas
    widget._selected_symbol=entry['id'];widget.set_mode('place')
    point=widget.view.mapFromScene(QPointF(10,-15))
    QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=point);circuit_app.processEvents()
    assert len(widget.document.components)==1 and len(changes)==1
    assert widget.mode=='select'
    assert widget.document.components[0].x==pytest.approx(10,abs=1)
    assert widget.document.components[0].y==pytest.approx(15,abs=1)


def test_move_rotate_delete_are_semantic_edits_and_input_doc_is_detached(canvas,circuit_app):
    widget,entry,changes=canvas
    component=place(widget,entry,circuit_app)
    old=widget.document;widget.move_component(component.id,12,15);circuit_app.processEvents()
    select_component(widget,component.id);widget.rotate_selection();circuit_app.processEvents()
    assert old.component(component.id).x==-30 and old.component(component.id).rotation==0
    assert widget.document.component(component.id).rotation==90
    assert len(changes)==3
    select_component(widget,component.id);widget.delete_selection();circuit_app.processEvents()
    assert widget.document.is_empty and len(changes)==4


def test_real_symbol_drag_commits_once_on_release(canvas,circuit_app):
    widget,entry,changes=canvas
    component=place(widget,entry,circuit_app,0,0)
    start=widget.view.mapFromScene(QPointF(0,0));end=widget.view.mapFromScene(QPointF(15,-10))
    QTest.mousePress(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=start)
    position=QPointF(end)
    event=QMouseEvent(QEvent.Type.MouseMove,position,position,Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget.view.viewport(),event)
    assert len(changes)==1
    QTest.mouseRelease(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=end);circuit_app.processEvents()
    assert len(changes)==2
    assert (widget.document.component(component.id).x,widget.document.component(component.id).y)==pytest.approx((15,10),abs=1)


def test_real_port_clicks_connect_and_wires_follow_component_moves(canvas,circuit_app):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    widget.set_mode('wire')
    for component,port in ((first,'B'),(second,'A')):
        x,y=circuit.port_position(component,port)
        QTest.mouseClick(widget.view.viewport(),Qt.MouseButton.LeftButton,pos=widget.view.mapFromScene(QPointF(x,-y)))
        circuit_app.processEvents()
    assert len(widget.document.wires)==1 and len(changes)==3
    wire=widget.document.wires[0];old_path=widget._wire_items[wire.id].path()
    widget.move_component(first.id,-45,15);circuit_app.processEvents()
    assert widget._wire_items[wire.id].path()!=old_path
    assert widget.document.wires[0].start.component_id==first.id


def test_port_and_wire_net_names_are_editable_and_highlighted(canvas,circuit_app):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    wire=connect_pair(widget,first,second,circuit_app)
    widget.scene.clearSelection();widget._wire_items[wire.id].setSelected(True)
    widget.net_input.setText('WORK_A');widget.apply_wire_net();circuit_app.processEvents()
    assert widget.document.wire(wire.id).net=='WORK_A'
    assert widget.net_tree.topLevelItem(0).text(0)=='WORK_A'
    select_component(widget,first.id)
    row=next(row for row in range(widget.port_table.rowCount()) if widget.port_table.item(row,0).text()=='B')
    assert widget.port_table.item(row,1).text()=='WORK_A'
    widget.port_table.item(row,1).setText('PRESSURE');circuit_app.processEvents()
    assert widget.document.wire(wire.id).net=='PRESSURE'
    assert widget.document.component(first.id).port_nets['B']=='PRESSURE'
    item=widget.net_tree.topLevelItem(0);widget._highlight_net(item,0)
    assert wire.id in widget._net_highlight_wires
    before=widget.document;widget.delete_selection();circuit_app.processEvents()
    assert widget.document==before  # Inspecting a net must not arm bulk deletion.


def test_conflicting_net_connection_is_rejected_inline_without_document_edit(canvas,circuit_app):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    doc=widget.document;doc.assign_port_net(first.id,'B','PRESSURE');doc.assign_port_net(second.id,'A','RETURN');widget.set_document(doc)
    before=widget.document;count=len(changes)
    widget.set_mode('wire');widget.port_clicked(first.id,'B');widget.port_clicked(second.id,'A');circuit_app.processEvents()
    assert widget.document==before and len(changes)==count
    assert 'line' in widget.status.text().lower()
    assert 'click a blue' not in widget.status.text().lower()


def test_invalid_tag_preserves_document_and_selection(canvas,circuit_app):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    select_component(widget,second.id);before=widget.document;count=len(changes)
    widget.tag_input.setText(first.tag);widget.apply_properties();circuit_app.processEvents()
    assert widget.document==before and len(changes)==count
    assert widget._selected_component().id==second.id


def test_linked_manifold_feature_is_explicit_and_show_signal_only_on_button(canvas,circuit_app):
    widget,entry,changes=canvas
    component=place(widget,entry,circuit_app)
    show=[];widget.request_select_feature.connect(show.append)
    widget.set_manifold_features([dict(id='feature-one',name='Top cartridge',face='TOP')])
    select_component(widget,component.id);widget.feature_link.setCurrentIndex(1);widget.apply_properties();circuit_app.processEvents()
    assert widget.document.component(component.id).manifold_feature_id=='feature-one'
    assert not show
    widget.select_component_by_manifold_feature('feature-one');assert not show
    widget._show_linked_feature();assert show==['feature-one']


def test_deleting_component_removes_incident_wire_in_one_edit(canvas,circuit_app):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    connect_pair(widget,first,second,circuit_app);select_component(widget,first.id);count=len(changes)
    widget.delete_selection();circuit_app.processEvents()
    assert len(widget.document.components)==1 and not widget.document.wires and len(changes)==count+1


def test_keyboard_escape_rotation_and_shared_undo_signal(canvas,circuit_app):
    widget,entry,changes=canvas
    component=place(widget,entry,circuit_app);select_component(widget,component.id)
    QTest.keyClick(widget.view,Qt.Key.Key_R);circuit_app.processEvents()
    assert widget.document.component(component.id).rotation==90
    undo=[];widget.undo_requested.connect(lambda:undo.append(True))
    QTest.keyClick(widget.view,Qt.Key.Key_Z,Qt.KeyboardModifier.ControlModifier);assert undo==[True]
    widget.set_mode('wire');widget.port_clicked(component.id,'A')
    QTest.keyClick(widget.view,Qt.Key.Key_Escape);assert widget.mode=='select' and widget._wire_start is None


def test_dxf_export_contains_original_symbols_ports_tags_and_net_names(canvas,circuit_app,tmp_path,monkeypatch):
    widget,entry,changes=canvas
    first=place(widget,entry,circuit_app,-30);second=place(widget,entry,circuit_app,30)
    wire=connect_pair(widget,first,second,circuit_app)
    doc=widget.document;doc.assign_net(wire.id,'PRESSURE');widget.set_document(doc)
    path=tmp_path/'original-circuit.dxf'
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *args:(str(path),'DXF'))
    widget.export_circuit_dxf()
    primitives=read_dxf(path);texts={p['text'] for p in primitives if p['type']=='text'}
    assert first.tag in texts and second.tag in texts and 'PRESSURE' in texts and 'A' in texts and 'B' in texts
    assert any(p.get('fill') for p in primitives)
    assert len(widget.document.components)==2


def test_selected_library_symbol_exports_as_editable_dxf(canvas,circuit_app,tmp_path,monkeypatch):
    widget,entry,changes=canvas
    widget.search.setText('canvas fixture');widget.symbol_list.setCurrentRow(0)
    path=tmp_path/'original-symbol-export.dxf'
    monkeypatch.setattr(QFileDialog,'getSaveFileName',lambda *args:(str(path),'DXF'))
    widget.export_symbol_dxf()
    assert read_dxf(path)==widget.library.geometry(entry['id'])
    assert not changes and widget.document.is_empty


def test_symbol_editor_saves_moved_linework_and_connection_ports(canvas,circuit_app):
    widget,entry,changes=canvas
    editor=SymbolEditorDialog(widget.library,entry['id'])
    original=copy.deepcopy(editor.primitives);original_ports=copy.deepcopy(editor.ports)
    editor.move_element(0,5,-3);editor.move_element(0,2,4,True);circuit_app.processEvents()
    editor.name.setText('Edited original symbol');editor.accept()
    assert editor.saved_entry['id']==entry['id']
    assert widget.library.geometry(entry['id'])[0]==translated_primitive(original[0],5,-3)
    saved=widget.library.get(entry['id'])
    assert saved['ports'][0]['x']==original_ports[0]['x']+2
    assert saved['ports'][0]['y']==original_ports[0]['y']+4
    editor.deleteLater();circuit_app.processEvents()


def test_symbol_editor_cancel_and_invalid_save_preserve_library(canvas,circuit_app):
    widget,entry,changes=canvas
    before=widget.library.path.read_bytes();geometry=widget.library.geometry(entry['id'])
    editor=SymbolEditorDialog(widget.library,entry['id']);editor.primitives.clear();editor.name.setText('')
    editor.accept();assert editor.error.text();assert widget.library.path.read_bytes()==before
    editor.reject();assert widget.library.geometry(entry['id'])==geometry
    editor.deleteLater();circuit_app.processEvents()


def test_snapshot_and_input_document_remain_detached(canvas,circuit_app):
    widget,entry,changes=canvas
    component=place(widget,entry,circuit_app)
    document=widget.document;widget.set_document(document);document.components[0].tag='Outside edit'
    assert widget.document.components[0].tag!='Outside edit'
    changes[0].components[0].symbol_snapshot['primitives'].clear()
    assert widget.document.components[0].symbol_snapshot['primitives']


def test_symbol_editor_real_draw_tools_create_editable_dxf_geometry(canvas,circuit_app):
    widget,entry,changes=canvas
    editor=SymbolEditorDialog(widget.library);editor.show();circuit_app.processEvents()
    def click(x,y):
        QTest.mouseClick(editor.view.viewport(),Qt.MouseButton.LeftButton,
                         pos=editor.view.mapFromScene(QPointF(x,-y)))
        circuit_app.processEvents()
    editor.tool.setCurrentIndex(editor.tool.findData('line'));click(-10,0);click(10,0)
    editor.tool.setCurrentIndex(editor.tool.findData('rect'));click(-5,-5);click(5,5)
    editor.tool.setCurrentIndex(editor.tool.findData('circle'));click(0,10);click(3,10)
    editor.tool.setCurrentIndex(editor.tool.findData('port'));click(10,0)
    assert {p['type'] for p in editor.primitives}=={'line','polyline','circle'}
    assert len(editor.ports)==1
    editor.name.setText('Original drawn symbol');editor.reference_prefix.setText('TEST');editor.accept()
    saved=widget.library.get(editor.saved_entry['id'])
    assert saved['reference_prefix']=='TEST' and len(saved['ports'])==1
    assert len(widget.library.geometry(saved['id']))==3
    editor.deleteLater();circuit_app.processEvents()


def test_symbol_editor_invalid_property_edit_is_transactional(canvas,circuit_app):
    widget,entry,changes=canvas
    custom=widget.library.save_symbol('Original circle','Testing',[dict(type='circle',cx=0,cy=0,r=5)],[])
    editor=SymbolEditorDialog(widget.library,custom['id']);editor.elements.setCurrentRow(0)
    before=copy.deepcopy(editor.primitives)
    row=next(r for r in range(editor.properties.rowCount()) if editor.properties.item(r,0).text()=='r')
    editor.properties.item(row,1).setText('-2');editor.apply_element_values()
    assert editor.primitives==before and editor.error.text()
    editor.reject();editor.deleteLater();circuit_app.processEvents()
