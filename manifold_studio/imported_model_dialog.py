"""Review and place a privately referenced local STEP cavity model."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from . import model
from .gui import label, number, numeric_value, set_number
from .viewport import ManifoldViewport


_AXES = {"+X": (1, 0, 0), "−X": (-1, 0, 0), "+Y": (0, 1, 0), "−Y": (0, -1, 0), "+Z": (0, 0, 1), "−Z": (0, 0, -1)}


class ImportedModelDialog(QDialog):
    def __init__(self, block, parent=None, feature=None, source_path=None, *, suggest_stock_void=False):
        super().__init__(parent)
        self.block, self.original = block, feature
        self.info = None
        self.preview_result = None
        self.feature = self.cavity = None
        self.mouse_placement = False
        self._loading = True
        self._suggest_stock_void = suggest_stock_void
        self.setObjectName("importedModelDialog")
        self.setWindowTitle("Local STEP cavity — Manifold Design Studio")
        self.resize(1280, 940)
        self.setMinimumSize(1050, 760)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 22, 24, 18)
        outer.setSpacing(12)
        outer.addWidget(label("Local STEP cavity", "brand"))
        outer.addWidget(label("Review the supplied solid and its entry datum, then place its original geometry on your manifold.", "muted"))
        file_row = QHBoxLayout()
        self.path_input = QLineEdit()
        self.path_input.setObjectName("importStepPath")
        self.path_input.setReadOnly(True)
        self.path_input.setPlaceholderText("Choose a local .step or .stp file")
        file_row.addWidget(self.path_input, 1)
        browse = QPushButton("Choose STEP file…")
        browse.setObjectName("chooseStepFile")
        browse.clicked.connect(self.choose_file)
        file_row.addWidget(browse)
        outer.addLayout(file_row)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        outer.addWidget(splitter, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(420)
        form_widget = QWidget()
        left = QVBoxLayout(form_widget)
        left.setContentsMargins(0, 0, 14, 0)
        left.setSpacing(12)
        self.info_label = label("Select a local model to inspect its source units and solid geometry.", "muted")
        self.info_label.setWordWrap(True)
        left.addWidget(self.info_label)
        left.addWidget(label("SUPPLIED GEOMETRY", "section"))
        self.kind_input = QComboBox()
        self.kind_input.setObjectName("importSourceKind")
        self.kind_input.addItem("Negative cavity tool — subtract the solid", "cutter")
        self.kind_input.addItem("Stock block with cavity — extract its void", "cavity_block")
        left.addWidget(self.kind_input)
        self.kind_hint = label("", "muted")
        self.kind_hint.setWordWrap(True)
        left.addWidget(self.kind_hint)
        self.warnings_label = label("", "muted")
        self.warnings_label.setWordWrap(True)
        left.addWidget(self.warnings_label)
        left.addWidget(label("SOURCE ENTRY DATUM", "section"))
        frame_form = QFormLayout()
        frame_form.setSpacing(8)
        self.axis_input = QComboBox()
        self.axis_input.setObjectName("importSourceAxis")
        for title, axis in _AXES.items():
            self.axis_input.addItem(title + " inward", axis)
        self.axis_input.addItem("Custom inward vector", None)
        self.axis_input.setCurrentIndex(4)
        frame_form.addRow("Inward bore axis", self.axis_input)
        self.origin_inputs = self._vector_row(frame_form, "Entry X / Y / Z (mm)", (0, 0, 0), "importOrigin", decimals=3)
        left.addLayout(frame_form)
        frame_hint = label("Axis presets start at the center of the corresponding source bound. Refine the entry point to match the actual cavity mouth.", "muted")
        frame_hint.setWordWrap(True)
        left.addWidget(frame_hint)
        self.advanced_button = QPushButton("Advanced source frame and reference stock ▸")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setObjectName("importAdvanced")
        left.addWidget(self.advanced_button)
        self.advanced_panel = QFrame()
        advanced = QVBoxLayout(self.advanced_panel)
        advanced.setContentsMargins(9, 5, 9, 10)
        advanced_form = QFormLayout()
        self.axis_components = self._vector_row(advanced_form, "Inward vector", (0, 0, 1), "importAxis", decimals=6)
        self.u_components = self._vector_row(advanced_form, "Source U vector", (1, 0, 0), "importUVector", decimals=6)
        advanced.addLayout(advanced_form)
        u_hint = label("Source U fixes rotational orientation around the bore axis and must be perpendicular to it.", "muted")
        u_hint.setWordWrap(True)
        advanced.addWidget(u_hint)
        advanced.addWidget(label("REFERENCE STOCK BOX · mm", "section"))
        box_grid = QGridLayout()
        self.box_inputs = []
        for index, title in enumerate(("Min X", "Min Y", "Min Z", "Max X", "Max Y", "Max Z")):
            widget = number(0, -1_000_000, 1_000_000, 3)
            widget.setObjectName("importBox" + title.replace(" ", ""))
            self.box_inputs.append(widget)
            box_grid.addWidget(label(title, "muted"), (index // 3) * 2, index % 3)
            box_grid.addWidget(widget, (index // 3) * 2 + 1, index % 3)
        advanced.addLayout(box_grid)
        self.bounds_button = QPushButton("Use inspected solid bounds")
        self.bounds_button.clicked.connect(self.use_solid_bounds)
        advanced.addWidget(self.bounds_button)
        self.advanced_panel.setVisible(False)
        left.addWidget(self.advanced_panel)
        self.confirm_input = QCheckBox("I reviewed the source entry plane and inward axis")
        self.confirm_input.setObjectName("importFrameConfirmed")
        left.addWidget(self.confirm_input)
        left.addWidget(label("TARGET PLACEMENT", "section"))
        target = QFormLayout()
        target.setSpacing(8)
        self.name_input = QLineEdit()
        self.name_input.setObjectName("importFeatureName")
        self.face_input = QComboBox()
        self.face_input.setObjectName("importPlacementFace")
        for face in model.FACES:
            self.face_input.addItem(face.title(), face)
        self.u_input, self.v_input = number(block.width / 2, 0), number(block.depth / 2, 0)
        self.u_input.setObjectName("importPlacementU")
        self.v_input.setObjectName("importPlacementV")
        self.u_label, self.v_label = QLabel(), QLabel()
        self.rotation_input = number(0, -36000, 36000, 3)
        self.rotation_input.setSuffix("°")
        self.rotation_input.setObjectName("importRotation")
        target.addRow("Feature name", self.name_input)
        target.addRow("Entry face", self.face_input)
        target.addRow(self.u_label, self.u_input)
        target.addRow(self.v_label, self.v_input)
        target.addRow("Rotation about bore axis", self.rotation_input)
        left.addLayout(target)
        self.depth_label = label("", "muted")
        self.depth_label.setWordWrap(True)
        left.addWidget(self.depth_label)
        self.breakthrough_input = QCheckBox("Allow breakthrough at the opposite face")
        self.breakthrough_input.setObjectName("importAllowBreakthrough")
        left.addWidget(self.breakthrough_input)
        left.addStretch()
        scroll.setWidget(form_widget)
        splitter.addWidget(scroll)
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(12, 0, 0, 0)
        preview_layout.setSpacing(8)
        viewbar = QHBoxLayout()
        viewbar.addWidget(label("CUTTER PREVIEW", "section"))
        viewbar.addStretch()
        views = QComboBox()
        views.addItems(["Isometric", "Top", "Front", "Right", "Back", "Left", "Bottom"])
        viewbar.addWidget(views)
        fit = QPushButton("Fit")
        viewbar.addWidget(fit)
        preview_layout.addLayout(viewbar)
        self.viewport = ManifoldViewport()
        self.viewport.setObjectName("importedCavityPreview")
        self.viewport.show_grid = False
        self.viewport.scene_label = "Local source coordinates  /  millimeters"
        self.viewport.empty_text = "Choose a local STEP model"
        preview_layout.addWidget(self.viewport, 1)
        views.currentTextChanged.connect(self.viewport.set_view)
        fit.clicked.connect(self.viewport.fit_view)
        preview_hint = label("Shaded geometry is the cutter that will be removed. Orange marks the entry datum; green points inward. STEP curves and surfaces are used directly.", "muted")
        preview_hint.setWordWrap(True)
        preview_layout.addWidget(preview_hint)
        self.preview_stats = label("", "muted")
        self.preview_stats.setWordWrap(True)
        preview_layout.addWidget(self.preview_stats)
        splitter.addWidget(preview_panel)
        splitter.setSizes([470, 760])
        self.error_label = label("")
        self.error_label.setStyleSheet("color: #b84c35;")
        self.error_label.setWordWrap(True)
        outer.addWidget(self.error_label)
        if feature is None:
            mouse_hint = label("Place with mouse: then click a block face, move the preview, and click to place.", "muted")
            mouse_hint.setWordWrap(True)
            outer.addWidget(mouse_hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.place_button = buttons.addButton("Apply local STEP cavity" if feature else "Place at entered coordinates", QDialogButtonBox.ButtonRole.AcceptRole)
        self.place_button.setEnabled(False)
        self.mouse_button = None
        if feature is None:
            self.place_button.setAutoDefault(False)
            self.mouse_button = buttons.addButton("Place with mouse", QDialogButtonBox.ButtonRole.ActionRole)
            self.mouse_button.setObjectName("primary")
            self.mouse_button.setEnabled(False)
            self.mouse_button.setDefault(True)
            self.mouse_button.clicked.connect(self.accept_with_mouse)
        else:
            self.place_button.setObjectName("primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self.rebuild_preview)
        self.kind_input.currentIndexChanged.connect(self.source_kind_changed)
        self.axis_input.currentIndexChanged.connect(self.axis_preset_changed)
        self.face_input.currentIndexChanged.connect(self.target_face_changed)
        self.advanced_button.toggled.connect(self.advanced_panel.setVisible)
        for widget in self.origin_inputs + self.u_components:
            widget.valueChanged.connect(self.frame_changed)
            widget.lineEdit().textChanged.connect(self.frame_changed)
        for widget in self.axis_components:
            widget.valueChanged.connect(self.axis_vector_changed)
            widget.lineEdit().textChanged.connect(self.axis_vector_changed)
        for widget in self.box_inputs:
            widget.valueChanged.connect(self.reference_box_changed)
            widget.lineEdit().textChanged.connect(self.reference_box_changed)
        self.confirm_input.toggled.connect(self.update_accept_state)
        self.breakthrough_input.toggled.connect(self.update_depth_hint)
        self._loading = False
        self.target_face_changed()
        self.source_kind_changed()
        path = source_path or (feature.source_path if feature else None)
        if path:
            self.load_source(path, preserve_frame=feature is not None)
        if feature:
            self.apply_existing_feature(feature)

    @staticmethod
    def _vector_row(form, title, values, prefix, decimals):
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        inputs = []
        for axis, value in zip("XYZ", values):
            widget = number(value, -1_000_000, 1_000_000, decimals)
            widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            widget.setObjectName(prefix + axis)
            widget.setToolTip(axis + " component in source millimeter coordinates")
            inputs.append(widget)
            row.addWidget(widget)
        form.addRow(title, container)
        return inputs

    @staticmethod
    def _values(widgets):
        return tuple(numeric_value(widget) for widget in widgets)

    def choose_file(self):
        if self.path_input.text():
            start = str(Path(self.path_input.text()).parent)
        else:
            local = Path(__file__).resolve().parents[1] / "user-libraries"
            start = str(local if local.is_dir() else Path.home() / "Documents")
        filename, _ = QFileDialog.getOpenFileName(self, "Choose a local STEP cavity model", start, "STEP models (*.step *.stp)")
        if filename:
            self.load_source(filename)

    def load_source(self, path, preserve_frame=False):
        from . import imported_models
        self.path_input.setText(str(Path(path)))
        self.path_input.setToolTip(str(Path(path)))
        self.confirm_input.setChecked(False)
        self.preview_result = None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            info = imported_models.inspect_step(path)
            self.info = info
            bounds = np.asarray(info.bounds_mm, dtype=float)
            extent = bounds[3:] - bounds[:3]
            self.info_label.setText(f"{info.solid_count} valid solid · STEP units: {', '.join(info.source_units) or 'as read by CAD kernel'}\nSolid bounds: {extent[0]:g} × {extent[1]:g} × {extent[2]:g} mm · Source volume {info.volume_mm3:,.3f} mm³\nFile SHA-256: {info.sha256[:16]}…")
            self.warnings_label.setText("\n".join(str(item) for item in info.warnings))
            self._loading = True
            for widget, value in zip(self.box_inputs, info.bounds_mm):
                set_number(widget, value)
            if not preserve_frame:
                self.name_input.setText(Path(info.path).stem)
                self.kind_input.setCurrentIndex(self.kind_input.findData("cutter"))
                self.axis_input.setCurrentIndex(4)
            self._loading = False
            if not preserve_frame:
                self.axis_preset_changed()
                if self._suggest_stock_void:
                    from .cavity_frames import suggest_stock_cavity_frame
                    suggestion = suggest_stock_cavity_frame(info)
                    if suggestion is not None:
                        self._loading = True
                        self.kind_input.setCurrentIndex(self.kind_input.findData(suggestion.source_kind))
                        index = next((i for i, axis in enumerate(_AXES.values()) if tuple(axis) == tuple(suggestion.source_axis)), 6)
                        self.axis_input.setCurrentIndex(index)
                        for widgets, values in ((self.origin_inputs, suggestion.source_origin), (self.axis_components, suggestion.source_axis), (self.u_components, suggestion.source_u), (self.box_inputs, suggestion.reference_box)):
                            for widget, value in zip(widgets, values):
                                set_number(widget, value)
                        self._loading = False
                        self.warnings_label.setText("\n".join(info.warnings + [suggestion.summary]))
                    else:
                        self.warnings_label.setText("\n".join(info.warnings + ["No unambiguous stock-cavity entry was found. Choose the supplied geometry type and source entry datum manually."]))
            self.source_kind_changed()
            self.error_label.setText("")
        except Exception as exc:
            self.info = None
            self.error_label.setText(str(exc))
        finally:
            self._loading = False
            QApplication.restoreOverrideCursor()
        self.update_accept_state()

    def apply_existing_feature(self, feature):
        self._loading = True
        self.name_input.setText(feature.name)
        self.kind_input.setCurrentIndex(self.kind_input.findData(feature.source_kind))
        self.face_input.setCurrentIndex(self.face_input.findData(feature.face))
        set_number(self.u_input, feature.u)
        set_number(self.v_input, feature.v)
        set_number(self.rotation_input, feature.rotation_degrees)
        for widgets, values in ((self.origin_inputs, feature.source_origin), (self.axis_components, feature.source_axis), (self.u_components, feature.source_u)):
            for widget, value in zip(widgets, values):
                set_number(widget, value)
        if feature.reference_box is not None:
            for widget, value in zip(self.box_inputs, feature.reference_box):
                set_number(widget, value)
        self.axis_input.setCurrentIndex(next((index for index, axis in enumerate(_AXES.values()) if tuple(axis) == tuple(feature.source_axis)), 6))
        self.breakthrough_input.setChecked(feature.allow_breakthrough)
        self._loading = False
        self._update_target_labels()
        self.source_kind_changed()
        self.rebuild_preview()
        self.confirm_input.setChecked(bool(feature.frame_confirmed) and self.info is not None and self.info.sha256 == feature.source_sha256)
        self.update_accept_state()

    def source_kind_changed(self):
        kind = self.kind_input.currentData()
        self.kind_hint.setText("Extract reference stock minus the supplied solid. The reference box must match the rectangular material block in the file; inspect the isolated void in the preview." if kind == "cavity_block" else "Use the supplied solid as the subtraction tool. Set its mouth plane and the direction that points into the cavity.")
        for widget in self.box_inputs:
            widget.setEnabled(kind == "cavity_block")
        self.bounds_button.setEnabled(kind == "cavity_block" and self.info is not None)
        if not self._loading:
            self.confirm_input.setChecked(False)
            if self.info is not None:
                self.rebuild_preview()

    def use_solid_bounds(self):
        if self.info is None:
            return
        self._loading = True
        for widget, value in zip(self.box_inputs, self.info.bounds_mm):
            set_number(widget, value)
        self._loading = False
        self.reference_box_changed()

    def axis_preset_changed(self):
        if self._loading:
            return
        axis = self.axis_input.currentData()
        if axis is None:
            self.advanced_button.setChecked(True)
            self.frame_changed()
            return
        self._loading = True
        for widget, value in zip(self.axis_components, axis):
            set_number(widget, value)
        source_u = (0, 1, 0) if axis[0] else (1, 0, 0)
        for widget, value in zip(self.u_components, source_u):
            set_number(widget, value)
        if self.info is not None:
            bounds = np.asarray(self.info.bounds_mm)
            origin = (bounds[:3] + bounds[3:]) / 2
            index = int(np.argmax(np.abs(axis)))
            origin[index] = bounds[index] if axis[index] > 0 else bounds[index + 3]
            for widget, value in zip(self.origin_inputs, origin):
                set_number(widget, value)
        self._loading = False
        self.frame_changed()

    def axis_vector_changed(self):
        if not self._loading:
            self.axis_input.blockSignals(True)
            self.axis_input.setCurrentIndex(6)
            self.axis_input.blockSignals(False)
            self.frame_changed()

    def frame_changed(self):
        if self._loading:
            return
        self.confirm_input.setChecked(False)
        self.viewport.set_frame_marker(self._values(self.origin_inputs), self._values(self.axis_components), self._values(self.u_components))
        self.update_depth_hint()

    def reference_box_changed(self):
        if not self._loading:
            self.confirm_input.setChecked(False)
            self._preview_timer.start(180)

    def rebuild_preview(self):
        if self.info is None:
            return
        from . import imported_models
        self._preview_timer.stop()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            reference = self._values(self.box_inputs) if self.kind_input.currentData() == "cavity_block" else None
            result = imported_models.preview_cavity(self.info, self.kind_input.currentData(), reference)
            points = np.asarray(result.triangles).reshape(-1, 3)
            minimum, maximum = points.min(axis=0), points.max(axis=0)
            dims = np.maximum(maximum - minimum, 0.001)
            self.preview_result = result
            self.viewport.set_model(result, model.Block(*dims), fit=True, bounds=tuple(minimum) + tuple(maximum))
            self.viewport.set_frame_marker(self._values(self.origin_inputs), self._values(self.axis_components), self._values(self.u_components))
            self.preview_stats.setText(f"Cutter volume: {result.volume:,.3f} mm³ · {len(result.triangles):,} display triangles\nSource geometry is referenced from the chosen local file and is not copied into the application.")
            self.error_label.setText("")
            self.update_depth_hint()
        except Exception as exc:
            self.preview_result = None
            self.error_label.setText(str(exc))
        finally:
            QApplication.restoreOverrideCursor()
        self.update_accept_state()

    def _update_target_labels(self):
        face = self.face_input.currentData()
        axes = ("X", "Y") if face in ("TOP", "BOTTOM") else ("X", "Z") if face in ("FRONT", "BACK") else ("Y", "Z")
        self.u_label.setText(axes[0] + " position (mm)")
        self.v_label.setText(axes[1] + " position (mm)")

    def target_face_changed(self):
        self._update_target_labels()
        if not self._loading:
            width, height, _ = model.face_dimensions(self.block, self.face_input.currentData())
            set_number(self.u_input, width / 2)
            set_number(self.v_input, height / 2)
        self.update_depth_hint()

    def update_depth_hint(self):
        if not hasattr(self, "depth_label"):
            return
        thickness = model.face_dimensions(self.block, self.face_input.currentData())[2]
        text = f"Target stock thickness along this face: {thickness:g} mm."
        too_deep = False
        if self.preview_result is not None:
            axis = np.asarray(self._values(self.axis_components), dtype=float)
            length = np.linalg.norm(axis)
            if length > 1e-12:
                points = np.asarray(self.preview_result.triangles).reshape(-1, 3)
                extent = float(np.max((points - np.asarray(self._values(self.origin_inputs))) @ (axis / length)))
                text += f" Cutter inward extent: {extent:.3f} mm."
                too_deep = extent > thickness + 1e-6 and not self.breakthrough_input.isChecked()
        if too_deep:
            text += " Choose a thicker entry face or enlarge the block; enable exit only when intended."
        self.depth_label.setText(text)
        self.depth_label.setStyleSheet("color: #ad6b35;" if too_deep else "")

    def update_accept_state(self):
        ready = self.info is not None and self.preview_result is not None and self.confirm_input.isChecked()
        self.place_button.setEnabled(ready)
        if self.mouse_button is not None:
            self.mouse_button.setEnabled(ready)

    def accept(self):
        self._accept_placement(mouse=False)

    def accept_with_mouse(self):
        if self.original is None:
            self._accept_placement(mouse=True)

    def _accept_placement(self, *, mouse):
        if not self.info or not self.preview_result or not self.confirm_input.isChecked():
            self.error_label.setText("Review the entry datum and inward axis, then confirm the source frame.")
            return
        from . import imported_models
        try:
            feature = imported_models.make_cavity(self.info, face=self.face_input.currentData(), u=numeric_value(self.u_input), v=numeric_value(self.v_input), name=self.name_input.text().strip() or Path(self.info.path).stem, source_origin=self._values(self.origin_inputs), source_axis=self._values(self.axis_components), source_u=self._values(self.u_components), source_kind=self.kind_input.currentData(), reference_box=self._values(self.box_inputs) if self.kind_input.currentData() == "cavity_block" else None, rotation_degrees=numeric_value(self.rotation_input), allow_breakthrough=self.breakthrough_input.isChecked(), frame_confirmed=True)
            if self.original is not None:
                feature.id, feature.enabled = self.original.id, self.original.enabled
            if mouse:
                # Validate the exact source datum now; the stock face and target
                # position will be selected and checked in the main viewport.
                imported_models.prepare_reviewed_cutter(feature)
            else:
                candidate = model.Project(name="Local STEP placement", block=self.block, imported_cavities=[feature])
                errors = model.validate_project(candidate)
                if errors:
                    self.error_label.setText("\n".join(errors))
                    return
                # Verify the actual target cut before closing, retaining entered data on failure.
                from . import geometry
                geometry.build_model(candidate)
            self.feature = self.cavity = feature
            self.mouse_placement = mouse
            super().accept()
        except Exception as exc:
            self.error_label.setText(str(exc))
