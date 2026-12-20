"""Small vector editor for the user's DXF hydraulic symbol library."""
from __future__ import annotations

import copy
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGraphicsItem,
    QGraphicsScene, QGraphicsView, QHBoxLayout, QInputDialog, QLabel,
    QLineEdit, QListWidget, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .circuit_widget import geometry_bounds, paint_primitives
from .symbol_library import validate_primitives, validate_ports


def translated_primitive(primitive, dx, dy):
    result = copy.deepcopy(primitive)
    kind = result['type']
    if kind == 'line':
        for x, y in (('x1','y1'),('x2','y2')): result[x] += dx; result[y] += dy
    elif kind in ('circle','arc'): result['cx'] += dx; result['cy'] += dy
    elif kind == 'polyline': result['points'] = [[x+dx,y+dy] for x,y in result['points']]
    elif kind == 'text': result['x'] += dx; result['y'] += dy
    return result


class EditablePrimitive(QGraphicsItem):
    def __init__(self, editor, index, primitive, port=False):
        super().__init__()
        self.editor, self.index, self.primitive, self.port = editor,index,primitive,port
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable | QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        if port:
            self.bounds=QRectF(primitive['x']-2,-primitive['y']-2,4,4)
        else:self.bounds=geometry_bounds([primitive]).adjusted(-1,-1,1,1)

    def boundingRect(self):return self.bounds

    def paint(self,painter,option,widget=None):
        if self.isSelected():
            painter.setPen(QPen(QColor('#2788b0'),.25,Qt.PenStyle.DashLine));painter.setBrush(Qt.BrushStyle.NoBrush);painter.drawRect(self.bounds)
        if self.port:
            p=self.primitive;painter.setPen(QPen(QColor('#2387a4'),.35));painter.setBrush(QColor('#e2f7ff'))
            painter.drawEllipse(QPointF(p['x'],-p['y']),.9,.9)
            font=painter.font();font.setPixelSize(3);painter.setFont(font);painter.drawText(QPointF(p['x']+1.4,-p['y']-1),p['id'])
        else:paint_primitives(painter,[self.primitive])

    def mouseReleaseEvent(self,event):
        super().mouseReleaseEvent(event)
        dx,dy=round(self.pos().x(),2),round(-self.pos().y(),2)
        if dx or dy:
            # Rebuild only after Qt has finished this item's mouse callback.
            self.editor.move_element(self.index,dx,dy,self.port)


class EditorScene(QGraphicsScene):
    def __init__(self,editor):
        super().__init__(editor);self.editor=editor;self.first=None
        self.setSceneRect(-100,-80,200,160)

    def drawBackground(self,painter,rect):
        painter.fillRect(rect,QColor('#ffffff'))
        if rect.width()>2000 or rect.height()>2000:return
        pen=QPen(QColor('#e7edf2'));pen.setCosmetic(True);painter.setPen(pen)
        for x in range(math.floor(rect.left()/5)*5,math.ceil(rect.right()/5)*5+1,5):painter.drawLine(QPointF(x,rect.top()),QPointF(x,rect.bottom()))
        for y in range(math.floor(rect.top()/5)*5,math.ceil(rect.bottom()/5)*5+1,5):painter.drawLine(QPointF(rect.left(),y),QPointF(rect.right(),y))
        painter.setPen(QPen(QColor('#b6cbd7'),0));painter.drawLine(QPointF(0,rect.top()),QPointF(0,rect.bottom()));painter.drawLine(QPointF(rect.left(),0),QPointF(rect.right(),0))

    def mousePressEvent(self,event):
        tool=self.editor.tool.currentData()
        if event.button()!=Qt.MouseButton.LeftButton or tool=='select':super().mousePressEvent(event);return
        x,y=round(event.scenePos().x()),round(-event.scenePos().y())
        if tool=='port':
            existing={p['id'] for p in self.editor.ports};n=1
            while str(n) in existing:n+=1
            self.editor.ports.append(dict(id=str(n),name=str(n),x=x,y=y));self.editor.schedule_render();event.accept();return
        if tool=='text':
            text,ok=QInputDialog.getText(self.editor,'Symbol text','Text')
            if ok and text:self.editor.primitives.append(dict(type='text',x=x,y=y,text=text,height=2.5,rotation=0));self.editor.schedule_render()
            event.accept();return
        if self.first is None:
            self.first=(x,y);self.editor.hint.setText('Click the second point.');event.accept();return
        x1,y1=self.first;self.first=None
        if (x,y)==(x1,y1):event.accept();return
        if tool=='line':p=dict(type='line',x1=x1,y1=y1,x2=x,y2=y)
        elif tool=='rect':p=dict(type='polyline',points=[[x1,y1],[x,y1],[x,y],[x1,y]],closed=True)
        else:p=dict(type='circle',cx=x1,cy=y1,r=math.hypot(x-x1,y-y1))
        self.editor.primitives.append(p);self.editor.schedule_render();self.editor.hint.setText('Draw another shape, or choose Select to move existing elements.');event.accept()


