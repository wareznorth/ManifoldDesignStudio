"""Search, inspect, and place dimensioned cavity-library entries."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from . import model
from .gui import label, number, numeric_value, set_number


class CavityProfilePreview(QWidget):
    """An axial section of the exact profile supplied by the library adapter."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cavityProfilePreview")
        self.setMinimumSize(280, 210)
        self.steps = []
        self.message = "Select a cavity to inspect its profile"

    def set_profile(self, steps, supported=True):
        self.steps = list(steps) if supported else []
        self.message = "Profile geometry is unavailable for this entry"
        self.update()

    @staticmethod
    def _end_diameter(step):
        for field in ("end_diameter", "diameter_end"):
            value = getattr(step, field, None)
            if value is not None:
                return float(value)
        return float(step.diameter)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#142339"))
        painter.setPen(QColor("#8fa8c4"))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(17, 24, "AXIAL SECTION  /  mm")
        if not self.steps:
            painter.setPen(QColor("#9aadc3"))
            painter.drawText(QRectF(22, 45, self.width() - 44, self.height() - 60), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
            return
        total = sum(step.length for step in self.steps)
        maximum = max(max(float(step.diameter), self._end_diameter(step)) for step in self.steps)
        if total <= 0 or maximum <= 0:
            return
        top, bottom = 49.0, self.height() - 37.0
        center_x = self.width() / 2 - 12
        scale = min((self.width() - 120) / maximum, (bottom - top) / total)
        depth_px = total * scale
        left_points, right_points = [], []
        depth = 0.0
        for step in self.steps:
            y0, y1 = top + depth * scale, top + (depth + step.length) * scale
            r0, r1 = float(step.diameter) * scale / 2, self._end_diameter(step) * scale / 2
            left_points.extend([QPointF(center_x - r0, y0), QPointF(center_x - r1, y1)])
            right_points.extend([QPointF(center_x + r0, y0), QPointF(center_x + r1, y1)])
            depth += step.length
        path = QPainterPath(left_points[0])
        for point in left_points[1:] + list(reversed(right_points)):
            path.lineTo(point)
        path.closeSubpath()
        painter.setBrush(QColor("#7a9dbc"))
        painter.setPen(QPen(QColor("#bad1e4"), 1.4))
        painter.drawPath(path)
        painter.setPen(QPen(QColor("#ebaa72"), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(center_x, top - 10), QPointF(center_x, top + depth_px + 10))
        painter.setPen(QPen(QColor("#607c99"), 1))
        dimension_x = center_x + maximum * scale / 2 + 20
        painter.drawLine(QPointF(dimension_x, top), QPointF(dimension_x, top + depth_px))
        for y in (top, top + depth_px):
            painter.drawLine(QPointF(dimension_x - 5, y), QPointF(dimension_x + 5, y))
        painter.setPen(QColor("#c5d6e8"))
        painter.drawText(QRectF(dimension_x + 5, top + depth_px / 2 - 12, 65, 24), Qt.AlignmentFlag.AlignVCenter, f"{total:g}")
        painter.drawText(QRectF(0, self.height() - 29, self.width(), 20), Qt.AlignmentFlag.AlignCenter, f"Maximum Ø {maximum:g} mm   ·   Depth {total:g} mm")


class NewCavityDefinitionDialog(QDialog):
    """Author an original cavity as consecutive cylindrical or conical segments."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.definition = None
        self.setObjectName("newCavityDefinitionDialog")
        self.setWindowTitle("New cavity definition — Manifold Design Studio")
        self.resize(650, 480)
        layout = QVBoxLayout(self)
        note = label("Define the cutting profile from the entry face inward. All dimensions are in millimetres.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QFormLayout()
        self.name_input = QLineEdit("My cavity")
        self.name_input.setObjectName("newCavityName")
        self.manufacturer_input = QLineEdit("Custom")
        self.manufacturer_input.setObjectName("newCavityManufacturer")
        form.addRow("Name", self.name_input)
        form.addRow("Manufacturer / author", self.manufacturer_input)
        layout.addLayout(form)
        self.segments_table = QTableWidget(0, 3)
        self.segments_table.setObjectName("newCavitySegments")
        self.segments_table.setHorizontalHeaderLabels(["START Ø mm", "END Ø mm", "LENGTH mm"])
        self.segments_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.segments_table.verticalHeader().setDefaultSectionSize(46)
        layout.addWidget(self.segments_table, 1)
        row_buttons = QHBoxLayout()
        add = QPushButton("Add segment")
        add.clicked.connect(lambda: self.add_segment())
        row_buttons.addWidget(add)
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self.remove_segment)
        row_buttons.addWidget(remove)
        row_buttons.addStretch()
        layout.addLayout(row_buttons)
        self.error_label = label("")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #b84c35;")
        layout.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add to library")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add_segment()

    def add_segment(self, diameter=12.0, end_diameter=None, length=10.0):
        if self.segments_table.rowCount() >= model.MAX_STEPS:
            return
        row = self.segments_table.rowCount()
        self.segments_table.insertRow(row)
        for column, value in enumerate((diameter, diameter if end_diameter is None else end_diameter, length)):
            spin = QDoubleSpinBox()
            spin.setDecimals(4)
            spin.setRange(0.0 if column == 1 else 0.0001, model.MAX_DIMENSION)
            spin.setValue(value)
            spin.setKeyboardTracking(False)
            self.segments_table.setCellWidget(row, column, spin)
        self.segments_table.selectRow(row)

    def remove_segment(self):
        row = self.segments_table.currentRow()
        if row >= 0:
            self.segments_table.removeRow(row)

    def accept(self):
        from .library import CavityLibrary
        segments = []
        for row in range(self.segments_table.rowCount()):
            diameter, end, length = (self.segments_table.cellWidget(row, column).value() for column in range(3))
            segment = {"diameter": diameter, "length": length}
            if end != diameter:
                segment["end_diameter"] = end
            segments.append(segment)
        entry = {
            "id": "user:" + uuid4().hex,
            "name": self.name_input.text().strip(),
            "units": "mm", "category": "Custom Cavity",
            "manufacturer": self.manufacturer_input.text().strip() or "Custom",
            "description": "User-authored axial cavity definition.",
            "geometry": {"kind": "parametric", "segments": segments},
            "ports": [],
            "datum": {"origin": "mouth", "inward_axis": "+Z", "u_axis": "+X", "status": "defined"},
            "sources": [{"id": "author:user", "title": "User-authored definition", "publisher": "User", "redistribution": "original"}],
            "metadata": {},
        }
        try:
            CavityLibrary.from_document({"format": "manifold-studio.cavity-library", "version": 1,
                                         "name": "New cavity definition", "entries": [entry]})
        except Exception as exc:
            self.error_label.setText(str(exc))
            return
        self.definition = entry
        super().accept()


class CavityLibraryDialog(QDialog):
    def __init__(self, block, parent=None, catalog=None):
        super().__init__(parent)
        if catalog is None:
            from .library import CavityLibrary
            catalog = CavityLibrary()
        self.catalog = catalog
        self.block = block
        self.entry = None
        self.profile = None
        self.bore = None
        self.mouse_placement = False
        self.selected_sun_code = None
        self.library_modified = False
        self.entries = []
        self.setObjectName("cavityLibraryDialog")
        self.setWindowTitle("Cavity library — Manifold Design Studio")
        self.resize(1230, 850)
        self.setMinimumSize(1000, 710)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(25, 23, 25, 20)
        layout.setSpacing(14)
        heading = QHBoxLayout()
        title = QVBoxLayout()
        title.addWidget(label("Cavity library", "brand"))
        title.addWidget(label("Choose an original profile or download a Sun model for review and placement.", "muted"))
        heading.addLayout(title)
        heading.addStretch()
        self.result_count = label("", "muted")
        heading.addWidget(self.result_count)
        layout.addLayout(heading)
        library_actions = QHBoxLayout()
        self.open_library_button = QPushButton("Open library…")
        self.open_library_button.setObjectName("openCavityLibrary")
        self.open_library_button.clicked.connect(self.open_library)
        library_actions.addWidget(self.open_library_button)
        self.save_library_button = QPushButton("Save library as…")
        self.save_library_button.setObjectName("saveCavityLibrary")
        self.save_library_button.clicked.connect(self.save_library_as)
        library_actions.addWidget(self.save_library_button)
        self.new_definition_button = QPushButton("New definition…")
        self.new_definition_button.setObjectName("newCavityDefinition")
        self.new_definition_button.clicked.connect(self.new_definition)
        library_actions.addWidget(self.new_definition_button)
        library_actions.addStretch()
        self.library_name_label = label("", "muted")
        self.library_name_label.setTextFormat(Qt.TextFormat.PlainText)
        library_actions.addWidget(self.library_name_label)
        layout.addLayout(library_actions)
        filters = QGridLayout()
        filters.setHorizontalSpacing(9)
        self.search_input = QLineEdit()
        self.search_input.setObjectName("librarySearch")
        self.search_input.setPlaceholderText("Search cavity name, code, or manufacturer…")
        self.units_filter = QComboBox()
        self.units_filter.setObjectName("libraryUnits")
        self.units_filter.addItem("All units", None)
        self.units_filter.addItem("Metric", "mm")
        self.units_filter.addItem("Inch", "inch")
        self.category_filter = QComboBox()
        self.category_filter.setObjectName("libraryCategory")
        self.category_filter.addItem("All categories", None)
        for category in self.catalog.categories():
            self.category_filter.addItem(category, category)
        self.manufacturer_filter = QComboBox()
        self.manufacturer_filter.setObjectName("libraryManufacturer")
        self.manufacturer_filter.addItem("All manufacturers", None)
        for manufacturer in self.catalog.manufacturers():
            self.manufacturer_filter.addItem(manufacturer, manufacturer)
        filters.addWidget(self.search_input, 0, 0)
        filters.addWidget(self.units_filter, 0, 1)
        filters.addWidget(self.category_filter, 0, 2)
        filters.addWidget(self.manufacturer_filter, 0, 3)
        filters.setColumnStretch(0, 3)
        for column in (1, 2, 3):
            filters.setColumnStretch(column, 1)
        layout.addLayout(filters)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        catalog_panel = QWidget()
        catalog_layout = QVBoxLayout(catalog_panel)
        catalog_layout.setContentsMargins(0, 0, 0, 0)
        catalog_layout.setSpacing(12)
        self.catalog_table = QTableWidget(0, 5)
        self.catalog_table.setObjectName("libraryTable")
        self.catalog_table.setHorizontalHeaderLabels(["CAVITY", "MANUFACTURER", "CATEGORY", "UNITS", "GEOMETRY"])
        self.catalog_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3, 4):
            self.catalog_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.catalog_table.verticalHeader().setVisible(False)
        self.catalog_table.verticalHeader().setDefaultSectionSize(36)
        self.catalog_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.catalog_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.catalog_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.catalog_table.setAlternatingRowColors(True)
        self.catalog_table.itemSelectionChanged.connect(self.select_entry)
        catalog_layout.addWidget(self.catalog_table, 1)
        splitter.addWidget(catalog_panel)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(380)
        detail_widget = QWidget()
        details = QVBoxLayout(detail_widget)
        details.setContentsMargins(18, 0, 2, 2)
        details.setSpacing(11)
        self.entry_title = label("Choose a cavity", "panelTitle")
        self.entry_title.setTextFormat(Qt.TextFormat.PlainText)
        self.entry_title.setWordWrap(True)
        details.addWidget(self.entry_title)
        self.entry_subtitle = label("", "muted")
        self.entry_subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.entry_subtitle.setWordWrap(True)
        details.addWidget(self.entry_subtitle)
        self.preview = CavityProfilePreview()
        details.addWidget(self.preview)
        self.support_label = label("", "section")
        details.addWidget(self.support_label)
        self.profile_note = label("", "muted")
        self.profile_note.setTextFormat(Qt.TextFormat.PlainText)
        self.profile_note.setWordWrap(True)
        details.addWidget(self.profile_note)
        self.steps_table = QTableWidget(0, 3)
        self.steps_table.setObjectName("libraryDimensions")
        self.steps_table.setHorizontalHeaderLabels(["START Ø mm", "END Ø mm", "LENGTH mm"])
        self.steps_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.steps_table.verticalHeader().setVisible(False)
        self.steps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.steps_table.setMinimumHeight(110)
        self.steps_table.setMaximumHeight(170)
        details.addWidget(self.steps_table)
        source_title = label("DEFINITION DETAILS", "section")
        details.addWidget(source_title)
        self.definition_table = QTableWidget(0, 0)
        self.definition_table.setObjectName("libraryDefinitionDetails")
        self.definition_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.definition_table.horizontalHeader().setStretchLastSection(True)
        self.definition_table.verticalHeader().setVisible(False)
        self.definition_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.definition_table.setMinimumHeight(100)
        self.definition_table.setMaximumHeight(180)
        details.addWidget(self.definition_table)
        placement = QFrame()
        self.placement_panel = placement
        placement.setObjectName("selectionCard")
        placement_layout = QVBoxLayout(placement)
        placement_layout.setContentsMargins(13, 13, 13, 13)
        placement_layout.addWidget(label("PLACEMENT", "section"))
        form = QFormLayout()
        form.setSpacing(8)
        self.name_input = QLineEdit()
        self.name_input.setObjectName("libraryFeatureName")
        self.face_input = QComboBox()
        self.face_input.setObjectName("libraryPlacementFace")
        for face in model.FACES:
            self.face_input.addItem(face.title(), face)
        self.u_input, self.v_input = number(block.width / 2, 0), number(block.depth / 2, 0)
        self.u_input.setObjectName("libraryPlacementU")
        self.v_input.setObjectName("libraryPlacementV")
        self.u_label, self.v_label = QLabel(), QLabel()
        form.addRow("Feature name", self.name_input)
        form.addRow("Entry face", self.face_input)
        form.addRow(self.u_label, self.u_input)
        form.addRow(self.v_label, self.v_input)
        placement_layout.addLayout(form)
        self.placement_hint = label("", "muted")
        self.placement_hint.setWordWrap(True)
        placement_layout.addWidget(self.placement_hint)
        catalog_layout.addWidget(placement)
        self.source_label = label("", "muted")
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.source_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.source_label.setWordWrap(True)
        details.addWidget(self.source_label)
        details.addStretch()
        scroll.setWidget(detail_widget)
        splitter.addWidget(scroll)
        splitter.setSizes([690, 460])
        self.error_label = label("")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setStyleSheet("color: #b84c35;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        mouse_hint = label("Place with mouse: then click a block face, move the preview, and click to place.", "muted")
        mouse_hint.setWordWrap(True)
        layout.addWidget(mouse_hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.place_button = buttons.addButton("Place at entered coordinates", QDialogButtonBox.ButtonRole.AcceptRole)
        self.place_button.setEnabled(False)
        self.place_button.setAutoDefault(False)
        self.mouse_button = buttons.addButton("Place with mouse", QDialogButtonBox.ButtonRole.ActionRole)
        self.mouse_button.setObjectName("primary")
        self.mouse_button.setEnabled(False)
        self.mouse_button.setDefault(True)
        self.mouse_button.clicked.connect(self.accept_with_mouse)
        self.sun_button = buttons.addButton("Download and review Sun model", QDialogButtonBox.ButtonRole.ActionRole)
        self.sun_button.setObjectName("getSunCavityModel")
        self.sun_button.setAutoDefault(False)
        self.sun_button.setEnabled(False)
        self.sun_button.hide()
        self.sun_button.clicked.connect(self.accept_sun_model)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self.refresh_search)
        self.search_input.textChanged.connect(lambda *_: self._search_timer.start(160))
        for widget in (self.units_filter, self.category_filter, self.manufacturer_filter):
            widget.currentIndexChanged.connect(lambda *_: self._search_timer.start(0))
        self.face_input.currentIndexChanged.connect(self.face_changed)
        self.face_changed()
        self.update_library_name()
        self.refresh_search()

    def update_library_name(self):
        name = self.catalog.document.get("name", "Cavity library")
        self.library_name_label.setText(str(name) + (" · Unsaved changes" if self.library_modified else ""))

    def _replace_catalog(self, catalog, *, modified=False, select_id=None):
        self.catalog = catalog
        self.library_modified = modified
        self._search_timer.stop()
        for control in (self.search_input, self.units_filter, self.category_filter, self.manufacturer_filter):
            control.blockSignals(True)
        self.search_input.clear()
        self.units_filter.setCurrentIndex(0)
        self.category_filter.clear()
        self.category_filter.addItem("All categories", None)
        for category in self.catalog.categories():
            self.category_filter.addItem(category, category)
        self.manufacturer_filter.clear()
        self.manufacturer_filter.addItem("All manufacturers", None)
        for manufacturer in self.catalog.manufacturers():
            self.manufacturer_filter.addItem(manufacturer, manufacturer)
        for control in (self.search_input, self.units_filter, self.category_filter, self.manufacturer_filter):
            control.blockSignals(False)
        self.update_library_name()
        self.refresh_search()
        if select_id is not None:
            for row, entry in enumerate(self.entries):
                if entry.id == select_id:
                    self.catalog_table.selectRow(row)
                    self.select_entry()
                    break

    def open_library(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open cavity library", "", "Cavity library (*.json)")
        if path:
            self.load_library_path(path)

    def load_library_path(self, path):
        from .library import CavityLibrary
        try:
            catalog = CavityLibrary(path)
            self._replace_catalog(catalog)
            self.error_label.setText("")
            return True
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False

    def save_library_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save cavity library", "My cavity library.json", "Cavity library (*.json)")
        if path:
            self.save_library_path(path)

    def save_library_path(self, path):
        try:
            path = Path(path)
            if path.suffix.casefold() != ".json":
                path = path.with_suffix(".json")
            self.catalog.write(path)
            self.library_modified = False
            self.update_library_name()
            self.error_label.setText("")
            return True
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False

    def new_definition(self):
        dialog = NewCavityDefinitionDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.definition:
            if self.add_definition(dialog.definition):
                self.save_library_as()

    def add_definition(self, definition):
        from .library import CavityLibrary
        try:
            document = self.catalog.document
            document["entries"].append(definition)
            catalog = CavityLibrary.from_document(document)
            self._replace_catalog(catalog, modified=True, select_id=definition["id"])
            self.error_label.setText("")
            return True
        except Exception as exc:
            self.error_label.setText(str(exc))
            return False

    @staticmethod
    def _download_code(entry):
        geometry = entry.geometry
        if geometry.get("kind") == "step_download" and geometry.get("provider") == "sun-hydraulics":
            return geometry.get("code")
        return None

    def refresh_search(self):
        self._search_timer.stop()
        try:
            self.entries = self.catalog.search(query=self.search_input.text().strip(), units=self.units_filter.currentData(), category=self.category_filter.currentData(), manufacturer=self.manufacturer_filter.currentData(), limit=1000)
            self.catalog_table.blockSignals(True)
            self.catalog_table.setRowCount(len(self.entries))
            for row, entry in enumerate(self.entries):
                sun_code = self._download_code(entry)
                geometry = "Sun STEP" if sun_code else "Defined profile"
                units_text = "From model" if sun_code else "Metric" if entry.units == "mm" else "Inch"
                for column, value in enumerate((entry.name, entry.manufacturer, entry.category, units_text, geometry)):
                    self.catalog_table.setItem(row, column, QTableWidgetItem(str(value or "—")))
                self.catalog_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, entry.id)
            self.catalog_table.blockSignals(False)
            self.result_count.setText(f"{len(self.entries):,} results" + ("  ·  Refine search to see more" if len(self.entries) >= 1000 else ""))
            if self.entries:
                self.catalog_table.blockSignals(True)
                self.catalog_table.selectRow(0)
                self.catalog_table.blockSignals(False)
                self.select_entry()
            else:
                self.entry, self.profile = None, None
                self.entry_title.setText("No matching cavities")
                self.entry_subtitle.setText("Try a different name, unit system, or manufacturer.")
                self.preview.set_profile([], False)
                self.steps_table.setRowCount(0)
                self.definition_table.setRowCount(0)
                self.support_label.setText("")
                self.profile_note.setText("")
                self.source_label.setText("")
                self.place_button.setEnabled(False)
                self.mouse_button.setEnabled(False)
                self.sun_button.setEnabled(False)
        except Exception as exc:
            self.catalog_table.blockSignals(False)
            self.entry, self.profile = None, None
            self.place_button.setEnabled(False)
            self.mouse_button.setEnabled(False)
            self.sun_button.setEnabled(False)
            self.error_label.setText(str(exc))

    def select_entry(self):
        row = self.catalog_table.currentRow()
        if row < 0 or row >= len(self.entries):
            return
        try:
            self.entry = self.catalog.get(self.entries[row].id)
            self.profile = self.catalog.profile(self.entry.id)
            sun_code = self._download_code(self.entry)
            self.entry_title.setText(self.entry.name)
            units_note = "STEP units checked on import" if sun_code else "Metric definition" if self.entry.units == "mm" else "Inch definition, displayed in mm"
            self.entry_subtitle.setText(f"{self.entry.manufacturer or 'General library'}  ·  {self.entry.category or 'Cavity'}  ·  {units_note}")
            self.name_input.setText(self.entry.name)
            self.preview.set_profile(self.profile.steps_mm, self.profile.supported)
            if sun_code:
                self.preview.message = "Download the Sun STEP model, then review its geometry and entry face before placing it."
            self.support_label.setText("SUN MODEL · REVIEW BEFORE PLACEMENT" if sun_code else "READY TO PLACE" if self.profile.supported else "DEFINITION NEEDS REVIEW")
            self.support_label.setStyleSheet("color: #368269;" if self.profile.supported else "color: #ad6b35;")
            notes = list(self.profile.limitations) + list(self.profile.warnings)
            if self.entry.description:
                notes.append(self.entry.description)
            if not self.entry.ports:
                notes.append("Port regions have not been defined for this entry.")
            else:
                notes.append(f"{len(self.entry.ports)} port definitions are recorded; check their source and verification status before use.")
            if self.entry.datum.get("status") == "review-required":
                notes.append("The entry datum requires model review before placement.")
            if self.profile.supported:
                notes.insert(0, f"Profile Ø{self.profile.max_diameter_mm:g} × {self.profile.total_depth_mm:g} mm deep.")
            self.profile_note.setText("\n".join(str(note) for note in notes))
            self.steps_table.setRowCount(len(self.profile.steps_mm))
            for index, step in enumerate(self.profile.steps_mm):
                values = (step.diameter, CavityProfilePreview._end_diameter(step), step.length)
                for column, value in enumerate(values):
                    self.steps_table.setItem(index, column, QTableWidgetItem(f"{value:g}"))
            source_rows = list(self.profile.source_rows)
            if self.entry.ports:
                source_rows += [{"section": "Port", **port} for port in self.entry.ports]
            columns = list(dict.fromkeys(key for source in source_rows for key in source))
            self.definition_table.setColumnCount(len(columns))
            self.definition_table.setHorizontalHeaderLabels([str(key) for key in columns])
            self.definition_table.setRowCount(len(source_rows))
            for index, source in enumerate(source_rows):
                for column, key in enumerate(columns):
                    self.definition_table.setItem(index, column, QTableWidgetItem(str(source.get(key, ""))))
            sources = []
            for source in self.entry.sources:
                source_text = str(source.get("title", "Source"))
                if source.get("publisher"):
                    source_text += " · " + str(source["publisher"])
                if source.get("url"):
                    source_text += "\n" + str(source["url"])
                sources.append(source_text)
            if sun_code:
                sources.append("Sun CAD files are downloaded to your local model folder; they are not embedded in this library.")
            self.source_label.setText("\n\n".join(sources) or "No source information supplied.")
            self.place_button.setEnabled(bool(self.profile.supported))
            self.mouse_button.setEnabled(bool(self.profile.supported))
            self.sun_button.setEnabled(bool(sun_code))
            self.place_button.setVisible(not sun_code)
            self.mouse_button.setVisible(not sun_code)
            self.sun_button.setVisible(bool(sun_code))
            self.placement_panel.setEnabled(not sun_code)
            self.mouse_button.setDefault(bool(self.profile.supported))
            self.sun_button.setDefault(bool(sun_code))
            self.error_label.setText("")
            self.update_placement_hint()
        except Exception as exc:
            self.place_button.setEnabled(False)
            self.mouse_button.setEnabled(False)
            self.sun_button.setEnabled(False)
            self.error_label.setText(str(exc))

    def face_changed(self):
        face = self.face_input.currentData()
        u, v, _ = model.face_dimensions(self.block, face)
        axes = ("X", "Y") if face in ("TOP", "BOTTOM") else ("X", "Z") if face in ("FRONT", "BACK") else ("Y", "Z")
        self.u_label.setText(axes[0] + " position (mm)")
        self.v_label.setText(axes[1] + " position (mm)")
        set_number(self.u_input, u / 2)
        set_number(self.v_input, v / 2)
        self.update_placement_hint()

    def update_placement_hint(self):
        if self.entry is not None and self._download_code(self.entry):
            self.placement_hint.setText("Choose the entry face and position after downloading and reviewing the model.")
            return
        face = self.face_input.currentData()
        thickness = model.face_dimensions(self.block, face)[2]
        text = f"Entry at the stock surface · Axis normal to {face.title()} · Available depth {thickness:g} mm."
        if self.profile is not None and self.profile.steps_mm:
            text += f" Library profile depth: {self.profile.total_depth_mm:.3f} mm."
        self.placement_hint.setText(text)

    def accept(self):
        self._accept_placement(mouse=False)

    def accept_with_mouse(self):
        self._accept_placement(mouse=True)

    def accept_sun_model(self):
        if self.entry is None:
            return
        code = self._download_code(self.entry)
        if not code:
            return
        self.selected_sun_code = code
        self.bore = None
        self.mouse_placement = False
        super().accept()

    def _accept_placement(self, *, mouse):
        if self.entry is None or self.profile is None or not self.profile.supported:
            return
        try:
            bore = self.catalog.make_bore(self.entry.id, face=self.face_input.currentData(), u=numeric_value(self.u_input), v=numeric_value(self.v_input), name=self.name_input.text().strip() or self.entry.name)
            if not mouse:
                errors = model.validate_project(model.Project(name="Library placement", block=self.block, bores=[bore]))
                if errors:
                    self.error_label.setText("\n".join(errors))
                    return
            self.bore = bore
            self.selected_sun_code = None
            self.mouse_placement = mouse
            super().accept()
        except Exception as exc:
            self.error_label.setText(str(exc))
