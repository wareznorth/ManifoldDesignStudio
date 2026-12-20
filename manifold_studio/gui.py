"""Original desktop interface for Manifold Design Studio."""
from __future__ import annotations

import copy
import time
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFont, QFontDatabase, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QSlider, QStyle, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from . import __version__, geometry, model
from .viewport import ManifoldViewport


STYLESHEET = """
QMainWindow, QDialog { background: #f2f5f8; color: #1e2e42; }
QWidget { font-family: 'Segoe UI'; font-size: 12px; }
QLabel { color: #26394e; }
QFrame#header { background: #ffffff; border-bottom: 1px solid #dbe3eb; }
QLabel#brand { font-size: 21px; font-weight: 700; color: #17293d; }
QLabel#logo { background: #e98744; color: white; font-size: 21px; font-weight: 800; border-radius: 9px; }
QLabel#subtitle, QLabel#muted { color: #748398; font-size: 11px; }
QLabel#section { color: #74859a; font-weight: 700; font-size: 10px; letter-spacing: 1px; }
QLabel#panelTitle { font-size: 15px; font-weight: 700; }
QLabel#metricValue { font-size: 19px; font-weight: 650; color: #233b54; }
QLabel#metricLabel { font-size: 10px; color: #7a899b; }
QFrame#sidebar { background: white; border-right: 1px solid #dbe3eb; }
QFrame#viewbar, QFrame#metrics { background: #ffffff; }
QFrame#selectionCard { background: #f3f6fa; border: 1px solid #e2e8ef; border-radius: 8px; }
QPushButton { background: #ffffff; border: 1px solid #d5dfe9; padding: 8px 12px; border-radius: 6px; color: #34495e; font-weight: 600; }
QPushButton:hover { background: #eef3f8; border-color: #b6c8d9; }
QPushButton:pressed { background: #e3ecf5; }
QPushButton:disabled { color: #a7b2be; background: #f5f7fa; }
QPushButton#primary { background: #e98744; color: #ffffff; border: 1px solid #df7e3d; }
QPushButton#primary:hover { background: #d97a39; }
QPushButton#subtle { background: #f4f7fa; padding: 6px 10px; }
QLineEdit, QDoubleSpinBox, QComboBox { background: #ffffff; border: 1px solid #d4dee8; border-radius: 5px; padding: 6px; color: #21374d; selection-background-color: #d9eaf9; }
QLineEdit:focus, QDoubleSpinBox:focus, QComboBox:focus { border: 1px solid #73a2cb; }
QComboBox { padding-right: 24px; }
QTableWidget { background: white; border: 1px solid #e0e7ee; border-radius: 6px; gridline-color: #edf1f5; selection-background-color: #e6eff9; selection-color: #244b70; alternate-background-color: #fbfcfe; }
QTableWidget::item { padding: 7px 5px; border-bottom: 1px solid #edf1f5; }
QTableWidget::item:selected { background-color: #e6eff9; color: #244b70; }
QTableWidget::item:selected:!active { background-color: #e6eff9; color: #244b70; }
QHeaderView::section { background: #f5f7fa; color: #7d8c9d; padding: 8px 5px; font-size: 10px; font-weight: 700; border: 0; border-bottom: 1px solid #e0e7ee; }
QCheckBox { color: #64788d; spacing: 7px; }
QCheckBox::indicator, QTableView::indicator { width: 14px; height: 14px; border: 1px solid #8b9fb3; border-radius: 3px; background: #ffffff; }
QCheckBox::indicator:checked, QTableView::indicator:checked { border-color: #366c98; background: #366c98; image: url("__CHECKMARK_URL__"); }
QCheckBox::indicator:unchecked, QTableView::indicator:unchecked { background: #ffffff; image: none; }
QCheckBox::indicator:disabled, QTableView::indicator:disabled { border-color: #aab7c5; background-color: #d7e0e9; }
QStatusBar { background: #eaf0f5; color: #62778d; border-top: 1px solid #dbe3eb; }
QStatusBar::item { border: 0; }
QScrollArea { border: 0; background: white; }
QSplitter::handle { background: #dce4ed; width: 1px; }
QToolTip { background: #23354d; color: white; border: 0; padding: 6px; }
""".replace("__CHECKMARK_URL__", (Path(__file__).resolve().parent / "assets" / "check.svg").as_posix())


def label(text, object_name=None):
    widget = QLabel(text)
    if object_name:
        widget.setObjectName(object_name)
    return widget


def number(value, minimum=0.1, maximum=100000, decimals=2):
    widget = QDoubleSpinBox()
    widget.setRange(minimum, maximum)
    widget.setDecimals(decimals)
    widget.setSingleStep(1.0)
    set_number(widget, value)
    widget.setKeyboardTracking(False)
    return widget


def set_number(widget, value):
    """Retain exact loaded values until the user changes their displayed value."""
    widget.setValue(value)
    widget.setProperty("originalValue", float(value))
    widget.setProperty("displayedValue", widget.value())


def numeric_value(widget):
    # Read the editor too: keyboard shortcuts can fire before editingFinished.
    displayed = widget.valueFromText(widget.text())
    if displayed == widget.property("displayedValue"):
        return widget.property("originalValue")
    return displayed