class EditorView(QGraphicsView):
    def __init__(self,scene,editor):
        super().__init__(scene);self.editor=editor
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag);self.scale(5,5)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)

    def wheelEvent(self,event):
        factor=1.15 if event.angleDelta().y()>0 else 1/1.15
        if .5<=self.transform().m11()*factor<=30:self.scale(factor,factor)
        event.accept()

    def keyPressEvent(self,event):
        if event.key() in (Qt.Key.Key_Delete,Qt.Key.Key_Backspace):self.editor.delete_selected();event.accept()
        elif event.key()==Qt.Key.Key_Escape:self.editor.tool.setCurrentIndex(0);self.scene().first=None;event.accept()
        else:super().keyPressEvent(event)


class SymbolEditorDialog(QDialog):
    """Draw, move, edit, or remove linework and connection anchors, then save DXF."""
    def __init__(self,library,symbol_id=None,parent=None):
        super().__init__(parent)
        self.library,self.symbol_id=library,symbol_id
        entry=library.get(symbol_id) if symbol_id else {}
        self.primitives=library.geometry(symbol_id) if symbol_id else []
        self.ports=copy.deepcopy(entry.get('ports',[]));self.sources=copy.deepcopy(entry.get('sources',[]))
        self.description=entry.get('description','')
        self.saved_entry=None;self._loading=False;self._render_pending=False
        self.setWindowTitle('Edit hydraulic symbol' if symbol_id else 'New hydraulic symbol');self.setObjectName('symbolEditor');self.resize(940,670)
        layout=QVBoxLayout(self)
        form=QHBoxLayout();self.name=QLineEdit(entry.get('name','Custom symbol'));self.name.setObjectName('symbolEditorName')
        self.category=QLineEdit(entry.get('category','Custom'));form.addWidget(QLabel('Name'));form.addWidget(self.name,2);form.addWidget(QLabel('Category'));form.addWidget(self.category,1)
        self.reference_prefix=QLineEdit(entry.get('reference_prefix','SYM'));self.reference_prefix.setMaximumWidth(70)
        form.addWidget(QLabel('Tag prefix'));form.addWidget(self.reference_prefix);layout.addLayout(form)
        row=QHBoxLayout();self.tool=QComboBox();self.tool.setObjectName('symbolDrawTool')
        for text,key in [('Select / move','select'),('Line','line'),('Rectangle','rect'),('Circle','circle'),('Text','text'),('Connection port','port')]:self.tool.addItem(text,key)
        row.addWidget(self.tool)
        delete=QPushButton('Delete selected');delete.clicked.connect(self.delete_selected);row.addWidget(delete)
        fit=QPushButton('Fit');fit.clicked.connect(self.fit_view);row.addWidget(fit);row.addStretch();layout.addLayout(row)
        splitter=QSplitter();layout.addWidget(splitter,1)
        self.scene=EditorScene(self);self.view=EditorView(self.scene,self);self.view.setObjectName('symbolDrawingCanvas');splitter.addWidget(self.view)
        side=QWidget();side.setMaximumWidth(270);v=QVBoxLayout(side);v.addWidget(QLabel('DRAWING ELEMENTS / PORTS'))
        self.elements=QListWidget();self.elements.currentRowChanged.connect(self._list_selected);v.addWidget(self.elements,1)
        self.properties=QTableWidget(0,2);self.properties.setHorizontalHeaderLabels(['Property','Value']);self.properties.horizontalHeader().setStretchLastSection(True);self.properties.verticalHeader().hide();v.addWidget(self.properties,1)
        apply=QPushButton('Apply element values');apply.clicked.connect(self.apply_element_values);v.addWidget(apply);splitter.addWidget(side);splitter.setSizes([650,250])
        self.hint=QLabel('Select a draw tool and click points. Drag elements to move them. Ports define the wire attachment positions.');self.hint.setWordWrap(True);self.hint.setTextFormat(Qt.TextFormat.PlainText);layout.addWidget(self.hint)
        self.error=QLabel();self.error.setWordWrap(True);self.error.setStyleSheet('color:#a44932;');self.error.setTextFormat(Qt.TextFormat.PlainText);layout.addWidget(self.error)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.scene.selectionChanged.connect(self._scene_selected);self.tool.currentIndexChanged.connect(self._tool_changed)
        self.render_elements();self.fit_view()

    def _tool_changed(self,*_):
        self.scene.first=None
        select=self.tool.currentData()=='select'
        for item in self.scene.items():item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable,select)
        self.view.setCursor(Qt.CursorShape.ArrowCursor if select else Qt.CursorShape.CrossCursor)
        self.hint.setText('Select and drag an element to move it.' if select else 'Click to place a port/text, or click two points to draw. Esc cancels a drawing operation.')

    def schedule_render(self):
        if not self._render_pending:
            from PySide6.QtCore import QTimer
            self._render_pending=True;QTimer.singleShot(0,self.render_elements)

    def render_elements(self):
        self._render_pending=False;selected=self.elements.currentRow();self._loading=True
        try:
            self.scene.clear();self.elements.clear();self.items=[]
            for index,p in enumerate(self.primitives):
                item=EditablePrimitive(self,index,p);self.scene.addItem(item);self.items.append(item);self.elements.addItem(f'{index+1}. {p["type"].title()}')
            for index,p in enumerate(self.ports):
                item=EditablePrimitive(self,index,p,True);self.scene.addItem(item);self.items.append(item);self.elements.addItem('Port '+p['id']+' · '+p.get('name',''))
            self.elements.setCurrentRow(min(selected,self.elements.count()-1))
            self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-30,-30,30,30).united(QRectF(-40,-30,80,60)))
        finally:self._loading=False
        self._list_selected(self.elements.currentRow());self._tool_changed()

    def move_element(self,index,dx,dy,port=False):
        if port:
            self.ports[index]['x']+=dx;self.ports[index]['y']+=dy
        else:self.primitives[index]=translated_primitive(self.primitives[index],dx,dy)
        self.schedule_render()

    def _selected_data(self):
        index=self.elements.currentRow()
        if index<0:return None,None,False
        port=index>=len(self.primitives);actual=index-len(self.primitives) if port else index
        return (self.ports if port else self.primitives)[actual],actual,port

    def _list_selected(self,row):
        if self._loading:return
        self._loading=True
        try:
            for index,item in enumerate(self.items):item.setSelected(index==row)
            p,_,_=self._selected_data();self.properties.setRowCount(0)
            if p:
                import json
                for key,value in p.items():
                    if key=='type':continue
                    r=self.properties.rowCount();self.properties.insertRow(r)
                    name=QTableWidgetItem(key);name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable);self.properties.setItem(r,0,name)
                    self.properties.setItem(r,1,QTableWidgetItem(json.dumps(value) if isinstance(value,(list,bool)) else str(value)))
        finally:self._loading=False

    def _scene_selected(self):
        if self._loading:return
        for index,item in enumerate(self.items):
            if item.isSelected():self.elements.setCurrentRow(index);return

    def apply_element_values(self):
        p,index,port=self._selected_data()
        if p is None:return
        try:
            import json
            updated=copy.deepcopy(p)
            for row in range(self.properties.rowCount()):
                key=self.properties.item(row,0).text();value=self.properties.item(row,1).text()
                old=p[key]
                if isinstance(old,(list,bool)):new=json.loads(value)
                elif isinstance(old,(float,int)):
                    new=float(value)
                    if not math.isfinite(new):raise ValueError('Values must be finite.')
                else:new=value
                updated[key]=new
            candidate=copy.deepcopy(self.ports if port else self.primitives);candidate[index]=updated
            if port:self.ports=validate_ports(candidate)
            else:self.primitives=validate_primitives(candidate)
            self.render_elements();self.error.clear()
        except Exception as exc:self.error.setText(str(exc))

    def delete_selected(self):
        _,index,port=self._selected_data()
        if index is not None:
            (self.ports if port else self.primitives).pop(index);self.schedule_render()

    def fit_view(self):
        bounds=self.scene.itemsBoundingRect()
        if not bounds.isNull():self.view.fitInView(bounds.adjusted(-7,-7,7,7),Qt.AspectRatioMode.KeepAspectRatio)
        else:self.view.resetTransform();self.view.scale(5,5);self.view.centerOn(0,0)

    def accept(self):
        try:
            self.saved_entry=self.library.save_symbol(self.name.text().strip(),self.category.text().strip(),self.primitives,self.ports,
                                                      symbol_id=self.symbol_id,sources=self.sources,description=self.description,
                                                      reference_prefix=self.reference_prefix.text().strip())
        except Exception as exc:self.error.setText(str(exc));return
        super().accept()
