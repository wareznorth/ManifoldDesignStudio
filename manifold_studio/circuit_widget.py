"""Editable hydraulic circuit canvas using portable DXF symbol snapshots."""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QBrush, QFont, QFontMetricsF, QIcon, QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QFrame,
    QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem, QGraphicsScene, QGraphicsSimpleTextItem,
    QGraphicsView, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSplitter, QTableWidget,
    QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QScrollArea,
    QDoubleSpinBox, QHeaderView, QSizePolicy,
)

from . import circuit
from .circuit_lines import build_line_geometry, separate_overlapping_routes
from .circuit_routing import RoutingError, route_around_obstacles, simplify_route
from .circuit_route_edit import edit_wire_segment, editable_run_index, shifted_wire_segment
from .symbol_library import SymbolLibrary


def primitive_path(p):
    """Convert DXF Y-up linework to the canvas's Y-down coordinate system."""
    path = QPainterPath()
    kind = p.get('type')
    if kind == 'line':
        path.moveTo(p['x1'], -p['y1']); path.lineTo(p['x2'], -p['y2'])
    elif kind == 'circle':
        path.addEllipse(QPointF(p['cx'], -p['cy']), p['r'], p['r'])
    elif kind == 'arc':
        rect = QRectF(p['cx'] - p['r'], -p['cy'] - p['r'], 2*p['r'], 2*p['r'])
        sweep = (p['end'] - p['start']) % 360
        path.arcMoveTo(rect, p['start']); path.arcTo(rect, p['start'], sweep or 360)
    elif kind == 'polyline':
        points = p.get('points', [])
        if points:
            path.moveTo(points[0][0], -points[0][1])
            for x, y in points[1:]: path.lineTo(x, -y)
            if p.get('closed'): path.closeSubpath()
    return path


def geometry_bounds(primitives, ports=()):
    rect = QRectF()
    for p in primitives:
        if p.get('type') == 'text':
            h = p.get('height', 2.5)
            lines = p.get('text', '').splitlines() or ['']
            box=QRectF(0,-h,max(h,max(map(len,lines))*h*.65),h*(1.3+1.2*(len(lines)-1)))
            transform=QTransform();transform.translate(p['x'],-p['y']);transform.rotate(-p.get('rotation',0))
            local=transform.mapRect(box)
        else:
            local = primitive_path(p).boundingRect()
        rect = local if rect.isNull() else rect.united(local)
    for port in ports:
        local = QRectF(port['x']-.7, -port['y']-.7, 1.4, 1.4)
        rect = local if rect.isNull() else rect.united(local)
    return rect if not rect.isNull() else QRectF(-10, -10, 20, 20)


def paint_primitives(painter, primitives, color=QColor('#25394a'), width=.38):
    for p in primitives:
        painter.save()
        pen = QPen(color, width)
        if p.get('dashed'): pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QBrush(color) if p.get('fill') else Qt.BrushStyle.NoBrush)
        if p.get('type') == 'text':
            painter.translate(p['x'], -p['y']); painter.rotate(-p.get('rotation', 0))
            h = p.get('height', 2.5)
            painter.scale(h/10., h/10.)
            font = QFont('Segoe UI'); font.setPixelSize(10); painter.setFont(font)
            for row,line in enumerate(p.get('text','').splitlines() or ['']):
                painter.drawText(QPointF(0,row*12),line)
        else:
            painter.drawPath(primitive_path(p))
        painter.restore()


def symbol_icon(primitives, ports):
    pixmap = QPixmap(80, 66); pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap); painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    bounds = geometry_bounds(primitives, ports).adjusted(-2, -2, 2, 2)
    scale = min(72/max(bounds.width(), 1), 58/max(bounds.height(), 1))
    painter.translate(40, 33); painter.scale(scale, scale); painter.translate(-bounds.center())
    paint_primitives(painter, primitives, width=.45)
    painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor('#2d8fab'))
    for port in ports: painter.drawEllipse(QPointF(port['x'], -port['y']), .65, .65)
    painter.end()
    return QIcon(pixmap)


def net_color(name):
    if not name: return QColor('#3b6676')
    hue = int.from_bytes(hashlib.sha256(name.casefold().encode()).digest()[:2], 'big') % 360
    return QColor.fromHsv(hue, 165, 165)


def _plain_label(text):
    item = QLabel(text); item.setTextFormat(Qt.TextFormat.PlainText); item.setWordWrap(True)
    return item


class CircuitScene(QGraphicsScene):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setSceneRect(-500, -350, 1000, 700)

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QColor('#ffffff'))
        if rect.width() > 5000 or rect.height() > 5000: return
        for spacing, color in ((5, '#edf1f4'), (25, '#dde5eb')):
            pen = QPen(QColor(color)); pen.setCosmetic(True); painter.setPen(pen)
            left = math.floor(rect.left()/spacing)*spacing
            top = math.floor(rect.top()/spacing)*spacing
            for x in range(int(left), int(rect.right())+spacing, spacing):
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            for y in range(int(top), int(rect.bottom())+spacing, spacing):
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.owner.mode == 'place':
            self.owner.place_symbol_at(event.scenePos().x(), -event.scenePos().y())
            event.accept(); return
        super().mousePressEvent(event)

class CircuitView(QGraphicsView):
    def __init__(self, scene, owner):
        super().__init__(scene)
        self.owner = owner
        self.setObjectName('circuitCanvas')
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.scale(4, 4)
        self._panning = None

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1/1.15
        scale = self.transform().m11()*factor
        if .25 <= scale <= 20: self.scale(factor, factor)
        if self.owner.mode == 'wire':
            self.owner._draw_wire_preview(self.mapToScene(event.position().toPoint()))
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.owner._clear_port_snap()
            if self.owner._wire_preview is not None: self.owner._wire_preview.hide()
            self._panning = event.position(); self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept(); return
        if event.button() == Qt.MouseButton.LeftButton and self.owner.mode == 'wire':
            endpoint = self.owner._update_port_snap(self.mapToScene(event.position().toPoint()))
            if endpoint is not None:
                self.owner.port_clicked(endpoint.component_id, endpoint.port_id)
            self.setFocus(); event.accept(); return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._panning is not None:
            delta = event.position() - self._panning; self._panning = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value()-round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value()-round(delta.y()))
            event.accept(); return
        if self.owner.mode == 'wire':
            self.owner._draw_wire_preview(self.mapToScene(event.position().toPoint()))
            event.accept(); return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and self._panning is not None:
            self._panning = None; self.unsetCursor()
            if self.owner.mode == 'wire':
                self.owner._draw_wire_preview(self.mapToScene(event.position().toPoint()))
            event.accept(); return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self.owner._clear_port_snap()
        if self.owner._wire_preview is not None: self.owner._wire_preview.hide()
        super().leaveEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if not self.owner.cancel_segment_drag():
                self.owner.clear_segment_selection()
                self.owner.set_mode('select')
            event.accept()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and self.owner._selected_segment:
            modifiers = event.modifiers()
            if modifiers & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
                super().keyPressEvent(event); return
            step = .1 if modifiers & Qt.KeyboardModifier.ShiftModifier else 10. if modifiers & Qt.KeyboardModifier.ControlModifier else 1.
            dx = -step if event.key() == Qt.Key.Key_Left else step if event.key() == Qt.Key.Key_Right else 0.
            dy = step if event.key() == Qt.Key.Key_Up else -step if event.key() == Qt.Key.Key_Down else 0.
            self.owner.move_selected_segment(dx, dy); event.accept()
        elif event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.owner.delete_selection(); event.accept()
        elif event.key() == Qt.Key.Key_R and not event.modifiers():
            self.owner.rotate_selection(); event.accept()
        elif event.matches(QKeySequence.StandardKey.Undo):
            self.owner.undo_requested.emit(); event.accept()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.owner.redo_requested.emit(); event.accept()
        else: super().keyPressEvent(event)


