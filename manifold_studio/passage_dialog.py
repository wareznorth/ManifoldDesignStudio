"""Explicit straight passage drilling with a light outline and exact review."""
from __future__ import annotations

import copy
from dataclasses import asdict

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QScrollArea, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from . import geometry, model
from .gui import label, number, numeric_value, set_number
from .placement_preview import PlacementPreview
from .viewport import ManifoldViewport


class PassageDialog(QDialog):
    """A proposed cut stays local until the user checks and applies it."""

    def __init__(self, project, parent=None, result=None):
        super().__init__(parent)
        self.setObjectName("passageDialog")
        self.setWindowTitle("Drill passage — Manifold Design Studio")
        self.resize(1210, 850)
        self.setMinimumSize(980, 690)
        self.original_project = copy.deepcopy(project)
        self.project = self.feature = self.build_result = None
        self.analysis = None
        self._checked_signature = None
        self._syncing = True
        self._picking = False
        self._pick_original = None
        self._feature_id = model.Bore("Passage", "TOP", 0, 0, []).id
        self.base_result = result if result is not None else geometry.build_model(self.original_project)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)
        outer.addWidget(label("Drill a passage", "panelTitle"))
        hint = label("Choose an entry face and location, set the diameter and depth, then check the proposed cut before applying it.", "muted")
        hint.setWordWrap(True)
        outer.addWidget(hint)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)
        controls = QWidget()
        left = QVBoxLayout(controls)
        left.setContentsMargins(0, 0, 15, 0)
        left.setSpacing(10)
        self.form_widget = QWidget()
        form = QFormLayout(self.form_widget)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(9)
        block = self.original_project.block
        self.name_input = QLineEdit(f"Passage {len(project.bores) + 1:02d}")
        self.name_input.setObjectName("passageName")
        self.face_input = QComboBox()
        self.face_input.setObjectName("passageFace")
        for face in model.FACES:
            self.face_input.addItem(face.title(), face)
        self.u_input = number(block.width / 2, 0, 2000, 3)
        self.v_input = number(block.depth / 2, 0, 2000, 3)
        self.diameter_input = number(8, 0.001, 2000, 3)
        self.depth_input = number(min(20, block.height * 0.4), 0.001, 2000, 3)
        self.u_input.setObjectName("passageU")
        self.v_input.setObjectName("passageV")
        self.diameter_input.setObjectName("passageDiameter")
        self.depth_input.setObjectName("passageDepth")
        self.u_label, self.v_label = QLabel(), QLabel()
        form.addRow("Name", self.name_input)
        form.addRow("Entry face", self.face_input)
        form.addRow(self.u_label, self.u_input)
        form.addRow(self.v_label, self.v_input)
        form.addRow("Diameter (mm)", self.diameter_input)
        form.addRow("Depth (mm)", self.depth_input)
        self.through_input = QCheckBox("Drill through the opposite face")
        self.through_input.setObjectName("passageThrough")
        form.addRow(self.through_input)
        left.addWidget(self.form_widget)
        self.depth_hint = label("", "muted")
        self.depth_hint.setWordWrap(True)
        left.addWidget(self.depth_hint)
        self.pick_button = QPushButton("Pick location on block")
        self.pick_button.setObjectName("pickPassageLocation")
        self.pick_button.setAutoDefault(False)
        self.pick_button.clicked.connect(self.toggle_pick)
        left.addWidget(self.pick_button)
        self.check_button = QPushButton("Check intersections")
        self.check_button.setObjectName("checkPassageIntersections")
        self.check_button.setAutoDefault(False)
        self.check_button.clicked.connect(self.check_intersections)
        left.addWidget(self.check_button)
        self.summary_label = label("Check intersections to review the proposed cut.", "muted")
        self.summary_label.setObjectName("passageSummary")
        self.summary_label.setWordWrap(True)
        left.addWidget(self.summary_label)
        self.contacts_table = QTableWidget(0, 3)
        self.contacts_table.setObjectName("passageContacts")
        self.contacts_table.setHorizontalHeaderLabels(["FEATURE", "RESULT", "GAP (mm)"])
        self.contacts_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.contacts_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.contacts_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.contacts_table.verticalHeader().setVisible(False)
        self.contacts_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.contacts_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.contacts_table.setMinimumHeight(135)
        left.addWidget(self.contacts_table, 1)
        note = label("These are geometric overlaps; verify intended port locations. A touch or tolerance-only contact is not counted as an open passage. Blind depths use a flat end; a drill-point cone is not added.", "muted")
        note.setWordWrap(True)
        left.addWidget(note)
        self.controls_scroll = QScrollArea()
        self.controls_scroll.setObjectName("passageControls")
        self.controls_scroll.setWidgetResizable(True)
        self.controls_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.controls_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.controls_scroll.setMinimumWidth(325)
        self.controls_scroll.setWidget(controls)
        splitter.addWidget(self.controls_scroll)

        display = QWidget()
        right = QVBoxLayout(display)
        right.setContentsMargins(0, 0, 0, 0)
        viewbar = QHBoxLayout()
        viewbar.addWidget(label("PASSAGE PREVIEW", "section"))
        viewbar.addStretch()
        self.view_input = QComboBox()
        self.view_input.setObjectName("passageView")
        self.view_input.addItems(["Isometric", "Top", "Front", "Right", "Back", "Left", "Bottom"])
        viewbar.addWidget(self.view_input)
        self.mode_input = QComboBox()
        self.mode_input.setObjectName("passageDisplayMode")
        self.mode_input.addItems(["X-ray", "Solid"])
        viewbar.addWidget(self.mode_input)
        fit = QPushButton("Fit")
        fit.setAutoDefault(False)
        viewbar.addWidget(fit)
        right.addLayout(viewbar)
        self.viewport = ManifoldViewport()
        self.viewport.setObjectName("passagePreview")
        self.viewport.scene_label = "Passage outline / millimeters"
        self.viewport.set_model(self.base_result, block)
        self.viewport.set_render_mode("X-ray")
        right.addWidget(self.viewport, 1)
        self.pick_hint = label("The green outline previews the proposed passage. Orbit, pan, and zoom to inspect the depth.", "muted")
        self.pick_hint.setWordWrap(True)
        right.addWidget(self.pick_hint)
        splitter.addWidget(display)
        splitter.setSizes([370, 790])
        self.view_input.currentTextChanged.connect(self.viewport.set_view)
        self.mode_input.currentTextChanged.connect(self.viewport.set_render_mode)
        fit.clicked.connect(self.viewport.fit_view)
        self.viewport.placement_changed.connect(self.pick_hint.setText)
        self.viewport.placement_requested.connect(self._picked_location)
        self.viewport.placement_cancelled.connect(self.cancel_pick)
        self.viewport.installEventFilter(self)

        self.error_label = label("")
        self.error_label.setObjectName("passageError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #a53b2c;")
        outer.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = buttons.addButton("Apply passage", QDialogButtonBox.ButtonRole.AcceptRole)
        self.apply_button.setObjectName("primary")
        self.apply_button.setEnabled(False)
        self.apply_button.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.face_input.currentIndexChanged.connect(self.face_changed)
        self.through_input.toggled.connect(self.inputs_changed)
        self.name_input.textChanged.connect(self.inputs_changed)
        for widget in (self.u_input, self.v_input, self.diameter_input, self.depth_input):
            widget.valueChanged.connect(self.inputs_changed)
            widget.lineEdit().textChanged.connect(self.inputs_changed)
        self._syncing = False
        self.face_changed()

    def draft_feature(self):
        return model.Bore(
            self.name_input.text().strip() or "Passage",
            self.face_input.currentData(), numeric_value(self.u_input), numeric_value(self.v_input),
            [model.Step(numeric_value(self.diameter_input), numeric_value(self.depth_input))],
            through=self.through_input.isChecked(), id=self._feature_id,
        )

    def _invalidate_check(self):
        self.analysis = None
        self._checked_signature = None
        self.apply_button.setEnabled(False)
        self.contacts_table.setRowCount(0)
        self.summary_label.setText("Check intersections to review the proposed cut.")

    def face_changed(self, *_):
        if self._syncing:
            return
        face = self.face_input.currentData()
        axes = ("X", "Y") if face in ("TOP", "BOTTOM") else ("X", "Z") if face in ("FRONT", "BACK") else ("Y", "Z")
        self.u_label.setText(axes[0] + " position (mm)")
        self.v_label.setText(axes[1] + " position (mm)")
        self.inputs_changed()

    def inputs_changed(self, *_):
        if self._syncing:
            return
        self._invalidate_check()
        self.error_label.clear()
        feature = self.draft_feature()
        thickness = model.face_dimensions(self.original_project.block, feature.face)[2]
        self.depth_input.setEnabled(not self.through_input.isChecked())
        self.depth_hint.setText(
            f"Available depth: {thickness:g} mm. " +
            (f"Through passage ends at the opposite face ({thickness:g} mm)." if feature.through else "Blind passage has a flat end at the entered depth.")
        )
        preview = PlacementPreview.create(self.original_project.block, feature)
        error = preview.error_at(self.original_project.block, feature.face, feature.u, feature.v)
        self.check_button.setEnabled(not self._picking and not error)
        if not self._picking:
            self.viewport.set_tool_preview(preview, feature.face, feature.u, feature.v)
            self.pick_hint.setText("Green indicates a stock fit; red indicates a placement problem. The outline does not change the design.")
        if error:
            self.error_label.setText(error)

    def toggle_pick(self):
        self.cancel_pick() if self._picking else self.start_pick()

    def start_pick(self):
        self._invalidate_check()
        feature = self.draft_feature()
        self._pick_original = (feature.face, feature.u, feature.v)
        self._picking = True
        self.form_widget.setEnabled(False)
        self.check_button.setEnabled(False)
        self.pick_button.setText("Cancel location pick")
        self.viewport.clear_tool_preview()
        self.viewport.begin_placement(PlacementPreview.create(self.original_project.block, feature))

    def _picked_location(self, face, u, v):
        if not self._picking:
            return
        self._set_location(face, u, v)
        self.cancel_pick(restore=False)

    def _set_location(self, face, u, v):
        self._syncing = True
        self.face_input.setCurrentIndex(self.face_input.findData(face))
        set_number(self.u_input, u)
        set_number(self.v_input, v)
        self._syncing = False

    def cancel_pick(self, restore=True):
        if not self._picking:
            return
        if restore and self._pick_original is not None:
            self._set_location(*self._pick_original)
        self._picking = False
        self._pick_original = None
        self.viewport.end_placement()
        self.form_widget.setEnabled(True)
        self.pick_button.setText("Pick location on block")
        self.face_changed()

    def eventFilter(self, watched, event):
        if watched is self.viewport and self._picking and event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_pick()
            return True
        return super().eventFilter(watched, event)

    def _analyze(self):
        from .passages import analyze_passage
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return analyze_passage(self.original_project, self.draft_feature())
        finally:
            QApplication.restoreOverrideCursor()

    def _populate_contacts(self, contacts):
        self.contacts_table.setRowCount(len(contacts))
        titles = {"intersects": "Overlaps", "touches": "Touch / tolerance", "separate": "Misses"}
        for row, contact in enumerate(contacts):
            values = (contact.feature_name, titles[contact.status], f"{contact.distance_mm:.3f}")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(f"Geometric overlap volume: {contact.common_volume_mm3:.6g} mm³")
                self.contacts_table.setItem(row, column, item)

    def _show_analysis(self, report):
        self.analysis = report
        self._checked_signature = asdict(report.bore)
        self._populate_contacts(report.contacts)
        overlaps, touches = len(report.intersections), len(report.touches)
        self.summary_label.setText(
            f"{overlaps} overlapping feature(s), {touches} at touching tolerance.\n"
            f"Additional material removed: {report.removed_volume_mm3:,.2f} mm³."
        )
        if not overlaps:
            self.summary_label.setText(self.summary_label.text() + "\nNo existing cavity has an open overlap with this passage.")
        self.apply_button.setEnabled(True)

    def check_intersections(self):
        if self._picking:
            self.error_label.setText("Finish choosing the passage location first.")
            return False
        self.error_label.clear()
        try:
            report = self._analyze()
        except Exception as exc:
            self._invalidate_check()
            contacts = getattr(exc, "contacts", ())
            if contacts:
                self._populate_contacts(contacts)
                self.summary_label.setText("The cut could not be applied. Review the geometric contacts below.")
            self.error_label.setText(str(exc))
            return False
        self._show_analysis(report)
        return True

    def accept(self):
        if self._picking or self.analysis is None or self._checked_signature != asdict(self.draft_feature()):
            self.error_label.setText("Check intersections for the current passage before applying it.")
            return
        # Re-run the exact check to reject assets changed after the review.
        try:
            report = self._analyze()
        except Exception as exc:
            self._invalidate_check()
            self.error_label.setText(str(exc))
            return
        self.project, self.feature, self.build_result = report.project, report.bore, report.build_result
        self.analysis = report
        self.viewport.clear_tool_preview()
        super().accept()

    def reject(self):
        self.viewport.end_placement()
        self.viewport.clear_tool_preview()
        super().reject()

    def keyPressEvent(self, event):
        if self._picking and event.key() == Qt.Key.Key_Escape:
            self.cancel_pick()
            event.accept()
            return
        super().keyPressEvent(event)
