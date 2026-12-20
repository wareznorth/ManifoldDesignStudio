"""Move an existing feature while preserving its source geometry and identity."""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from . import geometry, model
from .gui import label, number, numeric_value, set_number


class PlacementDialog(QDialog):
    def __init__(self, project, feature_id, parent=None):
        super().__init__(parent)
        self.setObjectName("placementDialog")
        self.setWindowTitle("Move feature — Manifold Design Studio")
        self.setMinimumWidth(440)
        self.original_project = project
        self.original = next(feature for feature in project.bores + project.imported_cavities if feature.id == feature_id)
        self.project = self.feature = self.build_result = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(23, 22, 23, 20)
        outer.setSpacing(13)
        outer.addWidget(label("Move " + self.original.name, "panelTitle"))
        hint = label("Set the entry face and position. The cavity profile and source alignment stay with this feature.", "muted")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        form = QFormLayout()
        self.face_input = QComboBox()
        self.face_input.setObjectName("moveFace")
        for face in model.FACES:
            self.face_input.addItem(face.title(), face)
        self.face_input.setCurrentIndex(self.face_input.findData(self.original.face))
        self.u_input = number(self.original.u, 0, 2000, 3)
        self.v_input = number(self.original.v, 0, 2000, 3)
        self.u_input.setObjectName("moveU")
        self.v_input.setObjectName("moveV")
        self.u_label, self.v_label = QLabel(), QLabel()
        form.addRow("Entry face", self.face_input)
        form.addRow(self.u_label, self.u_input)
        form.addRow(self.v_label, self.v_input)
        self.rotation_input = number(getattr(self.original, "rotation_degrees", 0), -36000, 36000, 3)
        self.rotation_input.setObjectName("moveRotation")
        self.rotation_input.setSuffix("°")
        if isinstance(self.original, model.ImportedCavity):
            form.addRow("Rotation about bore axis", self.rotation_input)
        else:
            self.rotation_input.hide()
        outer.addLayout(form)
        outer.addWidget(label("NUDGE POSITION", "section"))
        nudges = QGridLayout()
        self.step_input = number(1, 0.001, 1000, 3)
        self.step_input.setObjectName("moveStep")
        self.step_input.setSuffix(" mm")
        nudges.addWidget(label("Step", "muted"), 0, 0)
        nudges.addWidget(self.step_input, 0, 1)
        self.nudge_buttons = {}
        for column, (key, du, dv) in enumerate((("minusU", -1, 0), ("plusU", 1, 0), ("minusV", 0, -1), ("plusV", 0, 1))):
            button = QPushButton()
            button.setObjectName("move" + key[0].upper() + key[1:])
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, du=du, dv=dv: self.nudge(du, dv))
            nudges.addWidget(button, 1, column)
            self.nudge_buttons[key] = button
        outer.addLayout(nudges)
        self.error_label = label("")
        self.error_label.setObjectName("moveError")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #a53b2c;")
        outer.addWidget(self.error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply move")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self.face_input.currentIndexChanged.connect(self.update_axes)
        self.update_axes()

    def update_axes(self, *_):
        face = self.face_input.currentData()
        axes = ("X", "Y") if face in ("TOP", "BOTTOM") else ("X", "Z") if face in ("FRONT", "BACK") else ("Y", "Z")
        self.u_label.setText(axes[0] + " position (mm)")
        self.v_label.setText(axes[1] + " position (mm)")
        for key, text in (("minusU", "−" + axes[0]), ("plusU", "+" + axes[0]), ("minusV", "−" + axes[1]), ("plusV", "+" + axes[1])):
            self.nudge_buttons[key].setText(text)
        self.error_label.clear()

    def nudge(self, du, dv):
        step = numeric_value(self.step_input)
        for widget, delta in ((self.u_input, du * step), (self.v_input, dv * step)):
            value = min(widget.maximum(), max(widget.minimum(), numeric_value(widget) + delta))
            set_number(widget, value)

    def accept(self):
        candidate = copy.deepcopy(self.original_project)
        feature = next(item for item in candidate.bores + candidate.imported_cavities if item.id == self.original.id)
        feature.face = self.face_input.currentData()
        feature.u, feature.v = numeric_value(self.u_input), numeric_value(self.v_input)
        if isinstance(feature, model.ImportedCavity):
            feature.rotation_degrees = numeric_value(self.rotation_input)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = geometry.build_model(candidate)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.project, self.feature, self.build_result = candidate, feature, result
        super().accept()