class PortItem(QGraphicsEllipseItem):
    def __init__(self, component, port):
        super().__init__(-.9, -.9, 1.8, 1.8, component)
        self.component, self.port = component, port
        self.setPos(port['x'], -port['y'])
        self.setPen(QPen(QColor('#ffffff'), .25)); self.setBrush(QColor('#2587a6'))
        self.setToolTip(f"Port {port['id']} · {port.get('name', port['id'])}")
        self.setZValue(3)

    def mousePressEvent(self, event):
        if self.component.owner.mode == 'wire' and event.button() == Qt.MouseButton.LeftButton:
            self.component.owner.port_clicked(self.component.component_id, self.port['id'])
            event.accept(); return
        event.ignore()


class ComponentItem(QGraphicsItem):
    def __init__(self, owner, component):
        super().__init__()
        self.owner, self.component_id = owner, component.id
        self.snapshot = component.symbol_snapshot
        self.primitives = self.snapshot.get('primitives', [])
        self.ports = self.snapshot.get('ports', [])
        self.bounds = geometry_bounds(self.primitives, self.ports).adjusted(-3, -7, 3, 4)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                      QGraphicsItem.GraphicsItemFlag.ItemIsMovable |
                      QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(component.x, -component.y); self.setRotation(-component.rotation)
        self.setZValue(1)
        self.setToolTip(f"{component.tag} · {self.snapshot.get('name', component.symbol_id)}")
        for port in self.ports: PortItem(self, port)

    def boundingRect(self): return self.bounds

    def paint(self, painter, option, widget=None):
        if self.isSelected() or self.component_id in self.owner._net_highlight_components:
            painter.setPen(QPen(QColor('#3586b5'), .3, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(62, 143, 181, 14)); painter.drawRoundedRect(self.bounds, 1, 1)
        paint_primitives(painter, self.primitives)
        component = next((c for c in self.owner._document.components if c.id == self.component_id), None)
        if component is None: return
        font = QFont('Segoe UI'); font.setPixelSize(3); font.setBold(True); painter.setFont(font)
        painter.setPen(QColor('#24495f'))
        painter.drawText(QPointF(self.bounds.left()+2, self.bounds.top()+3), component.tag)
        font.setPixelSize(2); font.setBold(False); painter.setFont(font)
        painter.setPen(QColor('#32778f'))
        for port in self.ports:
            painter.drawText(QPointF(port['x']+1.3, -port['y']-1), port['id'])

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and not self.owner._loading:
            self.owner._refresh_wire_paths(self.component_id)
        return result

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.owner.mode != 'select': return
        self.owner.commit_item_positions()


class WireItem(QGraphicsPathItem):
    def __init__(self, owner, wire):
        super().__init__()
        self.owner, self.wire_id = owner, wire.id
        self._label_position = QPointF()
        self._label_bounds = QRectF()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setZValue(-1)
        self.setToolTip(wire.net or 'Unnamed connection')
        self.refresh()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.owner.mode == 'select':
            index = self.owner._nearest_wire_segment(self.wire_id, event.scenePos())
            if index is not None:
                self.owner.select_wire_segment(self.wire_id, index)
                self.owner.start_segment_drag(event.scenePos())
                event.accept(); return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.owner._segment_drag is not None:
            self.owner.update_segment_drag(event.scenePos(), event.modifiers())
            event.accept(); return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.owner._segment_drag is not None:
            self.owner.update_segment_drag(event.scenePos(), event.modifiers())
            self.owner.finish_segment_drag()
            event.accept(); return
        super().mouseReleaseEvent(event)

    def hoverMoveEvent(self, event):
        index = self.owner._nearest_wire_segment(self.wire_id, event.scenePos()) if self.owner.mode == 'select' else None
        points = self.owner._display_routes.get(self.wire_id, [])
        if index is None:
            self.unsetCursor()
        else:
            a, b = points[index:index + 2]
            self.setCursor(Qt.CursorShape.SizeVerCursor if abs(a[1] - b[1]) < 1e-7 else Qt.CursorShape.SizeHorCursor)
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor(); super().hoverLeaveEvent(event)

    def refresh(self):
        wire = self.owner._document.wire(self.wire_id)
        self.prepareGeometryChange()
        has_label = bool(wire.net) and wire.id not in getattr(self.owner, '_routing_errors', {})
        self._label_position = self.owner._wire_label_position(wire) if has_label else QPointF()
        font = QFont('Segoe UI'); font.setPixelSize(3)
        self._label_bounds = (QRectF(self._label_position.x() - 1, self._label_position.y() - 4.5,
                                    QFontMetricsF(font).horizontalAdvance(wire.net) + 2, 6)
                              if has_label else QRectF())
        self.setPath(self.owner._wire_path(wire))
        pen = QPen(net_color(wire.net), .8 if self.wire_id in self.owner._net_highlight_wires else .65 if self.isSelected() else .45)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin); self.setPen(pen)

    def itemChange(self, change, value):
        result = super().itemChange(change, value)
        if (change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged and not self.owner._loading
                and any(w.id == self.wire_id for w in self.owner._document.wires)): self.refresh()
        return result

    def boundingRect(self):
        rect = super().boundingRect()
        if not self._label_bounds.isNull():
            rect = rect.united(self._label_bounds)
        return rect.adjusted(-1, -1, 1, 1)

    def shape(self):
        # An open bridge must be selectable along its stroke, without treating
        # the semicircle's interior as a filled connection/junction.
        stroker = QPainterPathStroker()
        stroker.setWidth(max(1.2, self.pen().widthF()))
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return stroker.createStroke(self.path())

    def paint(self,painter,option,widget=None):
        super().paint(painter,option,widget)
        selected = self.owner._selected_segment
        if self.isSelected() and selected and selected[0] == self.wire_id:
            point = self.owner._segment_handle_position(self.wire_id, selected[1])
            if point is not None:
                painter.save()
                painter.setPen(QPen(QColor('#b26c16'), .3)); painter.setBrush(QColor('#fff5db'))
                painter.drawRect(QRectF(point.x() - .65, point.y() - .65, 1.3, 1.3))
                painter.restore()
        wire = next((w for w in self.owner._document.wires if w.id == self.wire_id), None)
        if wire and wire.net and wire.id not in getattr(self.owner, '_routing_errors', {}):
            font=QFont('Segoe UI');font.setPixelSize(3);painter.setFont(font)
            painter.setPen(net_color(wire.net));painter.drawText(self._label_position,wire.net)