class FeatureCheckDelegate(QStyledItemDelegate):
    """Keep the feature check state visible across native Qt Windows styles."""

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.fillRect(option.rect, QColor("#e6eff9" if selected else "#fbfcfe" if index.row() % 2 else "#ffffff"))
        painter.setPen(QPen(QColor("#edf1f5"), 1))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        checked = index.data(Qt.ItemDataRole.CheckStateRole) in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        size = 14
        x = option.rect.center().x() - size / 2
        y = option.rect.center().y() - size / 2
        painter.setPen(QPen(QColor("#366c98" if checked else "#8b9fb3"), 1))
        painter.setBrush(QColor("#366c98" if checked else "#ffffff"))
        from PySide6.QtCore import QRectF
        painter.drawRoundedRect(QRectF(x, y, size, size), 3, 3)
        if checked:
            path = QPainterPath()
            path.moveTo(x + 3, y + 7)
            path.lineTo(x + 6, y + 10)
            path.lineTo(x + 11, y + 4)
            painter.setPen(QPen(QColor("#ffffff"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()

    def editorEvent(self, event, item_model, option, index):
        if not (index.flags() & Qt.ItemFlag.ItemIsEnabled):
            return False
        click = event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton and option.rect.contains(event.position().toPoint())
        keyboard = event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Select)
        if click or keyboard:
            checked = index.data(Qt.ItemDataRole.CheckStateRole) in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
            state = Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
            return item_model.setData(index, state.value, Qt.ItemDataRole.CheckStateRole)
        return False


class BoreDialog(QDialog):
    def __init__(self, block, bore=None, parent=None):
        super().__init__(parent)
        self.setObjectName("boreDialog")
        self.setWindowTitle("Edit bore" if bore else "Add machining feature")
        self.setMinimumWidth(630)
        self.block, self.original = block, bore
        self.bore = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(16)
        layout.addWidget(label("Stepped bore" if not bore else bore.name, "panelTitle"))
        hint = label("Position a circular bore on a stock face. Dimensions are in millimeters.", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        form.setSpacing(11)
        self.name_input = QLineEdit(bore.name if bore else "New bore")
        self.name_input.setObjectName("boreName")
        self.face_input = QComboBox()
        self.face_input.setObjectName("boreFace")
        for face in ("TOP", "BOTTOM", "FRONT", "BACK", "LEFT", "RIGHT"):
            self.face_input.addItem(face.title(), face)
        if bore:
            self.face_input.setCurrentIndex(max(0, self.face_input.findData(bore.face)))
        self.u_input = number(bore.u if bore else block.width / 2, 0)
        self.v_input = number(bore.v if bore else block.depth / 2, 0)
        self.u_input.setObjectName("boreU")
        self.v_input.setObjectName("boreV")
        self.u_label, self.v_label = QLabel(), QLabel()
        form.addRow("Feature name", self.name_input)
        form.addRow("Entry face", self.face_input)
        form.addRow(self.u_label, self.u_input)
        form.addRow(self.v_label, self.v_input)
        layout.addLayout(form)
        self.face_hint = label("", "muted")
        self.face_hint.setWordWrap(True)
        layout.addWidget(self.face_hint)
        step_header = QHBoxLayout()
        step_header.addWidget(label("BORE STEPS", "section"))
        step_header.addStretch()
        add = QPushButton("+  Add step")
        add.setObjectName("addBoreStep")
        add.clicked.connect(lambda: self.add_step(8, 10))
        remove = QPushButton("Remove")
        remove.clicked.connect(self.remove_step)
        step_header.addWidget(add)
        step_header.addWidget(remove)
        layout.addLayout(step_header)
        self.steps_table = QTableWidget(0, 3)
        self.steps_table.setObjectName("boreSteps")
        self.steps_table.setHorizontalHeaderLabels(["START Ø (mm)", "AXIAL LENGTH (mm)", "END Ø (mm)"])
        self.steps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.steps_table.verticalHeader().setDefaultSectionSize(42)
        self.steps_table.setMinimumHeight(170)
        self.steps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        layout.addWidget(self.steps_table)
        for step in bore.steps if bore else [model.Step(12, 20)]:
            self.add_step(step.diameter, step.length, getattr(step, "end_diameter", None))
        self.through_input = QCheckBox("Continue the final step through the opposite face")
        self.through_input.setObjectName("boreThrough")
        self.through_input.setChecked(bool(bore.through) if bore else False)
        layout.addWidget(self.through_input)
        self.through_hint = label("", "muted")
        self.through_hint.setWordWrap(True)
        layout.addWidget(self.through_hint)
        guidance = label("Lengths are consecutive, measured inward from the entry face.\nEnd Ø “Same Ø” creates a cylinder; a different end diameter creates a taper, and 0 creates a conical tip.", "muted")
        guidance.setWordWrap(True)
        layout.addWidget(guidance)
        if bore and getattr(bore, "library_source", None):
            source_warnings = bore.library_source.get("warnings", [])
            if isinstance(source_warnings, str):
                source_warnings = [source_warnings]
            source_notes = "\n".join(str(note) for note in source_warnings) if isinstance(source_warnings, list) else ""
            source_hint = label("This feature retains its library source. Dimension changes mark this instance as modified." + ("\n" + source_notes if source_notes else ""), "muted")
            source_hint.setWordWrap(True)
            layout.addWidget(source_hint)
        self.error_label = label("")
        self.error_label.setStyleSheet("color: #b84c35;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Apply feature")
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.face_input.currentIndexChanged.connect(self.update_face)
        self.through_input.toggled.connect(self.update_through)
        self.update_face()
        self.update_through()

    def update_face(self):
        face = self.face_input.currentData()
        if face in ("TOP", "BOTTOM"):
            u, v = "X position (mm)", "Y position (mm)"
            hint = "Coordinates start at X=0, Y=0. The bore runs along the block's Z axis."
        elif face in ("FRONT", "BACK"):
            u, v = "X position (mm)", "Z position (mm)"
            hint = "Coordinates start at X=0, Z=0. Front is Y=0; back is Y=depth."
        else:
            u, v = "Y position (mm)", "Z position (mm)"
            hint = "Coordinates start at Y=0, Z=0. Left is X=0; right is X=width."
        self.u_label.setText(u)
        self.v_label.setText(v)
        self.face_hint.setText(hint)
        if hasattr(self, "through_input"):
            self.update_through()

    def add_step(self, diameter, length, end_diameter=None):
        row = self.steps_table.rowCount()
        self.steps_table.insertRow(row)
        diameter_input = number(diameter)
        self.steps_table.setCellWidget(row, 0, diameter_input)
        length_input = number(length)
        self.steps_table.setCellWidget(row, 1, length_input)
        end_input = number(-1 if end_diameter is None else end_diameter, -1)
        end_input.setSpecialValueText("Same Ø")
        end_input.setToolTip("Same Ø keeps this step cylindrical. A different diameter creates a taper; 0 creates a conical tip.")
        self.steps_table.setCellWidget(row, 2, end_input)
        diameter_input.valueChanged.connect(self.update_through)
        length_input.valueChanged.connect(self.update_through)
        end_input.valueChanged.connect(self.update_through)
        self.steps_table.selectRow(row)
        if hasattr(self, "through_input"):
            self.update_through()

    def remove_step(self):
        if self.steps_table.rowCount() > 1:
            row = self.steps_table.currentRow()
            self.steps_table.removeRow(row if row >= 0 else self.steps_table.rowCount() - 1)
            self.update_through()

    def update_through(self):
        if not hasattr(self, "through_input") or not self.steps_table.rowCount():
            return
        for row in range(self.steps_table.rowCount()):
            self.steps_table.cellWidget(row, 1).setEnabled(True)
        tapered = any(numeric_value(self.steps_table.cellWidget(row, 2)) >= 0 and abs(numeric_value(self.steps_table.cellWidget(row, 2)) - numeric_value(self.steps_table.cellWidget(row, 0))) > 1e-9 for row in range(self.steps_table.rowCount()))
        self.through_input.setEnabled(not tapered)
        if tapered and self.through_input.isChecked():
            self.through_input.blockSignals(True)
            self.through_input.setChecked(False)
            self.through_input.blockSignals(False)
        if not self.through_input.isChecked():
            self.through_hint.setText("Tapered cavities keep their specified axial lengths. Through is available for cylindrical profiles." if tapered else "")
            return
        thickness = model.face_dimensions(self.block, self.face_input.currentData())[2]
        used = sum(numeric_value(self.steps_table.cellWidget(row, 1)) for row in range(self.steps_table.rowCount() - 1))
        remaining = thickness - used
        final = self.steps_table.cellWidget(self.steps_table.rowCount() - 1, 1)
        final.blockSignals(True)
        set_number(final, max(remaining, 0.1))
        final.blockSignals(False)
        final.setEnabled(False)
        self.through_hint.setText(f"Final step length is calculated from the stock: {remaining:g} mm.")

    def accept(self):
        name = self.name_input.text().strip()
        if not name:
            self.error_label.setText("Give this feature a name.")
            return
        steps = []
        for row in range(self.steps_table.rowCount()):
            diameter = numeric_value(self.steps_table.cellWidget(row, 0))
            length = numeric_value(self.steps_table.cellWidget(row, 1))
            end = numeric_value(self.steps_table.cellWidget(row, 2))
            steps.append(model.Step(diameter, length) if end == -1 else model.Step(diameter, length, end_diameter=end))
        if not steps:
            self.error_label.setText("Add at least one bore step.")
            return
        if self.original:
            bore = copy.deepcopy(self.original)
            bore.name, bore.face = name, self.face_input.currentData()
            bore.u, bore.v = numeric_value(self.u_input), numeric_value(self.v_input)
            bore.steps, bore.through = steps, self.through_input.isChecked()
            source = getattr(bore, "library_source", None)
            if isinstance(source, dict) and (steps != self.original.steps or bore.through != self.original.through):
                bore.library_source = dict(source, modified=True)
        else:
            bore = model.Bore(name=name, face=self.face_input.currentData(), u=numeric_value(self.u_input), v=numeric_value(self.v_input), steps=steps, through=self.through_input.isChecked())
        errors = model.validate_project(model.Project(name="Feature validation", block=self.block, bores=[bore]))
        if errors:
            self.error_label.setText("\n".join(errors))
            return
        self.bore = bore
        super().accept()


class MainWindow(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Qt's Windows offscreen backend has no system-font database by default.
        # Loading installed fonts also makes unattended previews readable.
        if "Segoe UI" not in QFontDatabase.families():
            for filename in ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"):
                font_path = Path("C:/Windows/Fonts") / filename
                if font_path.exists():
                    QFontDatabase.addApplicationFont(str(font_path))
        QApplication.instance().setFont(QFont("Segoe UI", 9))
        self.setObjectName("mainWindow")
        self.resize(1440, 930)
        self.setMinimumSize(1060, 720)
        self.setStyleSheet(STYLESHEET)
        self.project = model.demo_project()
        self.result = None
        self.project_path: Path | None = None
        self.dirty = False
        from .history import ProjectHistory
        self._history = ProjectHistory(max_states=50)
        self._history_changing = False
        self._circuit_syncing = False
        self._circuit_selection_syncing = False
        self._circuit_needs_fit = True
        self._ai_dialog = None
        self._refreshing = False
        self._section_syncing = False
        self._section_dimension = None
        self._section_cache = None
        self._section_dragging = False
        self._section_preview_active = False
        self._spacemouse = None
        self._spacemouse_closed = False
        self._nudge_busy = False
        self._nudge_repeat_after = 0.
        self._pending_placement = None
        self._pending_move_id = None
        from .feature_picking import ImportedMouthCache
        self._mouth_cache = ImportedMouthCache()
        self._section_timer = QTimer(self)
        self._section_timer.setSingleShot(True)
        self._section_timer.timeout.connect(self._update_display)
        self._create_ui()
        self._create_shortcuts()
        self._commit_project(self.project, mark_dirty=False, fit=True)
        from .spacemouse import SpaceMouseController
        self._spacemouse = SpaceMouseController(self.viewport, self._spacemouse_is_active, self)
        self._spacemouse.status_changed.connect(self._spacemouse_status_changed)
        self._spacemouse_status_changed(self._spacemouse.status)

    def _create_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(23, 17, 24, 17)
        header_layout.setSpacing(13)
        logo = label("M", "logo")
        logo.setFixedSize(43, 43)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(logo)
        brand = QVBoxLayout()
        brand.setSpacing(2)
        brand.addWidget(label("Manifold Design Studio", "brand"))
        brand.addWidget(label("DESIGN  /  MACHINE  /  EXPORT", "subtitle"))
        header_layout.addLayout(brand)
        header_layout.addStretch()
        for text, callback, name in [
            ("New", self.new_project, "newProject"), ("Open", self.open_project, "openProject"),
            ("Save", self.save_project, "saveProject"),
            ("Undo", self.undo_project, "undoProject"), ("Redo", self.redo_project, "redoProject"),
            ("STEP", self.export_step, "exportStep"),
            ("STL", self.export_stl, "exportStl"), ("Bore schedule", self.export_schedule, "exportSchedule"),
        ]:
            button = QPushButton(text)
            button.setObjectName(name)
            button.clicked.connect(callback)
            header_layout.addWidget(button)
        layout.addWidget(header)
        self.workspace_tabs = QTabWidget()
        self.workspace_tabs.setObjectName("workspaceTabs")
        self.ai_button = QPushButton("AI assistant")
        self.ai_button.setObjectName("aiAssistantButton")
        self.ai_button.setStyleSheet("QPushButton { padding: 2px 12px; font-size: 11px; }")
        self.ai_button.setMaximumHeight(24)
        self.ai_button.setToolTip("Ask about the design or preview AI circuit changes (Ctrl+Shift+A)")
        self.ai_button.clicked.connect(self._show_ai_assistant)
        self.workspace_tabs.setCornerWidget(self.ai_button, Qt.Corner.TopRightCorner)
        self.ai_action = QAction("AI assistant", self)
        self.ai_action.setShortcut(QKeySequence("Ctrl+Shift+A"))
        self.ai_action.triggered.connect(self._show_ai_assistant)
        self.addAction(self.ai_action)
        layout.addWidget(self.workspace_tabs, 1)
        manifold_page = QWidget()
        manifold_layout = QVBoxLayout(manifold_page)
        manifold_layout.setContentsMargins(0, 0, 0, 0)
        self.workspace_tabs.addTab(manifold_page, "Manifold 3D")
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        manifold_layout.addWidget(splitter)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(330)
        sidebar.setMaximumWidth(440)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(20, 23, 20, 20)
        side.setSpacing(12)
        side.addWidget(label("PROJECT", "section"))
        self.project_name = QLineEdit()
        self.project_name.setObjectName("projectName")
        self.project_name.setMaxLength(200)
        self.project_name.setPlaceholderText("Project name")
        self.project_name.setStyleSheet("font-size: 15px; font-weight: 650; padding: 9px;")
        self.project_name.editingFinished.connect(self.rename_project)
        side.addWidget(self.project_name)
        stock_header = QHBoxLayout()
        stock_header.addWidget(label("BLOCK STOCK", "section"))
        stock_header.addStretch()
        stock_header.addWidget(label("mm", "muted"))
        side.addLayout(stock_header)
        dimensions = QGridLayout()
        dimensions.setHorizontalSpacing(8)
        self.width_input, self.depth_input, self.height_input = number(120), number(80), number(50)
        for index, (title, widget, name) in enumerate([
            ("Width · X", self.width_input, "blockWidth"), ("Depth · Y", self.depth_input, "blockDepth"),
            ("Height · Z", self.height_input, "blockHeight"),
        ]):
            widget.setObjectName(name)
            widget.valueChanged.connect(self._on_block_changed)
            widget.lineEdit().textEdited.connect(lambda *_: self.cancel_mouse_placement(notify=False))
            dimensions.addWidget(label(title, "muted"), 0, index)
            dimensions.addWidget(widget, 1, index)
        side.addLayout(dimensions)
        apply = QPushButton("Apply block dimensions")
        apply.setObjectName("applyBlock")
        apply.clicked.connect(self.apply_block)
        side.addWidget(apply)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet("color: #e3e9f0;")
        side.addWidget(line)
        features_header = QHBoxLayout()
        features_header.addWidget(label("MACHINING FEATURES", "section"))
        features_header.addStretch()
        self.feature_count = label("0", "muted")
        features_header.addWidget(self.feature_count)
        side.addLayout(features_header)
        add_row = QHBoxLayout()
        add_button = QPushButton("+  Custom bore")
        add_button.setObjectName("primary")
        add_button.setProperty("automationId", "addBore")
        add_button.clicked.connect(self.add_bore)
        add_row.addWidget(add_button)
        library_button = QPushButton("Cavity library")
        library_button.setObjectName("cavityLibrary")
        library_button.setToolTip("Browse our cavity library, place a profile, or get a Sun model")
        library_button.clicked.connect(self.add_library_cavity)
        add_row.addWidget(library_button)
        side.addLayout(add_row)
        import_button = QPushButton("Import cavity model…")
        import_button.setObjectName("importCavityModel")
        import_button.setToolTip("Review and place a local STEP cavity model")
        import_button.clicked.connect(self.add_imported_cavity)
        import_row = QHBoxLayout()
        import_row.addWidget(import_button)
        sun_button = QPushButton("Sun library…")
        sun_button.setObjectName("sunLibrary")
        sun_button.setToolTip("Download a named Sun cavity STEP file into your local library")
        sun_button.clicked.connect(self.add_sun_cavity)
        import_row.addWidget(sun_button)
        side.addLayout(import_row)
        self.feature_table = QTableWidget(0, 4)
        self.feature_table.setObjectName("featureTable")
        self.feature_table.setItemDelegateForColumn(0, FeatureCheckDelegate(self.feature_table))
        self.feature_table.setHorizontalHeaderLabels(["ON", "FEATURE", "FACE", "Ø / CAD"])
        self.feature_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.feature_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.feature_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.feature_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.feature_table.setColumnWidth(0, 35)
        self.feature_table.verticalHeader().setVisible(False)
        self.feature_table.verticalHeader().setDefaultSectionSize(43)
        self.feature_table.setAlternatingRowColors(True)
        self.feature_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.feature_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.feature_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.feature_table.setMinimumHeight(180)
        self.feature_table.itemSelectionChanged.connect(self.selection_changed)
        self.feature_table.itemChanged.connect(self.toggle_feature)
        self.feature_table.cellDoubleClicked.connect(lambda *_: self.edit_selected_bore())
        side.addWidget(self.feature_table, 1)
        tools = QHBoxLayout()
        for title, callback, name in [
            ("Edit", self.edit_selected_bore, "editBore"),
            ("Move", self.move_selected_feature, "moveFeature"),
            ("Duplicate", self.duplicate_selected_bore, "duplicateBore"),
            ("Delete", self.delete_selected_bore, "deleteBore"),
        ]:
            button = QPushButton(title)
            button.setObjectName(name)
            button.clicked.connect(callback)
            tools.addWidget(button)
        side.addLayout(tools)
        card = QFrame()
        card.setObjectName("selectionCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 13)
        card_layout.addWidget(label("SELECTED FEATURE", "section"))
        self.selection_title = label("Select a bore", "panelTitle")
        self.selection_detail = label("Choose a feature to inspect its machining dimensions.", "muted")
        self.selection_detail.setWordWrap(True)
        card_layout.addWidget(self.selection_title)
        card_layout.addWidget(self.selection_detail)
        side.addWidget(card)
        note = label("Solid modeling with independent STEP and STL export.\nNo host CAD application is required.", "muted")
        note.setWordWrap(True)
        side.addWidget(note)
        splitter.addWidget(sidebar)
        canvas_panel = QWidget()
        canvas = QVBoxLayout(canvas_panel)
        canvas.setContentsMargins(0, 0, 0, 0)
        canvas.setSpacing(0)
        viewbar = QFrame()
        viewbar.setObjectName("viewbar")
        viewbar_layout = QHBoxLayout(viewbar)
        viewbar_layout.setContentsMargins(22, 11, 20, 11)
        viewbar_layout.addWidget(label("MODEL", "section"))
        drill = QPushButton("Drill passage")
        drill.setObjectName("drillPassage")
        drill.setToolTip("Preview a straight drill and check which cavities it intersects")
        drill.clicked.connect(self.add_passage)
        viewbar_layout.addWidget(drill)
        viewbar_layout.addStretch()
        self.view_combo = QComboBox()
        self.view_combo.setObjectName("viewPreset")
        self.view_combo.addItems(["Isometric", "Top", "Front", "Right", "Back", "Left", "Bottom"])
        self.view_combo.setMinimumWidth(125)
        viewbar_layout.addWidget(self.view_combo)
        self.display_mode = QComboBox()
        self.display_mode.setObjectName("displayMode")
        self.display_mode.addItems(["Solid", "X-ray", "Section"])
        self.display_mode.setToolTip("Inspect the solid, see internal cavity walls, or cut a display section")
        viewbar_layout.addWidget(self.display_mode)
        fit = QPushButton("Fit view")
        fit.setObjectName("fitView")
        viewbar_layout.addWidget(fit)
        edges = QCheckBox("Edges")
        edges.setChecked(True)
        grid = QCheckBox("Grid")
        grid.setChecked(True)
        viewbar_layout.addWidget(edges)
        viewbar_layout.addWidget(grid)
        canvas.addWidget(viewbar)
        self.section_bar = QFrame()
        self.section_bar.setObjectName("viewbar")
        section_row = QHBoxLayout(self.section_bar)
        section_row.setContentsMargins(22, 5, 20, 9)
        section_row.addWidget(label("SECTION", "section"))
        self.section_axis = QComboBox()
        self.section_axis.setObjectName("sectionAxis")
        self.section_axis.addItems(["X", "Y", "Z"])
        section_row.addWidget(self.section_axis)
        self.section_slider = QSlider(Qt.Orientation.Horizontal)
        self.section_slider.setObjectName("sectionSlider")
        self.section_slider.setRange(1, 999)
        self.section_slider.setValue(500)
        section_row.addWidget(self.section_slider, 1)
        self.section_position = number(60, 0, 2000, 3)
        self.section_position.setObjectName("sectionPosition")
        self.section_position.setSuffix(" mm")
        self.section_position.setMaximumWidth(135)
        section_row.addWidget(self.section_position)
        self.section_side = QComboBox()
        self.section_side.setObjectName("sectionSide")
        self.section_side.addItem("Keep lower side", False)
        self.section_side.addItem("Keep upper side", True)
        section_row.addWidget(self.section_side)
        center_section = QPushButton("Center")
        center_section.setObjectName("centerSection")
        center_section.clicked.connect(self.center_section_on_selected)
        center_section.setToolTip("Center the section through the selected feature's entry point")
        section_row.addWidget(center_section)
        canvas.addWidget(self.section_bar)
        self.section_bar.hide()
        self.viewport = ManifoldViewport()
        self.viewport.setObjectName("viewport")
        self.placement_bar = QFrame()
        self.placement_bar.setObjectName("viewbar")
        placement_row = QHBoxLayout(self.placement_bar)
        placement_row.setContentsMargins(22, 8, 20, 8)
        self.placement_hint = label("", "muted")
        self.placement_hint.setWordWrap(True)
        placement_row.addWidget(self.placement_hint, 1)
        choose_face = QPushButton("Choose another face")
        choose_face.setObjectName("reselectPlacementFace")
        choose_face.clicked.connect(self.viewport.reselect_placement_face)
        placement_row.addWidget(choose_face)
        cancel_placement = QPushButton("Cancel")
        cancel_placement.setObjectName("cancelMousePlacement")
        cancel_placement.clicked.connect(lambda: self.cancel_mouse_placement())
        placement_row.addWidget(cancel_placement)
        self.placement_bar.hide()
        canvas.addWidget(self.placement_bar)
        canvas.addWidget(self.viewport, 1)
        self.viewport.placement_changed.connect(self._mouse_placement_changed)
        self.viewport.placement_requested.connect(self._place_pending_cavity)
        self.viewport.placement_cancelled.connect(self.cancel_mouse_placement)
        self.viewport.feature_selected.connect(self._select_feature_by_id)
        self.viewport.feature_nudge_requested.connect(self._nudge_selected_feature)
        self.viewport.feature_move_started.connect(self._begin_existing_drag)
        self.viewport.feature_move_dropped.connect(self._drop_existing_cavity)
        self.viewport.feature_move_cancelled.connect(self._cancel_existing_drag)
        self.view_combo.currentTextChanged.connect(self.viewport.set_view)
        self.display_mode.currentTextChanged.connect(self._display_mode_changed)
        self.section_axis.currentTextChanged.connect(self._section_axis_changed)
        self.section_slider.valueChanged.connect(self._section_slider_changed)
        self.section_slider.sliderPressed.connect(self._section_drag_started)
        self.section_slider.sliderReleased.connect(self._section_drag_finished)
        self.section_position.valueChanged.connect(self._section_position_changed)
        self.section_side.currentIndexChanged.connect(self._schedule_section_update)
        fit.clicked.connect(self.viewport.fit_view)
        edges.toggled.connect(lambda checked: self._set_view_option("show_edges", checked))
        grid.toggled.connect(lambda checked: self._set_view_option("show_grid", checked))
        metrics = QFrame()
        metrics.setObjectName("metrics")
        metric_layout = QHBoxLayout(metrics)
        metric_layout.setContentsMargins(26, 16, 26, 18)
        metric_layout.setSpacing(35)
        self.metric_values = {}
        for key, title in [("features", "ACTIVE FEATURES"), ("stock", "STOCK VOLUME · cm³"), ("solid", "FINAL VOLUME · cm³"), ("removed", "REMOVED · cm³")]:
            column = QVBoxLayout()
            column.setSpacing(4)
            value = label("—", "metricValue")
            self.metric_values[key] = value
            column.addWidget(value)
            column.addWidget(label(title, "metricLabel"))
            metric_layout.addLayout(column)
        metric_layout.addStretch()
        canvas.addWidget(metrics)
        splitter.addWidget(canvas_panel)
        splitter.setSizes([355, 1085])
        splitter.setStretchFactor(1, 1)
        self.status_message = QLabel("Ready")
        self.statusBar().addWidget(self.status_message, 1)
        self.spacemouse_button = QPushButton("3D mouse…")
        self.spacemouse_button.setObjectName("spaceMouseSettingsButton")
        self.spacemouse_button.setStyleSheet("QPushButton { padding: 2px 8px; font-size: 11px; }")
        self.spacemouse_button.clicked.connect(self._show_spacemouse_settings)
        self.statusBar().addPermanentWidget(self.spacemouse_button)
        self.statusBar().addPermanentWidget(label("MM  ·  SOLID MODEL", "muted"))
        from .circuit_widget import CircuitWidget
        self.circuit_widget = CircuitWidget(self)
        self.workspace_tabs.addTab(self.circuit_widget, "Circuit")
        self.circuit_widget.document_changed.connect(self._commit_circuit)
        self.circuit_widget.undo_requested.connect(self.undo_project)
        self.circuit_widget.redo_requested.connect(self.redo_project)
        self.circuit_widget.request_select_feature.connect(self._show_circuit_feature)
        self.workspace_tabs.currentChanged.connect(self._workspace_changed)

    def _workspace_changed(self, index):
        if index == 1:
            self.cancel_mouse_placement(notify=False)
            self.viewport.cancel_feature_drag()
            self.viewport._drag = None
            self._cancel_section_preview()
            QTimer.singleShot(0, self._fit_loaded_circuit)
        else:
            self.viewport.setFocus()
            self.viewport._queue_render(0)
        controller = getattr(self, "_spacemouse", None)
        if controller is not None:
            controller.sync_focus(force=True)

    def _fit_loaded_circuit(self):
        if self._circuit_needs_fit and self.circuit_widget.isVisible():
            self.circuit_widget.fit_view()
            self._circuit_needs_fit = False

    def _sync_circuit(self):
        from .circuit import CircuitDocument
        self._circuit_syncing = True
        try:
            self.circuit_widget.set_manifold_features([
                {"id": feature.id, "name": feature.name, "face": feature.face}
                for _, _, feature in self._feature_entries()])
            self.circuit_widget.set_document(copy.deepcopy(self.project.circuit) if self.project.circuit is not None else CircuitDocument())
        finally:
            self._circuit_syncing = False

    def _commit_circuit(self, document, *, description="Edit circuit"):
        if self._circuit_syncing:
            return False
        candidate = copy.deepcopy(self.project)
        candidate.circuit = copy.deepcopy(document)
        errors = model.validate_project(candidate)
        if errors:
            self.status_message.setText("Cannot update circuit: " + "  ·  ".join(errors))
            QTimer.singleShot(0, self._sync_circuit)
            return False
        if candidate == self.project:
            return True
        feature = self.selected_feature()
        selected_id = feature.id if feature else None
        self._history.record(candidate, selected_id, description, previous_selected_id=selected_id)
        self.project = candidate
        self.viewport.set_pick_project(candidate, self.viewport._pick_footprints)
        self.viewport.set_selected_feature(self.selected_feature())
        self.dirty = self._history.dirty
        self._update_history_actions()
        self._update_title()
        self.status_message.setText("Circuit updated  ·  Save stores the circuit and manifold together")
        return True

    def _show_ai_assistant(self):
        from .ai_widget import AIAssistantDialog

        if self._ai_dialog is None:
            self._ai_dialog = AIAssistantDialog(
                lambda: self.project, self.circuit_widget.library, self._apply_ai_proposal, self)
        self._ai_dialog.show()
        self._ai_dialog.raise_()
        self._ai_dialog.activateWindow()

    def _apply_ai_proposal(self, prepared):
        """Commit a reviewed circuit draft only against its original design."""
        from .ai_design import PreparedProposal, project_fingerprint

        if not isinstance(prepared, PreparedProposal):
            return False
        if prepared.base_fingerprint != project_fingerprint(self.project):
            self.status_message.setText("The design changed after this AI draft. Generate a new draft before applying it.")
            return False
        if not self._commit_circuit(prepared.document, description="AI circuit changes"):
            return False
        self.cancel_mouse_placement(notify=False)
        self._sync_circuit()
        self._circuit_needs_fit = True
        self.workspace_tabs.setCurrentIndex(1)
        self._fit_loaded_circuit()
        self.status_message.setText("AI circuit changes applied  ·  Undo restores the previous circuit")
        return True

    def _show_circuit_feature(self, feature_id):
        if self._circuit_selection_syncing:
            return
        if any(feature.id == feature_id for _, _, feature in self._feature_entries()):
            self._select_feature_by_id(feature_id)
            self.workspace_tabs.setCurrentIndex(0)

    def _spacemouse_is_active(self):
        return (not self._spacemouse_closed and self.isVisible() and self.viewport.isVisible() and self.isActiveWindow()
                and QApplication.activeWindow() is self and QApplication.activeModalWidget() is None
                and QApplication.activePopupWidget() is None
                and getattr(self.viewport, "_feature_press", None) is None)

    def _spacemouse_status_changed(self, status):
        disabled = self._spacemouse is not None and not self._spacemouse.settings.enabled
        prefix = "3D mouse navigation disabled. " if disabled else ""
        self.spacemouse_button.setToolTip(prefix + status + "\nClick to open 3Dconnexion navigation settings.")

    def _start_spacemouse(self):
        if self._spacemouse_closed or self._spacemouse is None:
            return
        if QGuiApplication.platformName().casefold() != "windows":
            self._spacemouse._set_status("3D mouse input requires a native Windows window.")
            return
        try:
            self._spacemouse.start(int(self.winId()))
        except Exception as exc:
            self._spacemouse._set_status(f"3D mouse input unavailable: {exc}")

    def _show_spacemouse_settings(self):
        if self._spacemouse is None:
            return
        from .spacemouse import SpaceMouseSettingsDialog, save_settings
        self._spacemouse.reset()
        dialog = SpaceMouseSettingsDialog(self._spacemouse.settings, self._spacemouse.status, self)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                settings = dialog.value()
                self._spacemouse.set_settings(settings)
                save_settings(settings)
                self._spacemouse_status_changed(self._spacemouse.status)
        finally:
            dialog.deleteLater()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._start_spacemouse)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            controller = getattr(self, "_spacemouse", None)
            if controller is not None and not self._spacemouse_is_active():
                controller.reset()

    def _create_shortcuts(self):
        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(lambda: self._history_shortcut(False))
        self.addAction(self.undo_action)
        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.triggered.connect(lambda: self._history_shortcut(True))
        self.addAction(self.redo_action)
        cancel = QAction(self)
        cancel.setShortcut(QKeySequence("Escape"))
        cancel.triggered.connect(lambda: self.cancel_mouse_placement())
        self.addAction(cancel)
        for sequence, callback in [(QKeySequence.StandardKey.New, self.new_project), (QKeySequence.StandardKey.Open, self.open_project), (QKeySequence.StandardKey.Save, self.save_project), (QKeySequence.StandardKey.SaveAs, self.save_project_as)]:
            action = QAction(self)
            action.setShortcut(QKeySequence(sequence))
            action.triggered.connect(callback)
            self.addAction(action)

    def _update_history_actions(self):
        pending = self._pending_placement is not None or self._has_pending_block()
        undo_enabled = self._history.can_undo or pending
        for action, name, enabled, text, shortcut in (
            (self.undo_action, "undoProject", undo_enabled, self._history.undo_text, "Ctrl+Z"),
            (self.redo_action, "redoProject", self._history.can_redo, self._history.redo_text, "Ctrl+Y / Ctrl+Shift+Z"),
        ):
            action.setText(text)
            action.setEnabled(enabled)
            button = self.findChild(QPushButton, name)
            button.setEnabled(enabled)
            button.setToolTip(text + " (" + shortcut + ")")

    def _history_shortcut(self, redo):
        # Text editors keep their ordinary text undo stack.
        focus = QApplication.focusWidget()
        editor = focus if isinstance(focus, QLineEdit) else focus.lineEdit() if isinstance(focus, QDoubleSpinBox) else None
        if editor is not None:
            editor.redo() if redo else editor.undo()
            return
        self.redo_project() if redo else self.undo_project()

    def _restore_history(self, redo=False):
        if self._pending_placement is not None:
            self.cancel_mouse_placement()
            return True
        self.viewport.cancel_feature_drag()
        if self._has_pending_block():
            for widget, key in ((self.width_input, "width"), (self.depth_input, "depth"), (self.height_input, "height")):
                blocked = widget.blockSignals(True)
                set_number(widget, getattr(self.project.block, key))
                widget.blockSignals(blocked)
            self._update_title()
            self._update_history_actions()
            self.status_message.setText("Restored the applied block dimensions")
            return True
        target = self._history.peek_redo() if redo else self._history.peek_undo()
        if target is None:
            return False
        same_geometry = (target.project.block == self.project.block and target.project.bores == self.project.bores
                         and target.project.imported_cavities == self.project.imported_cavities)
        if not self._commit_project(target.project, selected_id=target.selected_id, history_mode="restore",
                                    built_result=self.result if same_geometry else None):
            return False
        if not self._history.accept(target):
            raise RuntimeError("The project history changed during restoration.")
        self.dirty = self._history.dirty
        self._update_history_actions()
        self._update_title()
        self.status_message.setText(("Redid " if redo else "Undid ") + target.description)
        return True

    def undo_project(self):
        return self._restore_history(False)

    def redo_project(self):
        return self._restore_history(True)

    @staticmethod
    def _edit_description(before, after):
        if before.name != after.name:
            return "Rename project"
        if before.block != after.block:
            return "Resize block"
        old = {feature.id: feature for feature in before.bores + before.imported_cavities}
        new = {feature.id: feature for feature in after.bores + after.imported_cavities}
        if len(new) > len(old):
            return "Add feature"
        if len(new) < len(old):
            return "Delete feature"
        for feature_id, feature in new.items():
            previous = old.get(feature_id)
            if previous is None or previous == feature:
                continue
            if previous.enabled != feature.enabled:
                return "Change feature visibility"
            if (previous.face, previous.u, previous.v, getattr(previous, "rotation_degrees", 0)) != (feature.face, feature.u, feature.v, getattr(feature, "rotation_degrees", 0)):
                return "Move feature"
            return "Edit feature"
        if before.circuit != after.circuit:
            return "Edit circuit"
        return "Edit project"

    def _set_view_option(self, key, checked):
        setattr(self.viewport, key, checked)
        self.viewport.update()

    def _sync_section_bounds(self, reset=False):
        axis = self.section_axis.currentText()
        dimension = getattr(self.project.block, {"X": "width", "Y": "depth", "Z": "height"}[axis])
        fraction = 0.5 if reset or self._section_dimension is None else numeric_value(self.section_position) / self._section_dimension
        margin = max(1e-5, dimension * 1e-5)
        position = min(dimension - margin, max(margin, dimension * fraction))
        self._section_syncing = True
        self.section_position.setRange(margin, dimension - margin)
        set_number(self.section_position, position)
        self.section_slider.setValue(min(999, max(1, round(position / dimension * 1000))))
        self._section_dimension = dimension
        self._section_syncing = False

    def _display_mode_changed(self, mode):
        self.section_bar.setVisible(mode == "Section")
        self._cancel_section_preview()
        self._update_display()

    def _section_axis_changed(self, *_):
        self._sync_section_bounds(reset=True)
        self._schedule_section_update()

    def _cancel_section_preview(self):
        self._section_timer.stop()
        self._section_dragging = False
        self._section_preview_active = False
        self.viewport.clear_section_preview()

    def _show_section_preview(self):
        """Move only a painted plane while input is active, never the CAD solid."""
        if self.result is None or self.display_mode.currentText() != "Section" or self._pending_placement is not None:
            return
        if not self._section_preview_active:
            self._section_preview_active = True
            self.viewport.set_render_mode("Solid")
            # Switch to the complete, already tessellated model once. Later
            # input events update only the marker and keep the camera intact.
            self.viewport.set_model(self.result, self.project.block, cap_plane=None)
        axis = self.section_axis.currentText()
        position = numeric_value(self.section_position)
        keep_positive = bool(self.section_side.currentData())
        self.viewport.set_section_preview(axis, position, keep_positive)
        self.viewport.scene_label = f"Section plane preview  /  {axis} = {position:g} mm  /  {'upper' if keep_positive else 'lower'} side"
        action = "Release the slider" if self._section_dragging else "Pause input"
        self.status_message.setText(action + " to apply the exact capped section  ·  Display only")

    def _schedule_section_update(self, *_):
        if self.result is None or self.display_mode.currentText() != "Section":
            return
        self._show_section_preview()
        if self._section_dragging:
            self._section_timer.stop()
        else:
            self._section_timer.start(160)

    def _section_drag_started(self):
        if self.result is None or self.display_mode.currentText() != "Section":
            return
        self._section_dragging = True
        self._section_timer.stop()
        self._show_section_preview()

    def _section_drag_finished(self):
        if not self._section_dragging:
            return
        self._section_dragging = False
        self._section_timer.stop()
        self._update_display()

    def _section_slider_changed(self, value):
        if self._section_syncing or self._section_dimension is None:
            return
        self._section_syncing = True
        set_number(self.section_position, self._section_dimension * value / 1000)
        self._section_syncing = False
        self._schedule_section_update()

    def _section_position_changed(self, *_):
        if self._section_syncing or self._section_dimension is None:
            return
        self._section_syncing = True
        fraction = numeric_value(self.section_position) / self._section_dimension
        self.section_slider.setValue(min(999, max(1, round(fraction * 1000))))
        self._section_syncing = False
        self._schedule_section_update()

    def center_section_on_selected(self):
        feature = self.selected_feature()
        if feature is None:
            return
        entrance, _ = geometry.bore_axis(self.project, feature)
        index = "XYZ".index(self.section_axis.currentText())
        self.section_position.setValue(entrance[index])
        self._section_timer.stop()
        self._section_dragging = False
        self._update_display()

    def _update_display(self, fit=False):
        """Apply inspection settings only; self.result always holds the full CAD solid."""
        if self.result is None:
            return
        self._section_timer.stop()
        mode = self.display_mode.currentText()
        placing = self._pending_placement is not None
        if mode == "Section" and self._section_dragging and not placing:
            self._show_section_preview()
            return
        self._section_preview_active = False
        self.viewport.clear_section_preview()
        self.viewport.set_render_mode("X-ray" if mode == "X-ray" else "Solid")
        shown, cap = self.result, None
        if mode == "Section" and not placing:
            from .section_view import section_model

            axis = self.section_axis.currentText()
            position = numeric_value(self.section_position)
            keep_positive = bool(self.section_side.currentData())
            key = (id(self.result), axis, position, keep_positive)
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                if self._section_cache is None or self._section_cache[0] != key:
                    self._section_cache = (key, section_model(self.result, self.project.block, axis, position, keep_positive))
                shown = self._section_cache[1]
                cap = (axis, position)
                self.viewport.scene_label = f"Section {axis} = {position:g} mm  /  {'upper' if keep_positive else 'lower'} side  /  display only"
                self.status_message.setText("Section view  ·  Save and CAD export retain the complete manifold")
            except Exception as exc:
                self.viewport.scene_label = "Full solid  /  section unavailable"
                self.status_message.setText("Section unavailable: " + str(exc))
            finally:
                QApplication.restoreOverrideCursor()
        else:
            self.viewport.scene_label = "X-ray  /  internal cavity walls" if mode == "X-ray" else "Solid model  /  millimeters"
            self.status_message.setText("X-ray view  ·  Inspect internal cavities and passages" if mode == "X-ray" else "Solid view  ·  Ready to export")
        self.viewport.set_model(shown, self.project.block, fit=fit, cap_plane=cap)
        self.viewport.pick_enabled = mode != "Section" and not self._has_pending_block()
        if placing:
            self.viewport.scene_label = "Mouse placement  /  full stock faces  /  millimeters"
            self.status_message.setText(self.placement_hint.text())

    def _update_title(self):
        changed = self.dirty or self._has_pending_block()
        self.setWindowTitle(f"{'● ' if changed else ''}{self.project.name} — Manifold Design Studio {__version__}")

    def _has_pending_block(self):
        if not hasattr(self, "width_input"):
            return False
        return any(numeric_value(widget) != getattr(self.project.block, key) for widget, key in (
            (self.width_input, "width"), (self.depth_input, "depth"), (self.height_input, "height"),
        ))

    def _on_block_changed(self):
        if self._refreshing:
            return
        self.cancel_mouse_placement(notify=False)
        self._update_title()
        self._update_history_actions()
        if self._has_pending_block():
            self.status_message.setText("Stock dimensions changed  ·  Apply, Save, or Export to rebuild")

    def _apply_pending_block(self):
        """Commit displayed stock values before a dependent operation."""
        self.cancel_mouse_placement(notify=False)
        self._sync_pending_block()
        return self.apply_block() if self._has_pending_block() else True

    def _sync_pending_block(self):
        for widget in (self.width_input, self.depth_input, self.height_input):
            blocked = widget.blockSignals(True)
            widget.interpretText()
            widget.blockSignals(blocked)
        self._update_title()

    def _error(self, title, error):
        self.status_message.setText(str(error).replace("\n", "  ·  "))
        QMessageBox.warning(self, title, str(error))

    def _commit_project(self, project, mark_dirty=True, fit=False, selected_id=None, built_result=None, history_mode=None, description=None):
        mode = history_mode or ("record" if mark_dirty else "reset")
        before = self.project
        previous = self.selected_feature()
        if mode == "record" and project.circuit is not None:
            old_ids = {feature.id for _, _, feature in self._feature_entries(before)}
            new_ids = {feature.id for _, _, feature in self._feature_entries(project)}
            removed = old_ids - new_ids
            if removed and any(component.manifold_feature_id in removed for component in project.circuit.components):
                project = copy.deepcopy(project)
                for component in project.circuit.components:
                    if component.manifold_feature_id in removed:
                        component.manifold_feature_id = None
        errors = model.validate_project(project)
        if errors:
            self._error("Check your dimensions", "\n".join(str(error) for error in errors))
            return False
        self.status_message.setText("Rebuilding cut solid…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = built_result if built_result is not None else geometry.build_model(project)
        except Exception as exc:
            self._error("Unable to build this design", str(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.cancel_mouse_placement(notify=False, refresh=False)
        self._history_changing = True
        if mode == "reset":
            self._history.reset(project, selected_id, clean=not mark_dirty)
        elif mode == "record":
            self._history.record(project, selected_id, description or self._edit_description(before, project), previous_selected_id=previous.id if previous else None)
        self.project, self.result = project, result
        self.viewport.set_pick_project(project, self._mouth_cache.prepare(project))
        if mode != "restore":
            self.dirty = self._history.dirty
        self._section_cache = None
        self._cancel_section_preview()
        self._sync_section_bounds()
        self._refresh(selected_id)
        self._sync_circuit()
        if fit:
            self._circuit_needs_fit = True
            QTimer.singleShot(0, self._fit_loaded_circuit)
        self._history_changing = False
        if mode != "restore":
            selected = self.selected_feature()
            self._history.update_selection(selected.id if selected else None)
        self._update_history_actions()
        self._update_display(fit=fit)
        return True

    def set_project(self, project, mark_dirty=False):
        """Load an in-memory project, useful to integrations and screenshot tools."""
        return self._commit_project(project, mark_dirty=mark_dirty, fit=True, history_mode="reset")

    def load_demo_project(self):
        if self._confirm_discard():
            if self._commit_project(model.demo_project(), mark_dirty=False, fit=True):
                self.project_path = None
                self._update_title()

    def _refresh(self, selected_id=None):
        self._refreshing = True
        self.project_name.setText(self.project.name)
        set_number(self.width_input, self.project.block.width)
        set_number(self.depth_input, self.project.block.depth)
        set_number(self.height_input, self.project.block.height)
        features = self._feature_entries()
        self.feature_table.setRowCount(len(features))
        selected_row = 0
        for row, (kind, index, bore) in enumerate(features):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if bore.enabled else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, bore.id)
            self.feature_table.setItem(row, 0, item)
            size = "STEP" if kind == "imported" else f"{bore.steps[0].diameter:g}" if bore.steps else "—"
            items = [bore.name, bore.face.title(), size]
            for column, text in enumerate(items, 1):
                cell = QTableWidgetItem(text)
                cell.setToolTip(("Local STEP cavity\n" + bore.source_path) if kind == "imported" else "Parametric bore or cavity · dimensions in mm")
                if not bore.enabled:
                    cell.setForeground(QColor("#9aa8b7"))
                self.feature_table.setItem(row, column, cell)
            if selected_id is not None and bore.id == selected_id:
                selected_row = row
        if features:
            self.feature_table.selectRow(selected_row)
        self.feature_count.setText(str(len(features)))
        active = sum(bool(feature.enabled) for _, _, feature in features)
        stock = self.project.block.width * self.project.block.depth * self.project.block.height
        self.metric_values["features"].setText(f"{active:02d}")
        self.metric_values["stock"].setText(f"{stock / 1000:,.2f}")
        self.metric_values["solid"].setText(f"{self.result.volume / 1000:,.2f}")
        self.metric_values["removed"].setText(f"{self.result.removed_volume / 1000:,.2f}")
        self._refreshing = False
        self.selection_changed()
        self._update_title()

    def _feature_entries(self, project=None):
        project = project or self.project
        return [("bore", index, feature) for index, feature in enumerate(project.bores)] + [("imported", index, feature) for index, feature in enumerate(project.imported_cavities)]

    def selected_feature_entry(self):
        row = self.feature_table.currentRow()
        entries = self._feature_entries()
        return entries[row] if 0 <= row < len(entries) else None

    def selected_feature(self):
        entry = self.selected_feature_entry()
        return entry[2] if entry else None

    def selected_bore(self):
        entry = self.selected_feature_entry()
        return entry[2] if entry and entry[0] == "bore" else None

    def selection_changed(self):
        if self._refreshing:
            return
        bore = self.selected_feature()
        if not self._history_changing:
            self._history.update_selection(bore.id if bore else None)
        self.viewport.set_selected_bore(bore)
        if hasattr(self, "circuit_widget"):
            self._circuit_selection_syncing = True
            try:
                self.circuit_widget.select_component_by_manifold_feature(bore.id if bore else None)
            finally:
                self._circuit_selection_syncing = False
        for name in ("editBore", "moveFeature", "duplicateBore", "deleteBore"):
            self.findChild(QPushButton, name).setEnabled(bore is not None)
        if not bore:
            self.selection_title.setText("Select a feature")
            self.selection_detail.setText("Choose a feature to inspect its machining dimensions.")
            return
        axes = {"TOP": "X / Y", "BOTTOM": "X / Y", "FRONT": "X / Z", "BACK": "X / Z", "LEFT": "Y / Z", "RIGHT": "Y / Z"}
        if isinstance(bore, model.ImportedCavity):
            self.selection_title.setText(bore.name)
            self.selection_detail.setText(f"Local STEP cavity · {'Active' if bore.enabled else 'Suppressed'}\n{bore.face.title()} face · {axes[bore.face]}: {bore.u:g} / {bore.v:g} mm\nRotation {bore.rotation_degrees:g}° · {'Stock void' if bore.source_kind == 'cavity_block' else 'Direct cutter'}\n{Path(bore.source_path).name}\nSHA-256 {bore.source_sha256[:16]}…")
            return
        def step_text(step):
            end = getattr(step, "end_diameter", None)
            profile = f"Ø{step.diameter:g}" if end is None or end == step.diameter else f"Ø{step.diameter:g}→{end:g}"
            return f"{profile} × {step.length:g}"
        resolved_steps = model.effective_steps(self.project.block, bore)
        steps = "  →  ".join(step_text(step) for step in resolved_steps[:3]) + " mm"
        if len(resolved_steps) > 3:
            steps += f"\n+{len(resolved_steps) - 3} additional segments"
        self.selection_title.setText(bore.name)
        self.selection_detail.setText(f"{bore.face.title()} face · {'Through' if bore.through else 'Blind'} · {'Active' if bore.enabled else 'Suppressed'}\n{axes[bore.face]}: {bore.u:g} / {bore.v:g} mm\n{steps}")
        source = getattr(bore, "library_source", None)
        if isinstance(source, dict):
            self.selection_detail.setText(self.selection_detail.text() + "\nLibrary profile" + (" · Modified instance" if source.get("modified") else " · Source dimensions retained"))

    def rename_project(self):
        name = self.project_name.text().strip() or "Untitled manifold"
        if name != self.project.name:
            proposed = copy.deepcopy(self.project)
            proposed.name = name
            errors = model.validate_project(proposed)
            if errors:
                self._error("Check your project name", "\n".join(errors))
                return False
            selected = self.selected_feature()
            selected_id = selected.id if selected else None
            self._history.record(proposed, selected_id, "Rename project", previous_selected_id=selected_id)
            self.project = proposed
            self.viewport.set_pick_project(proposed, self.viewport._pick_footprints)
            self.viewport.set_selected_feature(self.selected_feature())
            self.dirty = self._history.dirty
            # A metadata edit must not overwrite un-applied stock dimensions.
            self._update_title()
            self._update_history_actions()
        return True

    def add_passage(self):
        if not self._apply_pending_block():
            return
        from .passage_dialog import PassageDialog
        dialog = PassageDialog(self.project, self, result=self.result)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.feature is not None:
                self._commit_project(dialog.project, selected_id=dialog.feature.id, built_result=dialog.build_result, description="Drill passage")
        finally:
            dialog.deleteLater()

    def apply_block(self):
        self._sync_pending_block()
        if not self._has_pending_block():
            return True
        proposed = copy.deepcopy(self.project)
        proposed.block = model.Block(numeric_value(self.width_input), numeric_value(self.depth_input), numeric_value(self.height_input))
        bore = self.selected_feature()
        return self._commit_project(proposed, fit=True, selected_id=bore.id if bore else None)

    def add_bore(self):
        if not self._apply_pending_block():
            return
        dialog = BoreDialog(self.project.block, parent=self)
        dialog.name_input.setText(f"Bore {len(self.project.bores) + 1:02d}")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            proposed = copy.deepcopy(self.project)
            proposed.bores.append(dialog.bore)
            self._commit_project(proposed, selected_id=dialog.bore.id)

    def add_library_cavity(self):
        if not self._apply_pending_block():
            return
        try:
            from .library_dialog import CavityLibraryDialog
            dialog = CavityLibraryDialog(self.project.block, self)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                sun_code = getattr(dialog, "selected_sun_code", None)
                if sun_code:
                    self.add_sun_cavity(code=sun_code)
                elif dialog.bore is not None:
                    self._accept_new_cavity(dialog.bore, getattr(dialog, "mouse_placement", False))
        except Exception as exc:
            self._error("Could not open cavity library", exc)

    def add_imported_cavity(self):
        if not self._apply_pending_block():
            return
        try:
            from .imported_model_dialog import ImportedModelDialog
            dialog = ImportedModelDialog(self.project.block, self)
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.feature is not None:
                self._accept_new_cavity(dialog.feature, getattr(dialog, "mouse_placement", False))
        except Exception as exc:
            self._error("Could not import local STEP cavity", exc)

    def move_selected_feature(self):
        if not self._apply_pending_block():
            return
        feature = self.selected_feature()
        if feature is None:
            return
        from .placement_dialog import PlacementDialog

        dialog = PlacementDialog(self.project, feature.id, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._commit_project(dialog.project, selected_id=feature.id, built_result=dialog.build_result)

    def _nudge_selected_feature(self, dx, dy, step, auto_repeat=False):
        """Validate an arrow move before replacing any project or CAD state."""
        v = self.viewport
        if (self._nudge_busy or QApplication.focusWidget() is not v
                or QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None
                or self._pending_placement is not None or v.placement_active
                or v._feature_press is not None or v._direct_drag or v._drag is not None):
            return False
        if auto_repeat and time.monotonic() < self._nudge_repeat_after:
            return False
        feature = self.selected_feature()
        if feature is None or not feature.enabled:
            return False
        if self._has_pending_block():
            self.status_message.setText("Apply or restore the block dimensions before moving with arrows.")
            return False
        if (self.project_name.text().strip() or "Untitled manifold") != self.project.name:
            self.status_message.setText("Finish editing the project name before moving with arrows.")
            return False
        from .keyboard_nudge import face_delta
        self._nudge_busy = True
        try:
            du, dv = face_delta(feature.face, v._basis(), dx, dy, step)
            candidate = copy.deepcopy(self.project)
            moved = next(item for item in candidate.bores + candidate.imported_cavities if item.id == feature.id)
            moved.u, moved.v = round(moved.u + du, 9), round(moved.v + dv, 9)
            errors = model.validate_project(candidate)
            if errors:
                raise model.ProjectError("  ·  ".join(str(error) for error in errors))
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                result = geometry.build_model(candidate)
            finally:
                QApplication.restoreOverrideCursor()
            if not self._commit_project(candidate, selected_id=moved.id, built_result=result, description="Move feature"):
                return False
            self.status_message.setText(f"Moved {moved.name} {step:g} mm on {moved.face.title()} face  ·  "
                                        f"Position {moved.u:g} / {moved.v:g} mm  ·  Ctrl+Z to undo")
            return True
        except Exception as exc:
            self.status_message.setText("Cannot move selection: " + str(exc).replace("\n", "  ·  "))
            return False
        finally:
            # Drop queued auto-repeat bursts after an expensive CAD operation.
            # Deliberate presses always take effect, even inside this interval.
            self._nudge_repeat_after = time.monotonic() + .12
            self._nudge_busy = False

    def add_sun_cavity(self, checked=False, *, code=None):
        if not self._apply_pending_block():
            return
        from .sun_library_dialog import SunLibraryDialog
        from .imported_model_dialog import ImportedModelDialog

        directory = None
        for feature in self.project.imported_cavities:
            if Path(feature.source_path).is_file():
                directory = Path(feature.source_path).parent
                break
        library = SunLibraryDialog(self, directory=directory)
        if code:
            library.code_input.setText(code)
            matching = next((path for path in library.directory.glob("*")
                             if path.stem.casefold() == code.casefold()
                             and path.suffix.casefold() in (".stp", ".step")), None)
            if matching:
                library.refresh_files(selected=matching)
        try:
            if library.exec() != QDialog.DialogCode.Accepted:
                return
            source_path = library.selected_path
        finally:
            library.deleteLater()
        dialog = ImportedModelDialog(self.project.block, self, source_path=source_path, suggest_stock_void=True)
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._accept_new_cavity(dialog.feature, getattr(dialog, "mouse_placement", False))
        finally:
            dialog.deleteLater()

    def _accept_new_cavity(self, feature, with_mouse=False):
        if with_mouse:
            return self.begin_mouse_placement(feature)
        proposed = copy.deepcopy(self.project)
        target = proposed.imported_cavities if isinstance(feature, model.ImportedCavity) else proposed.bores
        target.append(feature)
        return self._commit_project(proposed, selected_id=feature.id)

    def begin_mouse_placement(self, feature, existing_id=None):
        """Prepare one cutter once; no project change occurs until a valid drop."""
        from .placement_preview import PlacementPreview
        self.cancel_mouse_placement(notify=False)
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            preview = PlacementPreview.create(self.project.block, feature)
        except Exception as exc:
            self._error("Could not prepare cavity placement", exc)
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._pending_placement = preview.feature
        self._pending_move_id = existing_id
        self._cancel_section_preview()
        self.section_bar.setEnabled(False)
        # Keep the camera dimensions stable when a drag has already begun.
        self.placement_bar.setVisible(existing_id is None)
        self.viewport.begin_placement(preview)
        self._update_display()
        self._update_history_actions()
        return True

    def _mouse_placement_changed(self, message):
        self.placement_hint.setText(message)
        self.status_message.setText(message)

    def cancel_mouse_placement(self, notify=True, refresh=True):
        self.viewport.cancel_feature_drag()
        if self._pending_placement is None:
            return
        self._pending_placement = None
        self._pending_move_id = None
        self.viewport.end_placement()
        self.placement_bar.hide()
        self.section_bar.setEnabled(True)
        self._update_history_actions()
        if refresh:
            self._update_display()
        if notify:
            self.status_message.setText("Cavity placement or move cancelled")

    def _select_feature_by_id(self, feature_id):
        for row, (_, _, feature) in enumerate(self._feature_entries()):
            if feature.id == feature_id:
                self.feature_table.selectRow(row)
                return

    def _begin_existing_drag(self, feature_id):
        if self._has_pending_block():
            return False
        for _, _, feature in self._feature_entries():
            if feature.id == feature_id and feature.enabled:
                return self.begin_mouse_placement(feature, existing_id=feature_id)
        return False

    def _cancel_existing_drag(self, reason):
        self.cancel_mouse_placement(notify=False)
        self.status_message.setText("Move cancelled: " + reason)

    def _drop_existing_cavity(self, face, u, v):
        if self._pending_move_id is None:
            return
        if not self._place_pending_cavity(face, u, v):
            self._cancel_existing_drag(self.status_message.text())

    def _place_pending_cavity(self, face, u, v):
        if self._pending_placement is None:
            return False
        preview = self.viewport._placement_preview
        error = preview.error_at(self.project.block, face, u, v)
        if error:
            self._mouse_placement_changed(error)
            return False
        feature = preview.feature_at(face, u, v)
        proposed = copy.deepcopy(self.project)
        target = proposed.imported_cavities if isinstance(feature, model.ImportedCavity) else proposed.bores
        if self._pending_move_id is None:
            target.append(feature)
        else:
            index = next((i for i, current in enumerate(target) if current.id == self._pending_move_id), None)
            if index is None:
                self._mouse_placement_changed("The original feature is no longer available.")
                return False
            original = target[index]
            if feature.face == original.face and abs(feature.u - original.u) < 1e-8 and abs(feature.v - original.v) < 1e-8:
                self.cancel_mouse_placement(notify=False)
                return True
            target[index] = feature
        # _commit_project keeps this pending state on error, so another location
        # can be tried. Success clears it only after the exact cut has built.
        return self._commit_project(proposed, selected_id=feature.id)

    def edit_selected_bore(self):
        if not self._apply_pending_block():
            return
        entry = self.selected_feature_entry()
        if entry is None:
            return
        kind, index, bore = entry
        if kind == "imported":
            try:
                from .imported_model_dialog import ImportedModelDialog
                dialog = ImportedModelDialog(self.project.block, self, feature=bore)
                if dialog.exec() == QDialog.DialogCode.Accepted and dialog.feature is not None:
                    proposed = copy.deepcopy(self.project)
                    proposed.imported_cavities[index] = dialog.feature
                    self._commit_project(proposed, selected_id=bore.id)
            except Exception as exc:
                self._error("Could not edit local STEP cavity", exc)
            return
        dialog = BoreDialog(self.project.block, bore, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            proposed = copy.deepcopy(self.project)
            proposed.bores[index] = dialog.bore
            self._commit_project(proposed, selected_id=bore.id)

    def delete_selected_bore(self):
        if not self._apply_pending_block():
            return
        entry = self.selected_feature_entry()
        if entry is None:
            return
        kind, index, _ = entry
        proposed = copy.deepcopy(self.project)
        del (proposed.imported_cavities if kind == "imported" else proposed.bores)[index]
        self._commit_project(proposed)

    def duplicate_selected_bore(self):
        if not self._apply_pending_block():
            return
        entry = self.selected_feature_entry()
        if entry is None:
            return
        kind, index, bore = entry
        import uuid
        proposed = copy.deepcopy(self.project)
        duplicate = copy.deepcopy(bore)
        duplicate.id = str(uuid.uuid4())
        duplicate.name += " copy"
        if kind == "imported":
            try:
                from . import imported_models
                cutter = imported_models.placed_shape(self.project, bore)
                bounds = imported_models.shape_bounds(cutter)
                axis = 1 if bore.face in ("LEFT", "RIGHT") else 0
                low, high = bounds[axis], bounds[axis + 3]
                limit = self.project.block.depth if axis == 1 else self.project.block.width
                offset = high - low + 4
                if high + offset < limit and low + offset > 0:
                    duplicate.u += offset
                elif low - offset > 0 and high - offset < limit:
                    duplicate.u -= offset
                else:
                    self._error("No room for a duplicate", "There is no room beside this STEP cavity. Enlarge the block or edit placement first.")
                    return
                proposed.imported_cavities.append(duplicate)
                self._commit_project(proposed, selected_id=duplicate.id)
            except Exception as exc:
                self._error("Could not duplicate local STEP cavity", exc)
            return
        # Place the copy beside the original when stock permits.
        limit = self.project.block.depth if bore.face in ("LEFT", "RIGHT") else self.project.block.width
        radius = max(max(step.diameter, getattr(step, "end_diameter", None) or 0) for step in bore.steps) / 2
        offset = radius * 2 + 4
        if duplicate.u + offset + radius < limit:
            duplicate.u += offset
        elif duplicate.u - offset - radius > 0:
            duplicate.u -= offset
        else:
            self._error("No room for a duplicate", "The block has no room beside this feature. Add a bore on another face or enlarge the stock.")
            return
        proposed.bores.append(duplicate)
        self._commit_project(proposed, selected_id=duplicate.id)

    def toggle_feature(self, item):
        if self._refreshing or item.column() != 0:
            return
        row = item.row()
        enabled = item.checkState() == Qt.CheckState.Checked
        entries = self._feature_entries()
        if not 0 <= row < len(entries):
            return
        kind, index, feature = entries[row]
        if not self._apply_pending_block():
            self._refreshing = True
            self.feature_table.item(row, 0).setCheckState(Qt.CheckState.Checked if feature.enabled else Qt.CheckState.Unchecked)
            self._refreshing = False
            return
        proposed = copy.deepcopy(self.project)
        features = proposed.imported_cavities if kind == "imported" else proposed.bores
        features[index].enabled = enabled
        if not self._commit_project(proposed, selected_id=features[index].id):
            self._refresh(feature.id)

    def _confirm_discard(self):
        if not self.rename_project():
            return False
        if not self.dirty and not self._has_pending_block():
            return True
        choice = QMessageBox.question(self, "Save your project?", f"Save changes to “{self.project.name}” before continuing?", QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        if choice == QMessageBox.StandardButton.Save:
            return self.save_project()
        return choice == QMessageBox.StandardButton.Discard

    def new_project(self):
        if self._confirm_discard():
            if self._commit_project(model.new_project(), mark_dirty=False, fit=True):
                self.project_path = None
                self._update_title()

    def open_project(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Open manifold project", str(self.project_path.parent) if self.project_path else "", "Manifold projects (*.manifold.json *.json)")
        if not filename or not self._confirm_discard():
            return
        try:
            proposed = model.load_project(filename)
            if self._commit_project(proposed, mark_dirty=False, fit=True):
                self.project_path = Path(filename)
                self._update_title()
                self.status_message.setText(f"Opened {Path(filename).name}")
        except Exception as exc:
            self._error("Could not open project", exc)

    def save_project(self):
        if not self.rename_project():
            return False
        if not self._apply_pending_block():
            return False
        if self.project_path is None:
            return self.save_project_as()
        try:
            model.save_project(self.project, self.project_path)
            self._history.mark_clean()
            self.dirty = False
            self._update_history_actions()
            self._update_title()
            self.status_message.setText(f"Saved {self.project_path.name}")
            return True
        except Exception as exc:
            self._error("Could not save project", exc)
            return False

    def save_project_as(self):
        if not self.rename_project():
            return False
        if not self._apply_pending_block():
            return False
        suggested = str(self.project_path) if self.project_path else self.project.name + ".manifold.json"
        filename, _ = QFileDialog.getSaveFileName(self, "Save manifold project", suggested, "Manifold projects (*.manifold.json);;JSON (*.json)")
        if not filename:
            return False
        if not filename.lower().endswith(".json"):
            filename += ".manifold.json"
        old_path = self.project_path
        self.project_path = Path(filename)
        if self.save_project():
            return True
        self.project_path = old_path
        return False

    def _export(self, kind):
        if not self.rename_project():
            return
        if not self._apply_pending_block():
            return
        extensions = {"step": ("STEP solid (*.step *.stp)", ".step", geometry.export_step), "stl": ("STL mesh (*.stl)", ".stl", geometry.export_stl), "csv": ("CSV bore schedule (*.csv)", ".csv", geometry.export_schedule)}
        file_filter, extension, callback = extensions[kind]
        directory = self.project_path.parent if self.project_path else Path.cwd()
        filename, _ = QFileDialog.getSaveFileName(self, "Export " + kind.upper(), str(directory / (self.project.name + extension)), file_filter)
        if not filename:
            return
        if not Path(filename).suffix:
            filename += extension
        self.status_message.setText("Exporting " + kind.upper() + "…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            callback(self.project, filename)
            self.status_message.setText(f"Exported {Path(filename).name}")
        except Exception as exc:
            self._error("Export failed", exc)
        finally:
            QApplication.restoreOverrideCursor()

    def export_step(self):
        self._export("step")

    def export_stl(self):
        self._export("stl")

    def export_schedule(self):
        self._export("csv")

    def closeEvent(self, event):
        if self._confirm_discard():
            if self._ai_dialog is not None:
                self._ai_dialog.shutdown()
                self._ai_dialog.close()
            self._spacemouse_closed = True
            if self._spacemouse is not None:
                self._spacemouse.close()
            self.cancel_mouse_placement(notify=False, refresh=False)
            self._cancel_section_preview()
            self.viewport.close_renderer()
            event.accept()
        else:
            event.ignore()