class CircuitWidget(QWidget):
    PORT_SNAP_RADIUS = 12.  # Logical viewport pixels, independent of drawing zoom.
    document_changed = Signal(object)
    undo_requested = Signal()
    redo_requested = Signal()
    request_select_feature = Signal(str)

    def __init__(self, parent=None, library=None):
        super().__init__(parent)
        self.setObjectName('circuitWorkspace')
        self._document = circuit.CircuitDocument()
        self._loading = False
        self._manifold_features = []
        self._component_items, self._wire_items = {}, {}
        self._display_routes = {}
        self._route_preview = {}
        self._selected_segment = None
        self._segment_anchor = None
        self._segment_drag = None
        self._line_geometry = {}
        self._line_jump_bounds = []
        self._net_highlight_components=set();self._net_highlight_wires=set()
        self._wire_start = self._wire_preview = None
        self._port_snap = self._port_snap_item = None
        self._selected_symbol = None
        self._render_pending = False
        self._selection_after = None
        self.mode = 'select'
        library_error = ''
        try: self.library = library if library is not None else SymbolLibrary.user_default()
        except Exception as exc:
            self.library = SymbolLibrary(); library_error = str(exc)
        self._build_ui()
        self.reload_library()
        if library_error: self.status.setText('User library unavailable: '+library_error)

    @property
    def document(self): return copy.deepcopy(self._document)

    def _build_ui(self):
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        bar = QFrame(); bar.setObjectName('viewbar'); tools = QHBoxLayout(bar)
        tools.setContentsMargins(14, 10, 14, 10)
        self.select_button = QPushButton('Select'); self.select_button.setCheckable(True)
        self.select_button.clicked.connect(lambda: self.set_mode('select')); tools.addWidget(self.select_button)
        self.wire_button = QPushButton('Connect ports'); self.wire_button.setCheckable(True)
        self.wire_button.setObjectName('circuitWireTool')
        self.wire_button.setToolTip('Click near a port to start, then near another port to connect. The highlighted port is the snap target. Esc cancels.')
        self.wire_button.clicked.connect(lambda: self.set_mode('wire')); tools.addWidget(self.wire_button)
        for title, method, name in [('Rotate', self.rotate_selection, 'circuitRotate'),
                                     ('Delete', self.delete_selection, 'circuitDelete'),
                                     ('Fit', self.fit_view, 'circuitFit')]:
            button = QPushButton(title); button.setObjectName(name); button.clicked.connect(method); tools.addWidget(button)
        self.auto_route_button = QPushButton('Auto route'); self.auto_route_button.setObjectName('circuitAutoRoute')
        self.auto_route_button.setToolTip('Reset the selected line to automatic routing. This is undoable.')
        self.auto_route_button.clicked.connect(self.auto_route_selection); tools.addWidget(self.auto_route_button)
        tools.addStretch()
        for title, method in [('Export DXF', self.export_circuit_dxf), ('Connection list', self.export_netlist)]:
            button = QPushButton(title); button.clicked.connect(method); tools.addWidget(button)
        outer.addWidget(bar)
        splitter = QSplitter(); splitter.setChildrenCollapsible(False); outer.addWidget(splitter, 1)
        palette = QWidget(); palette.setMinimumWidth(190); palette.setMaximumWidth(290)
        left = QVBoxLayout(palette); left.setContentsMargins(12, 14, 12, 12)
        left.addWidget(_plain_label('HYDRAULIC SYMBOLS'))
        self.search = QLineEdit(); self.search.setObjectName('symbolSearch'); self.search.setPlaceholderText('Search symbols…')
        left.addWidget(self.search)
        self.category = QComboBox(); left.addWidget(self.category)
        self.symbol_list = QListWidget(); self.symbol_list.setObjectName('hydraulicSymbolLibrary')
        self.symbol_list.setIconSize(QSize(64, 54))
        self.symbol_list.setWordWrap(True)
        self.symbol_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.symbol_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.symbol_list.setSpacing(3); left.addWidget(self.symbol_list, 1)
        self.symbol_list.itemClicked.connect(self._symbol_chosen)
        self.symbol_list.itemDoubleClicked.connect(lambda *_: self.edit_symbol())
        row = QHBoxLayout()
        for title, method in [('New', self.new_symbol), ('Edit', self.edit_symbol)]:
            button = QPushButton(title); button.clicked.connect(method); row.addWidget(button)
        left.addLayout(row)
        button = QPushButton('Import symbol DXF…'); button.setObjectName('importSymbolDxf')
        button.clicked.connect(self.import_symbol); left.addWidget(button)
        button = QPushButton('Export symbol DXF…'); button.setObjectName('exportSymbolDxf')
        button.clicked.connect(self.export_symbol_dxf); left.addWidget(button)
        self.library_note = _plain_label('Select a symbol, then click the canvas to place it. Double-click to edit its DXF drawing.')
        self.library_note.setStyleSheet('color:#758596;font-size:11px;'); left.addWidget(self.library_note)
        splitter.addWidget(palette)
        self.scene = CircuitScene(self); self.view = CircuitView(self.scene, self); splitter.addWidget(self.view)
        properties = QWidget();properties.setMinimumWidth(0)
        right = QVBoxLayout(properties); right.setContentsMargins(12, 14, 12, 12)
        self.selection_title = _plain_label('CIRCUIT COMPONENT'); right.addWidget(self.selection_title)
        form = QFormLayout()
        self.tag_input = QLineEdit(); self.tag_input.setObjectName('circuitComponentTag'); form.addRow('Tag', self.tag_input)
        self.x_input, self.y_input = QDoubleSpinBox(), QDoubleSpinBox()
        for box in (self.x_input, self.y_input): box.setRange(-100000, 100000); box.setDecimals(2); box.setSuffix(' mm')
        form.addRow('X', self.x_input); form.addRow('Y', self.y_input)
        self.rotation = QComboBox(); self.rotation.addItems(['0°', '90°', '180°', '270°']); form.addRow('Rotation', self.rotation)
        self.feature_link = QComboBox(); self.feature_link.setObjectName('circuitManifoldLink'); form.addRow('3D feature', self.feature_link)
        self.feature_link.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.feature_link.setMinimumContentsLength(8)
        for control in (self.tag_input,self.x_input,self.y_input,self.rotation,self.feature_link):
            control.setMinimumWidth(65);control.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        right.addLayout(form)
        self.apply_button = QPushButton('Apply component'); self.apply_button.clicked.connect(self.apply_properties); right.addWidget(self.apply_button)
        self.show_feature_button = QPushButton('Show linked feature in 3D'); self.show_feature_button.clicked.connect(self._show_linked_feature); right.addWidget(self.show_feature_button)
        right.addWidget(_plain_label('PORT CONNECTIONS'))
        self.port_table = QTableWidget(0, 2); self.port_table.setObjectName('circuitPortNets')
        self.port_table.setHorizontalHeaderLabels(['Port', 'Line name'])
        self.port_table.setToolTip('A port is a component connection, such as P, T, A, or B. Its line name identifies the connected ports and branches.')
        self.port_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.port_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.port_table.verticalHeader().hide(); self.port_table.setMinimumHeight(95); self.port_table.setMaximumHeight(145)
        self.port_table.cellChanged.connect(self._port_net_changed); right.addWidget(self.port_table)
        self.net_input = QLineEdit(); self.net_input.setPlaceholderText('Selected connection line name'); self.net_input.setObjectName('circuitNetName')
        self.net_input.setToolTip('Name the circuit line shared by connected ports and branches, such as PRESSURE or TANK.')
        right.addWidget(self.net_input)
        self.net_button = QPushButton('Apply line name'); self.net_button.clicked.connect(self.apply_wire_net); right.addWidget(self.net_button)
        right.addWidget(_plain_label('CIRCUIT LINES'))
        self.net_tree = QTreeWidget(); self.net_tree.setObjectName('circuitNetList')
        self.net_tree.setHeaderLabels(['Line name', 'Ports']); self.net_tree.setRootIsDecorated(False)
        self.net_tree.setToolTip('Circuit lines describe logical connections. A passage is a physical drilled channel in the 3D manifold.')
        self.net_tree.setMinimumHeight(110)
        self.net_tree.itemClicked.connect(self._highlight_net); right.addWidget(self.net_tree, 1)
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setWidget(properties)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(225);scroll.setMaximumWidth(310);scroll.setFrameShape(QFrame.Shape.NoFrame)
        splitter.addWidget(scroll); splitter.setSizes([220, 780, 240]); splitter.setStretchFactor(1, 1)
        self.status = _plain_label('Select a symbol to begin. Wheel: zoom · Middle-drag: pan · R: rotate · Delete: remove · Esc: select')
        self.status.setStyleSheet('padding:7px 12px;background:#edf3f6;color:#516b80;'); outer.addWidget(self.status)
        self.search.textChanged.connect(self._filter_symbols); self.category.currentIndexChanged.connect(self._filter_symbols)
        self.scene.selectionChanged.connect(self._selection_changed)
        self.set_mode('select'); self._selection_changed()

    def reload_library(self):
        try:
            self.library.reload(); self._entries = self.library.entries
            current = self.category.currentText()
            self.category.blockSignals(True); self.category.clear(); self.category.addItem('All categories')
            self.category.addItems(sorted({e.get('category', 'Custom') for e in self._entries}))
            self.category.setCurrentIndex(max(0, self.category.findText(current))); self.category.blockSignals(False)
            self._filter_symbols()
        except Exception as exc: self._error(exc)

    def _filter_symbols(self, *_):
        self.symbol_list.clear(); query = self.search.text().casefold()
        for entry in getattr(self, '_entries', []):
            if query not in (entry['name']+' '+entry.get('category','')).casefold(): continue
            if self.category.currentIndex() > 0 and entry.get('category') != self.category.currentText(): continue
            try: icon = symbol_icon(self.library.geometry(entry['id']), entry.get('ports', []))
            except Exception: icon = QIcon()
            item = QListWidgetItem(icon, entry['name']); item.setData(Qt.ItemDataRole.UserRole, entry['id'])
            item.setSizeHint(QSize(175, 76))
            item.setToolTip(entry.get('description', entry['name'])); self.symbol_list.addItem(item)

    def _symbol_chosen(self, item):
        self._selected_symbol = item.data(Qt.ItemDataRole.UserRole); self.set_mode('place')
        self.status.setText('Click the canvas to place '+item.text()+'. Esc returns to selection.')

    def _routing_error_message(self):
        errors = getattr(self, '_routing_errors', {})
        for wire in self._document.wires:
            if wire.id in errors:
                start = self._document.component(wire.start.component_id)
                end = self._document.component(wire.end.component_id)
                name = wire.net or f'{start.tag}.{wire.start.port_id} to {end.tag}.{wire.end.port_id}'
                return f'Cannot route {name}: {errors[wire.id]}'
        return ''

    def set_mode(self, mode):
        if mode != 'select':
            self.cancel_segment_drag()
            self.clear_segment_selection()
        self.mode = mode
        self._wire_start = None
        self._clear_port_snap()
        if self._wire_preview is not None:
            self.scene.removeItem(self._wire_preview); self._wire_preview = None
        self.select_button.setChecked(mode == 'select'); self.wire_button.setChecked(mode == 'wire')
        for item in self._component_items.values(): item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, mode == 'select')
        self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag if mode == 'select' else QGraphicsView.DragMode.NoDrag)
        self.view.setCursor(Qt.CursorShape.CrossCursor if mode in ('place', 'wire') else Qt.CursorShape.ArrowCursor)
        if mode == 'wire':
            self.status.setText(self._routing_error_message() or
                'Click near a blue connection port, then near another port. The highlighted port is the snap target. Esc cancels.')

    def set_document(self, document):
        selected = self._selected_id()
        anchor = self._segment_anchor
        self._route_preview.clear(); self._segment_drag = None
        self._selected_segment = self._segment_anchor = None
        self._document = copy.deepcopy(document)
        self._loading = True
        self._net_highlight_components.clear();self._net_highlight_wires.clear()
        self._clear_port_snap()
        self.scene.clear(); self._component_items.clear(); self._wire_items.clear(); self._wire_preview = self._wire_start = None
        self._line_geometry = {}
        try:
            for component in self._document.components:
                item = ComponentItem(self, component); self.scene.addItem(item); self._component_items[component.id] = item
            self._rebuild_line_geometry()
            for wire in self._document.wires:
                item = WireItem(self, wire); self.scene.addItem(item); self._wire_items[wire.id] = item
            if selected in self._component_items: self._component_items[selected].setSelected(True)
            elif selected in self._wire_items: self._wire_items[selected].setSelected(True)
            self.scene.setSceneRect(self.scene.itemsBoundingRect().adjusted(-150, -100, 150, 100).united(QRectF(-250,-175,500,350)))
        finally: self._loading = False
        self._selection_changed(); self._update_nets(); self.set_mode('select')
        if anchor and anchor[0] in self._wire_items and selected == anchor[0]:
            self._restore_segment_selection(anchor)

    def _edit(self, operation, message):
        try:
            candidate = copy.deepcopy(self._document); result = operation(candidate); candidate.validate()
            if candidate == self._document: return result
            self._selection_after = self._selected_id()
            self._document = candidate
            self.document_changed.emit(copy.deepcopy(candidate)); self.status.setText(message)
            if not self._render_pending:
                self._render_pending = True; QTimer.singleShot(0, self._render_after_edit)
            return result
        except Exception as exc:
            self._error(exc)
            if not self._render_pending:
                self._render_pending = True; QTimer.singleShot(0, self._render_after_edit)
            return None

    def _render_after_edit(self):
        self._render_pending = False
        mode, selected, message = self.mode, self._selection_after, self.status.text()
        self.set_document(self._document)
        if selected in self._component_items: self._component_items[selected].setSelected(True)
        elif selected in self._wire_items: self._wire_items[selected].setSelected(True)
        self._selection_after = None
        self.set_mode(mode)
        self.status.setText(self._routing_error_message() or message)

    def _next_tag(self, entry):
        name = (entry.get('name','')+' '+entry.get('category','')).casefold()
        prefix = entry.get('reference_prefix') or ('P' if 'pump' in name else 'M' if 'motor' in name else 'CYL' if 'cylinder' in name else 'G' if 'gauge' in name else 'T' if 'reservoir' in name else 'V')
        used = {c.tag.casefold() for c in self._document.components}; number = 1
        while (prefix+str(number)).casefold() in used: number += 1
        return prefix+str(number)

    def place_symbol_at(self, x, y, symbol_id=None):
        symbol_id = symbol_id or self._selected_symbol
        if not symbol_id: return None
        try:
            entry = self.library.get(symbol_id)
            snapshot = {**entry, 'primitives': self.library.geometry(symbol_id)}
            component = self._edit(lambda doc: doc.add_component(symbol_id, self._next_tag(entry), snapshot,
                                                                 round(x), round(y)), 'Placed '+entry['name'])
            if component is not None:
                self._selection_after = component.id
                self.set_mode('select')
                self.view.setFocus()
            return component
        except Exception as exc: self._error(exc); return None

    def move_component(self, component_id, x, y):
        return self._edit(lambda doc: doc.move_component(component_id, x, y), 'Moved circuit component')

    def commit_item_positions(self):
        changes=[]
        for component in self._document.components:
            item=self._component_items.get(component.id)
            if item is not None:
                x,y=round(item.pos().x()),round(-item.pos().y())
                if (x,y)!=(component.x,component.y):changes.append((component.id,x,y))
        if changes:
            def operation(doc):
                for component_id,x,y in changes:
                    item=doc.component(component_id);item.x,item.y=x,y
            self._edit(operation,'Moved circuit component' if len(changes)==1 else 'Moved circuit components')

    @staticmethod
    def _segment_descriptor(wire_id, points, index):
        a, b = points[index:index + 2]
        axis = 0 if abs(a[1] - b[1]) < 1e-7 else 1
        return wire_id, axis, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2

    def _nearest_wire_segment(self, wire_id, scene_point, axis=None, bounded=True):
        points = self._display_routes.get(wire_id, [])
        x, y = scene_point.x(), -scene_point.y()
        best = None
        for index, (a, b) in enumerate(zip(points, points[1:])):
            horizontal = abs(a[1] - b[1]) < 1e-7 and abs(a[0] - b[0]) > 1e-7
            vertical = abs(a[0] - b[0]) < 1e-7 and abs(a[1] - b[1]) > 1e-7
            if not (horizontal or vertical) or axis is not None and axis != (0 if horizontal else 1):
                continue
            px = min(max(x, min(a[0], b[0])), max(a[0], b[0]))
            py = min(max(y, min(a[1], b[1])), max(a[1], b[1]))
            distance = (x - px) ** 2 + (y - py) ** 2
            candidate = distance, -math.dist(a, b), index
            if best is None or candidate < best:
                best = candidate
        limit = max(2., 6. / max(.25, self.view.transform().m11()))
        return best[2] if best and (not bounded or best[0] <= limit * limit) else None

    def select_wire_segment(self, wire_id, segment_index):
        points = self._display_routes.get(wire_id, [])
        if wire_id not in self._wire_items or not 0 <= segment_index < len(points) - 1:
            return False
        try:
            segment_index = editable_run_index(points, segment_index)
            shifted_wire_segment(points, segment_index, 0, 0)
        except ValueError:
            return False
        self.scene.clearSelection()
        self._wire_items[wire_id].setSelected(True)
        self._selected_segment = wire_id, segment_index
        self._segment_anchor = self._segment_descriptor(wire_id, points, segment_index)
        self._wire_items[wire_id].update()
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)
        self.status.setText('Drag this segment sideways or use arrows: 1 mm; Shift: 0.1 mm; Ctrl: 10 mm. Esc cancels. Auto route resets the line.')
        return True

    def clear_segment_selection(self):
        previous = self._selected_segment
        self._selected_segment = self._segment_anchor = None
        if previous and previous[0] in self._wire_items:
            self._wire_items[previous[0]].update()

    def _restore_segment_selection(self, anchor):
        wire_id, axis, x, y = anchor
        index = self._nearest_wire_segment(wire_id, QPointF(x, -y), axis=axis, bounded=False)
        if index is None:
            self.clear_segment_selection(); return
        index = editable_run_index(self._display_routes[wire_id], index)
        self._selected_segment = wire_id, index
        self._segment_anchor = self._segment_descriptor(wire_id, self._display_routes[wire_id], index)
        if wire_id in self._wire_items:
            self._wire_items[wire_id].update()

    def _segment_handle_position(self, wire_id, index):
        points = self._display_routes.get(wire_id, [])
        if not 0 <= index < len(points) - 1:
            return None
        a, b = points[index:index + 2]
        horizontal = abs(a[1] - b[1]) < 1e-7
        target = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        choices = []
        for primitive in self._line_geometry.get(wire_id, []):
            if primitive['type'] != 'line':
                continue
            x, y = (primitive['x1'] + primitive['x2']) / 2, (primitive['y1'] + primitive['y2']) / 2
            if (min(a[0], b[0]) - 1e-7 <= x <= max(a[0], b[0]) + 1e-7
                    and min(a[1], b[1]) - 1e-7 <= y <= max(a[1], b[1]) + 1e-7
                    and (abs(primitive['y1'] - primitive['y2']) < 1e-7 if horizontal else abs(primitive['x1'] - primitive['x2']) < 1e-7)):
                choices.append((math.dist((x, y), target), x, y))
        if choices:
            _, x, y = min(choices)
            return QPointF(x, -y)
        return None

    def _preview_segment_route(self, wire_id, points, anchor, span=None):
        previous = copy.deepcopy(self._route_preview)
        visible_before = simplify_route(self._display_routes.get(wire_id, []))
        try:
            # Validate before changing the visible route or emitting any edit.
            candidate = copy.deepcopy(self._document)
            candidate.set_wire_bends(wire_id, points[1:-1])
            if span is not None:
                a, b = span
                horizontal = abs(a[1] - b[1]) < 1e-7
                for left, bottom, right, top in self._routing_obstacles().values():
                    blocked = (bottom + 1e-7 < a[1] < top - 1e-7 and
                               min(max(a[0], b[0]), right) > max(min(a[0], b[0]), left) + 1e-7
                               if horizontal else
                               left + 1e-7 < a[0] < right - 1e-7 and
                               min(max(a[1], b[1]), top) > max(min(a[1], b[1]), bottom) + 1e-7)
                    if blocked:
                        raise RoutingError('Cannot move that segment through a component or its label.')
            self._route_preview[wire_id] = points
            self._refresh_wire_paths()
            if span is not None:
                axis = 0 if horizontal else 1
                low, high = sorted((a[axis], b[axis]))
                cursor = low
                intervals = []
                visible = self._display_routes.get(wire_id, [])
                for p, q in zip(visible, visible[1:]):
                    if abs(p[1-axis] - a[1-axis]) < 1e-7 and abs(q[1-axis] - a[1-axis]) < 1e-7:
                        intervals.append(tuple(sorted((p[axis], q[axis]))))
                for start, end in sorted(intervals):
                    if start > cursor + 1e-7:
                        break
                    if end >= cursor:
                        cursor = end
                if cursor < high - 1e-7:
                    raise RoutingError('That move would force extra bends. Move the segment farther from the obstruction.')
            if simplify_route(self._display_routes.get(wire_id, [])) == visible_before:
                self._route_preview = previous
                self._refresh_wire_paths()
                return False
            self._restore_segment_selection(anchor)
            return True
        except Exception as exc:
            self._route_preview = previous
            self._refresh_wire_paths()
            self._error(exc)
            return False

    def _commit_segment_route(self, wire_id):
        points = self._route_preview.get(wire_id)
        if points is None:
            return False
        before = self._document
        self._edit(lambda doc: doc.set_wire_bends(wire_id, points[1:-1]), 'Adjusted circuit line routing')
        changed = self._document != before
        if not changed:
            self._route_preview.pop(wire_id, None)
            self._refresh_wire_paths()
        return changed

    def move_selected_segment(self, dx, dy):
        if self.mode != 'select' or not self._selected_segment or self._segment_drag is not None:
            return False
        wire_id, index = self._selected_segment
        points = self._display_routes.get(wire_id, [])
        try:
            edit = edit_wire_segment(points, index, dx, dy)
            moved = edit.points
        except ValueError as exc:
            self._error(exc); return False
        if moved == points:
            return False
        span = edit.span
        anchor = self._segment_descriptor(wire_id, span, 0)
        if not self._preview_segment_route(wire_id, moved, anchor, span):
            return False
        return self._commit_segment_route(wire_id)

    def start_segment_drag(self, scene_point):
        if not self._selected_segment:
            return False
        wire_id, index = self._selected_segment
        self._segment_drag = dict(wire_id=wire_id, index=index, point=QPointF(scene_point),
                                  points=copy.deepcopy(self._display_routes[wire_id]),
                                  anchor=self._segment_anchor, previews=copy.deepcopy(self._route_preview),
                                  changed=False, valid=True)
        return True

    def update_segment_drag(self, scene_point, modifiers=Qt.KeyboardModifier.NoModifier):
        drag = self._segment_drag
        if drag is None:
            return False
        step = .1 if modifiers & Qt.KeyboardModifier.ShiftModifier else 10. if modifiers & Qt.KeyboardModifier.ControlModifier else 1.
        dx = round((scene_point.x() - drag['point'].x()) / step) * step
        dy = round(-(scene_point.y() - drag['point'].y()) / step) * step
        try:
            edit = edit_wire_segment(drag['points'], drag['index'], dx, dy)
            moved = edit.points
        except ValueError as exc:
            self._error(exc)
            return False
        if moved == drag['points']:
            self._route_preview = copy.deepcopy(drag['previews'])
            self._refresh_wire_paths(); self._restore_segment_selection(drag['anchor'])
            drag['changed'] = False; drag['valid'] = True
            return True
        span = edit.span
        anchor = self._segment_descriptor(drag['wire_id'], span, 0)
        valid = self._preview_segment_route(drag['wire_id'], moved, anchor, span)
        if valid:
            drag['changed'] = True
            drag['valid'] = True
        return valid

    def finish_segment_drag(self):
        drag = self._segment_drag
        if drag is None:
            return False
        if not drag['valid']:
            self.cancel_segment_drag(); return False
        if not drag['changed']:
            self._segment_drag = None
            self._route_preview = drag['previews']
            self._refresh_wire_paths(); self._restore_segment_selection(drag['anchor'])
            return False
        self._segment_drag = None
        return self._commit_segment_route(drag['wire_id'])

    def cancel_segment_drag(self):
        drag = self._segment_drag
        if drag is None:
            return False
        self._segment_drag = None
        self._route_preview = drag['previews']
        self._refresh_wire_paths(); self._restore_segment_selection(drag['anchor'])
        self.status.setText('Line movement cancelled.')
        return True

    def auto_route_selection(self):
        wire_id = self._selected_id()
        if wire_id not in self._wire_items:
            self.status.setText('Select a line to reset its routing.'); return
        self.cancel_segment_drag()
        self._route_preview.pop(wire_id, None)
        self._edit(lambda doc: doc.set_wire_bends(wire_id, []), 'Restored automatic circuit line routing')
        self.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def _selected_id(self):
        for item in self.scene.selectedItems():
            if isinstance(item, ComponentItem): return item.component_id
            if isinstance(item, WireItem): return item.wire_id
        return None

    def _selected_component(self):
        selected = self._selected_id()
        return next((c for c in self._document.components if c.id == selected), None)

    def rotate_selection(self):
        component = self._selected_component()
        if component: self._edit(lambda doc: doc.rotate_component(component.id), 'Rotated '+component.tag)

    def delete_selection(self):
        component_ids=[item.component_id for item in self.scene.selectedItems() if isinstance(item,ComponentItem)]
        wire_ids=[item.wire_id for item in self.scene.selectedItems() if isinstance(item,WireItem)]
        if component_ids or wire_ids:
            def operation(doc):
                for component_id in component_ids:doc.remove_component(component_id)
                for wire_id in wire_ids:
                    if any(w.id==wire_id for w in doc.wires):doc.remove_wire(wire_id)
            self._edit(operation,'Deleted circuit selection')

    def _selection_changed(self):
        if self._loading: return
        self._loading = True
        try:
            component = self._selected_component(); wire_id = self._selected_id()
            for control in (self.tag_input, self.x_input, self.y_input, self.rotation, self.feature_link, self.apply_button): control.setEnabled(component is not None)
            self.show_feature_button.setEnabled(bool(component and component.manifold_feature_id))
            self.port_table.setRowCount(0)
            if component:
                self.selection_title.setText(component.symbol_snapshot.get('name', 'CIRCUIT COMPONENT'))
                self.tag_input.setText(component.tag); self.x_input.setValue(component.x); self.y_input.setValue(component.y)
                self.rotation.setCurrentIndex(int(component.rotation)//90)
                self._fill_feature_links(component.manifold_feature_id)
                port_nets=dict(getattr(component,'port_nets',{}))
                for wire in self._document.wires:
                    if wire.net:
                        for endpoint in (wire.start,wire.end):
                            if endpoint.component_id==component.id:port_nets[endpoint.port_id]=wire.net
                for port in component.symbol_snapshot.get('ports', []):
                    row = self.port_table.rowCount(); self.port_table.insertRow(row)
                    item = QTableWidgetItem(port['id']); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.port_table.setItem(row, 0, item)
                    self.port_table.setItem(row, 1, QTableWidgetItem(port_nets.get(port['id'], '')))
            else:
                self.selection_title.setText('CIRCUIT COMPONENT'); self.tag_input.clear(); self.feature_link.clear()
            wire = next((w for w in self._document.wires if w.id == wire_id), None)
            self.auto_route_button.setEnabled(wire is not None)
            if self._selected_segment and self._selected_segment[0] != wire_id:
                self.clear_segment_selection()
            self.net_input.setEnabled(wire is not None); self.net_button.setEnabled(wire is not None)
            self.net_input.setText(wire.net if wire else '')
        finally: self._loading = False

    def apply_properties(self):
        component = self._selected_component()
        if not component: return
        def operation(doc):
            target = doc.component(component.id); target.tag = self.tag_input.text().strip()
            target.x, target.y = self.x_input.value(), self.y_input.value()
            target.rotation = self.rotation.currentIndex()*90
            target.manifold_feature_id = self.feature_link.currentData()
        self._edit(operation, 'Updated '+component.tag)

    def _port_net_changed(self, row, column):
        if self._loading or column != 1: return
        component = self._selected_component()
        if not component: return
        port = self.port_table.item(row, 0).text(); name = self.port_table.item(row, 1).text().strip()
        self._edit(lambda doc: doc.assign_port_net(component.id, port, name), 'Updated port connection')

    def _fill_feature_links(self, selected=None):
        self.feature_link.clear(); self.feature_link.addItem('Not linked', None)
        for feature in self._manifold_features:
            self.feature_link.addItem(feature['name']+' · '+feature.get('face','').title(), feature['id'])
        index = self.feature_link.findData(selected)
        if selected and index < 0:
            self.feature_link.addItem('Missing feature', selected); index = self.feature_link.count()-1
        self.feature_link.setCurrentIndex(max(0,index))

    def set_manifold_features(self, features):
        self._manifold_features = copy.deepcopy(features); self._selection_changed()

    def set_selected_manifold_feature(self, feature_id): self.select_component_by_manifold_feature(feature_id)

    def select_component_by_manifold_feature(self, feature_id):
        if not feature_id: return
        matches = [c for c in self._document.components if c.manifold_feature_id == feature_id]
        if matches:
            self.scene.clearSelection(); self._component_items[matches[0].id].setSelected(True)

    def _show_linked_feature(self):
        component = self._selected_component()
        if component and component.manifold_feature_id: self.request_select_feature.emit(component.manifold_feature_id)

    def port_clicked(self, component_id, port_id):
        endpoint = circuit.CircuitEndpoint(component_id, port_id)
        if self._wire_start is None:
            self._wire_start = endpoint
            self._clear_port_snap()
            self._draw_wire_preview(self._port_position(endpoint), snap=False)
            self.status.setText('Choose the second port. The highlighted port is the snap target. Esc cancels the connection.'); return
        start = self._wire_start
        result=self._edit(lambda doc: doc.connect(start, endpoint), 'Connected circuit ports')
        message=self.status.text()
        self.set_mode('wire')
        if result is None:self.status.setText(message)

    def _port_position(self, endpoint):
        component = self._document.component(endpoint.component_id)
        x, y = circuit.port_position(component, endpoint.port_id)
        item = self._component_items.get(component.id)
        if item is not None:
            x += item.pos().x()-component.x; y += -item.pos().y()-component.y
        return QPointF(x, -y)

    def _wire_route(self, wire):
        """Logical route in DXF coordinates, including a live component drag."""
        if wire.id in self._route_preview:
            return list(self._route_preview[wire.id])
        start, end = self._port_position(wire.start), self._port_position(wire.end)
        points = [QPointF(x,-y) for x,y in wire.bends] if wire.bends else [QPointF((start.x()+end.x())/2,start.y()),QPointF((start.x()+end.x())/2,end.y())]
        return [(point.x(), -point.y()) for point in [start, *points, end]]

    def _wire_base_path(self, wire):
        """Anchor labels to their displayed lane before crossing bridges."""
        points = self._display_routes.get(wire.id)
        if points is None:
            points = self._wire_route(wire)
        if not points:
            return QPainterPath()
        path = QPainterPath(QPointF(points[0][0], -points[0][1]))
        for x, y in points[1:]:
            path.lineTo(x, -y)
        return path

    def _routing_obstacles(self):
        """World-space artwork and tag clearances, including live transforms."""
        obstacles = {}
        font = QFont('Segoe UI'); font.setPixelSize(3); font.setBold(True)
        metrics = QFontMetricsF(font)
        for component in self._document.components:
            item = self._component_items.get(component.id)
            if item is None:
                continue
            primitives = item.primitives
            body = geometry_bounds(primitives)
            # A bare port lead has no enclosed component body to bypass.
            if body.width() > 1e-7 and body.height() > 1e-7:
                padding = .5 if all(p['type'] == 'text' for p in primitives) else 3.
                rect = item.mapRectToScene(body).adjusted(-padding, -padding, padding, padding)
                obstacles[component.id] = (rect.left(), -rect.bottom(), rect.right(), -rect.top())
            tag = QRectF(item.bounds.left() + 1.5, item.bounds.top() - .5,
                         metrics.horizontalAdvance(component.tag) + 1, 4.5)
            rect = item.mapRectToScene(tag).adjusted(-1, -1, 1, 1)
            obstacles[component.id + ':tag'] = (rect.left(), -rect.bottom(), rect.right(), -rect.top())
        return obstacles

    def _rebuild_line_geometry(self):
        obstacles = self._routing_obstacles()
        self._routing_label_bounds = [QRectF(left, -top, right - left, top - bottom)
                                      for left, bottom, right, top in obstacles.values()]
        routes = {wire.id: self._wire_route(wire) for wire in self._document.wires}
        endpoints = {wire.id: ((wire.start.component_id, wire.start.port_id),
                              (wire.end.component_id, wire.end.port_id))
                     for wire in self._document.wires}
        errors = {}
        # Implicit midpoint bends are only a starting guess. Plan automatic
        # connections from their ports so obsolete bends cannot force loops.
        for wire in self._document.wires:
            if wire.bends or wire.id in self._route_preview:
                continue
            try:
                points = routes[wire.id]
                routes[wire.id] = route_around_obstacles([points[0], points[-1]], obstacles,
                    start_owner=wire.start.component_id, end_owner=wire.end.component_id,
                    orthogonal=True)
            except RoutingError as exc:
                errors[wire.id] = str(exc)
                routes[wire.id] = []
        # A detour may put two lanes on the same obstacle edge. Separate again
        # until both readability constraints hold, with a fixed work bound.
        for _ in range(6):
            separated = separate_overlapping_routes(routes, endpoints=endpoints, obstacles=obstacles)
            routed = {}
            for wire in self._document.wires:
                if wire.id in errors:
                    routed[wire.id] = []
                    continue
                try:
                    routed[wire.id] = simplify_route(route_around_obstacles(separated[wire.id], obstacles,
                        start_owner=wire.start.component_id, end_owner=wire.end.component_id))
                except RoutingError as exc:
                    if wire.id in self._route_preview:
                        raise
                    errors[wire.id] = str(exc)
                    routed[wire.id] = []
            check = separate_overlapping_routes(routed, endpoints=endpoints, obstacles=obstacles)
            unresolved = {wire_id for wire_id in routed if check[wire_id] != routed[wire_id]}
            if not unresolved:
                routes = routed
                break
            routes = routed
        else:
            if unresolved.intersection(self._route_preview):
                raise RoutingError('The adjusted segment cannot keep separate routes clear of components.')
            for wire_id in unresolved:
                errors[wire_id] = 'Move nearby components apart or adjust this line route.'
                routes[wire_id] = []
        self._routing_errors = errors
        self._display_routes = routes
        self._line_geometry = build_line_geometry(self._display_routes, endpoints=endpoints, separate_overlaps=False,
                                                  obstacles=tuple(obstacles.values()))
        ink = QPainterPath()
        for primitives in self._line_geometry.values():
            for primitive in primitives:
                ink.addPath(primitive_path(primitive))
        stroker = QPainterPathStroker(); stroker.setWidth(.8)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap); stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self._routing_ink = stroker.createStroke(ink)
        self._line_jump_bounds = [primitive_path(p).boundingRect().adjusted(-.8, -.8, .8, .8)
                                  for primitives in self._line_geometry.values()
                                  for p in primitives if p['type'] == 'arc']
        if errors:
            wire = next(w for w in self._document.wires if w.id in errors)
            self.status.setText(f'Cannot route {wire.net or "connection"}: {errors[wire.id]}')

    def _wire_label_position(self, wire):
        path = self._wire_base_path(wire)
        point = path.pointAtPercent(.5)
        font = QFont('Segoe UI'); font.setPixelSize(3)
        width = QFontMetricsF(font).horizontalAdvance(wire.net)
        angle = path.angleAtPercent(.5) % 180
        vertical = 45 < angle < 135
        if vertical:
            components = [self._document.component(endpoint.component_id) for endpoint in (wire.start, wire.end)]
            center = sum(self._component_items[item.id].pos().x() if item.id in self._component_items else item.x
                         for item in components) / 2
            # Place names outside neighboring vertical lanes rather than
            # writing through the next line as both lanes move to one side.
            parallel_x = [point.x()]
            for other_id, primitives in self._line_geometry.items():
                if other_id == wire.id:
                    continue
                for primitive in primitives:
                    if (primitive['type'] == 'line'
                            and abs(primitive['x2'] - primitive['x1']) < 1e-7
                            and abs(primitive['x1'] - point.x()) < width + 2
                            and min(-primitive['y1'], -primitive['y2']) <= point.y() <= max(-primitive['y1'], -primitive['y2'])):
                        parallel_x.append(primitive['x1'])
            if len(parallel_x) > 1:
                center = (min(parallel_x) + max(parallel_x)) / 2
            offset = -width - 1 if point.x() <= center else 1
        else:
            offset = -width / 2
        position = point + QPointF(offset, -1.5)
        # The same label anchor is exported to CAD. Keep text clear of jumps
        # even when a crossing lies exactly halfway along a named line.
        relevant = [bounds for bounds in self._line_jump_bounds
                    if bounds.right() >= position.x() and bounds.left() <= position.x() + width]
        for bounds in sorted(relevant, key=lambda rect: rect.top() if vertical else -rect.bottom()):
            text_bounds = QRectF(position.x(), position.y() - 3, max(width, .1), 4)
            if text_bounds.intersects(bounds):
                position.setY(bounds.bottom() + 4.5 if vertical else bounds.top() - 1.5)
                if not vertical:
                    position.setX(min(position.x(), bounds.left() - width - 1))
        # Keep line names beside the detour rather than printing across the
        # component body/tag that made it necessary. Slide along the run.
        for _ in range(3):
            text_bounds = QRectF(position.x(), position.y() - 3, max(width, .1), 4)
            blocked = [bounds for bounds in self._routing_label_bounds if text_bounds.intersects(bounds)]
            if not blocked:
                break
            candidates = []
            for bounds in blocked:
                if vertical:
                    candidates.extend((QPointF(position.x(), bounds.top() - 1.5),
                                       QPointF(position.x(), bounds.bottom() + 4.5)))
                else:
                    candidates.extend((QPointF(bounds.left() - width - 1, position.y()),
                                       QPointF(bounds.right() + 1, position.y())))
            def rank(candidate):
                rect = QRectF(candidate.x(), candidate.y() - 3, max(width, .1), 4)
                collisions = sum(rect.intersects(bounds) for bounds in self._routing_label_bounds)
                return collisions, (candidate - position).manhattanLength(), candidate.x(), candidate.y()
            position = min(candidates, key=rank)
        text_bounds = QRectF(position.x(), position.y() - 3, max(width, .1), 4)
        if self._routing_ink.intersects(text_bounds):
            # A midpoint can fall beside an elbow after detouring. Prefer a
            # clear label beside another straight run of the same connection.
            candidates = [position]
            runs = sorted((p for p in self._line_geometry.get(wire.id, []) if p['type'] == 'line'),
                          key=lambda p: -math.hypot(p['x2']-p['x1'], p['y2']-p['y1']))[:8]
            for run in runs:
                x, y = (run['x1']+run['x2'])/2, -(run['y1']+run['y2'])/2
                if abs(run['y2']-run['y1']) < 1e-7:
                    candidates.extend((QPointF(x-width/2, y-1.5), QPointF(x-width/2, y+4.5)))
                elif abs(run['x2']-run['x1']) < 1e-7:
                    candidates.extend((QPointF(x-width-1, y-1.5), QPointF(x+1, y-1.5)))
            def label_rank(candidate):
                rect = QRectF(candidate.x(), candidate.y()-3, max(width, .1), 4)
                blocked = sum(rect.intersects(bounds) for bounds in self._routing_label_bounds)
                return blocked + int(self._routing_ink.intersects(rect)), (candidate-position).manhattanLength(), candidate.x(), candidate.y()
            position = min(candidates, key=label_rank)
        return position

    def _wire_path(self, wire):
        """Visible/hit-testable linework; crossing marks never change intent."""
        primitives = self._line_geometry.get(wire.id)
        if primitives is None:
            return self._wire_base_path(wire)
        path = QPainterPath()
        for primitive in primitives:
            piece = primitive_path(primitive)
            if not path.isEmpty() and not piece.isEmpty() and (path.currentPosition() - piece.pointAtPercent(0)).manhattanLength() < 1e-7:
                path.connectPath(piece)
            else:
                path.addPath(piece)
        return path

    def _nearest_port(self, point):
        """Find a nearby drawn anchor using screen distance, including rotation."""
        transform = self.view.viewportTransform()
        cursor = transform.map(point)
        candidates = []
        for component in self._document.components:
            item = self._component_items.get(component.id)
            if item is None or not item.isVisible(): continue
            for port in item.childItems():
                if not isinstance(port, PortItem) or not port.isVisible(): continue
                endpoint = circuit.CircuitEndpoint(component.id, port.port['id'])
                if endpoint == self._wire_start: continue
                position = transform.map(port.scenePos())
                distance = (position.x()-cursor.x())**2 + (position.y()-cursor.y())**2
                if distance <= self.PORT_SNAP_RADIUS**2 + 1e-7:
                    candidates.append((distance, component.tag.casefold(), endpoint.port_id, component.id, endpoint))
        return min(candidates, key=lambda row: row[:4])[-1] if candidates else None

    def _clear_port_snap(self):
        if self._port_snap_item is not None:
            self.scene.removeItem(self._port_snap_item)
        self._port_snap_item = self._port_snap = None

    def _update_port_snap(self, point):
        endpoint = self._nearest_port(point) if self.mode == 'wire' else None
        if endpoint != self._port_snap:
            self._clear_port_snap()
            if endpoint is not None:
                marker = QGraphicsEllipseItem(-7, -7, 14, 14)
                marker.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
                marker.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                pen = QPen(QColor('#da742b'), 2); pen.setCosmetic(True)
                marker.setPen(pen); marker.setBrush(Qt.BrushStyle.NoBrush); marker.setZValue(100)
                label = QGraphicsSimpleTextItem(f'{self._document.component(endpoint.component_id).tag}.{endpoint.port_id}', marker)
                label.setBrush(QColor('#9a4d16')); label.setFont(QFont('Segoe UI', 9))
                label.setAcceptedMouseButtons(Qt.MouseButton.NoButton); label.setPos(10, -22)
                self.scene.addItem(marker)
                self._port_snap_item, self._port_snap = marker, endpoint
        if self._port_snap_item is not None:
            self._port_snap_item.setPos(self._port_position(endpoint))
        return endpoint

    def _draw_wire_preview(self, point, *, snap=True):
        endpoint = self._update_port_snap(point) if snap else None
        if self._wire_start is None: return
        if endpoint is not None: point = self._port_position(endpoint)
        if self._wire_preview is None:
            self._wire_preview = QGraphicsPathItem(); self._wire_preview.setPen(QPen(QColor('#e78a41'), .45, Qt.PenStyle.DashLine))
            self._wire_preview.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._wire_preview.setZValue(4); self.scene.addItem(self._wire_preview)
        start = self._port_position(self._wire_start); path = QPainterPath(start)
        path.lineTo(point.x(), start.y()); path.lineTo(point); self._wire_preview.setPath(path)
        self._wire_preview.show()

    def _refresh_wire_paths(self,component_id=None):
        # Moving one route can change lanes or jumps on other routes.
        self._rebuild_line_geometry()
        for item in self._wire_items.values():item.refresh()

    def apply_wire_net(self):
        selected = self._selected_id()
        if selected in self._wire_items:
            self._edit(lambda doc: doc.assign_net(selected, self.net_input.text().strip()), 'Updated line name')

    def _update_nets(self):
        self.net_tree.clear()
        for net in self._document.netlist():
            label = ', '.join(f"{p['tag']}.{p['port_id']}" for p in net['ports'])
            item = QTreeWidgetItem([net['name'], label]); item.setData(0,Qt.ItemDataRole.UserRole,net)
            item.setForeground(0,net_color(net['name'])); self.net_tree.addTopLevelItem(item)

    def _highlight_net(self, item, column):
        net = item.data(0,Qt.ItemDataRole.UserRole); self.scene.clearSelection()
        # A net browser highlight is inspection, not a multi-object edit selection.
        self._net_highlight_wires=set(net.get('wire_ids',[]))
        self._net_highlight_components={p['component_id'] for p in net.get('ports',[])}
        for wire in self._wire_items.values():wire.refresh()
        self.scene.update()

    def fit_view(self):
        bounds = self.scene.itemsBoundingRect()
        if bounds.isNull(): self.view.resetTransform(); self.view.scale(4,4); self.view.centerOn(0,0)
        else: self.view.fitInView(bounds.adjusted(-12,-12,12,12), Qt.AspectRatioMode.KeepAspectRatio)

    def new_symbol(self): self._open_editor()

    def edit_symbol(self):
        item = self.symbol_list.currentItem()
        if item: self._open_editor(item.data(Qt.ItemDataRole.UserRole))

    def _open_editor(self, symbol_id=None):
        from .symbol_editor import SymbolEditorDialog
        dialog = SymbolEditorDialog(self.library, symbol_id, self)
        if dialog.exec():
            self.reload_library()
            if dialog.saved_entry:self._select_library_entry(dialog.saved_entry['id'])

    def _select_library_entry(self,symbol_id):
        self.search.clear();self.category.setCurrentIndex(0);self._filter_symbols()
        for row in range(self.symbol_list.count()):
            item=self.symbol_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole)==symbol_id:
                self.symbol_list.setCurrentItem(item);self._symbol_chosen(item);return

    def import_symbol(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import hydraulic symbol', '', 'DXF drawings (*.dxf)')
        if not path: return
        try:
            entry = self.library.import_dxf(path); self.reload_library();self._select_library_entry(entry['id'])
            self.status.setText('Imported '+entry['name']+'. Use Edit to add its connection ports.')
        except Exception as exc: self._error(exc)

    def export_symbol_dxf(self):
        item=self.symbol_list.currentItem()
        if item is None:
            self.status.setText('Select a library symbol to export its drawing.');return
        symbol_id=item.data(Qt.ItemDataRole.UserRole)
        path,_=QFileDialog.getSaveFileName(self,'Export hydraulic symbol','hydraulic-symbol.dxf','DXF drawing (*.dxf)')
        if path:
            try:
                from .symbol_library import write_dxf
                write_dxf(path,self.library.geometry(symbol_id))
                self.status.setText('Exported symbol DXF. Connection-port anchors remain in the symbol library metadata.')
            except Exception as exc:self._error(exc)

    def export_circuit_dxf(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export circuit DXF', 'circuit.dxf', 'DXF drawing (*.dxf)')
        if not path: return
        try:
            from .symbol_library import write_dxf
            primitives = []
            for component in self._document.components:
                angle = math.radians(component.rotation); ca,sa=math.cos(angle),math.sin(angle)
                def point(x,y): return component.x+ca*x-sa*y, component.y+sa*x+ca*y
                for source in component.symbol_snapshot.get('primitives', []):
                    p=copy.deepcopy(source);kind=p['type']
                    if kind=='line': p['x1'],p['y1']=point(p['x1'],p['y1']);p['x2'],p['y2']=point(p['x2'],p['y2'])
                    elif kind in ('circle','arc'):
                        p['cx'],p['cy']=point(p['cx'],p['cy'])
                        if kind=='arc':p['start']+=component.rotation;p['end']+=component.rotation
                    elif kind=='polyline':p['points']=[list(point(x,y)) for x,y in p['points']]
                    elif kind=='text':p['x'],p['y']=point(p['x'],p['y']);p['rotation']=p.get('rotation',0)+component.rotation
                    primitives.append(p)
                primitives.append(dict(type='text',x=component.x-8,y=component.y+14,text=component.tag,height=2.5,rotation=0))
                for port in component.symbol_snapshot.get('ports',[]):
                    x,y=point(port['x']+1.3,port['y']+1)
                    primitives.append(dict(type='text',x=x,y=y,text=port['id'],height=2,rotation=component.rotation))
            self._rebuild_line_geometry()
            if self._routing_errors:
                raise RoutingError('Cannot export while a connection has no clear route. Move the overlapping components or adjust the line first.')
            for wire in self._document.wires:
                # Real arcs and separated segments retain jumps in monochrome
                # CAD/print workflows without background-color masks.
                primitives.extend(copy.deepcopy(self._line_geometry[wire.id]))
                if wire.net:
                    point=self._wire_label_position(wire)
                    primitives.append(dict(type='text',x=point.x(),y=-point.y(),text=wire.net,height=2.5,rotation=0))
            write_dxf(path,primitives);self.status.setText('Exported circuit DXF')
        except Exception as exc:self._error(exc)

    def export_netlist(self):
        path,_=QFileDialog.getSaveFileName(self,'Export circuit connection list','circuit-connections.json','JSON connection list (*.json)')
        if path:
            try:
                circuit.export_netlist(self._document,path);self.status.setText('Exported circuit connection list')
            except Exception as exc:self._error(exc)

    def _error(self,error): self.status.setText(str(error))
