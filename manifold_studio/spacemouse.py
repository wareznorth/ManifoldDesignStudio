"""Camera accessors for the official 3Dconnexion Navigation Library SDK."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QPushButton,
    QVBoxLayout,
)

from .spacemouse_sdk import AccessorSpec, NavigationSession, SDK_ATTRIBUTION, SDKError, SDKValue, ValueType

SETTINGS_KEY = "SpaceMouse/sdk-settings-v1"


@dataclass(frozen=True)
class SpaceMouseSettings:
    enabled: bool = True

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ValueError("The navigation setting must be Boolean.")


def load_settings(store=None):
    store = store if store is not None else QSettings("ManifoldStudio", "ManifoldStudio")
    try:
        raw = store.value(SETTINGS_KEY, "")
        if not isinstance(raw, str) or len(raw) > 256:
            return SpaceMouseSettings()
        data = json.loads(raw)
        if not isinstance(data, dict) or data.pop("version", None) != 1:
            return SpaceMouseSettings()
        return SpaceMouseSettings(**data)
    except (ValueError, TypeError, RecursionError):
        return SpaceMouseSettings()


def save_settings(settings, store=None):
    if not isinstance(settings, SpaceMouseSettings):
        raise ValueError("Expected validated navigation settings.")
    store = store if store is not None else QSettings("ManifoldStudio", "ManifoldStudio")
    store.setValue(SETTINGS_KEY, json.dumps(dict(version=1, enabled=settings.enabled)))


def _point(value):
    result = tuple(float(item) for item in value)
    if len(result) != 3 or not all(math.isfinite(item) for item in result):
        raise ValueError("A finite three-dimensional point is required.")
    return result


class SpaceMouseController(QObject):
    """Publish the real camera to 3DxWare; the SDK computes navigation itself."""
    status_changed = Signal(str)
    motion_applied = Signal()

    def __init__(self, viewport, active, parent=None, *, settings=None, session_factory=NavigationSession):
        super().__init__(parent)
        self.viewport, self.active = viewport, active
        self.settings = settings if settings is not None else load_settings()
        self._session_factory = session_factory
        self.session = None
        self.status = "3Dconnexion SDK navigation has not started."
        self._focused = False
        self._motion = False
        self._transaction = 0
        self._pivot = None
        self._pivot_user = False
        self._pivot_visible = False
        self._pivot_scene = None
        self._hit_origin = self._hit_direction = None
        self._hit_aperture = 0.0
        self._hit_selection_only = False
        self._intersector = self._hit_shape = None
        self._focus_timer = QTimer(self)
        self._focus_timer.setInterval(50)
        self._focus_timer.timeout.connect(self.sync_focus)

    def accepts_input(self):
        try:
            return self.settings.enabled and bool(self.active())
        except (RuntimeError, ReferenceError):
            return False

    def _accessors(self):
        t = ValueType
        return [
            AccessorSpec("coordinateSystem", t.MATRIX, self.viewport.sdk_coordinate_system_matrix),
            AccessorSpec("views.front", t.MATRIX, self.viewport.sdk_front_view_matrix),
            AccessorSpec("view.affine", t.MATRIX, self.viewport.sdk_camera_matrix, self._set_camera),
            AccessorSpec("view.extents", t.BOX, self.viewport.sdk_view_extents, self._set_extents),
            AccessorSpec("view.perspective", t.BOOL, lambda: False),
            AccessorSpec("view.rotatable", t.BOOL, lambda: True),
            AccessorSpec("view.target", t.POINT, lambda: None),
            AccessorSpec("model.extents", t.BOX, self.viewport.sdk_model_extents),
            AccessorSpec("model.unitsToMeters", t.DOUBLE, lambda: 0.001),
            AccessorSpec("pivot.position", t.POINT, self._get_pivot, self._set_pivot),
            AccessorSpec("pivot.user", t.BOOL, lambda: self._pivot_user),
            AccessorSpec("pivot.visible", t.BOOL, lambda: self._pivot_visible, self._set_pivot_visible),
            AccessorSpec("selection.empty", t.BOOL, self._selection_empty),
            AccessorSpec("selection.extents", t.BOX, self._selection_extents),
            AccessorSpec("hit.lookfrom", t.POINT, set=self._set_hit_origin),
            AccessorSpec("hit.direction", t.VECTOR, set=self._set_hit_direction),
            AccessorSpec("hit.aperture", t.DOUBLE, set=self._set_hit_aperture),
            AccessorSpec("hit.selectionOnly", t.BOOL, set=self._set_hit_selection_only),
            AccessorSpec("hit.lookat", t.POINT, self._hit_test),
            AccessorSpec("motion", t.BOOL, lambda: self._motion, self._set_motion),
            AccessorSpec("transaction", t.INT, lambda: self._transaction, self._set_transaction),
        ]

    def start(self, hwnd=None):
        # NlCreate owns its message connection; no Raw Input window is registered.
        if self.session is None:
            self.session = self._session_factory("Manifold Design Studio", self._accessors(), options=0)
        result = self.session.open()
        if result:
            try:
                self.session.write("active", SDKValue(ValueType.BOOL, True))
            except SDKError as exc:
                self.session.close()
                self._set_status(f"Could not activate 3Dconnexion navigation: {exc}")
                return False
        self._set_status(self.session.status)
        if result:
            self._focus_timer.start()
            self.sync_focus(force=True)
        return result

    def _set_status(self, text):
        self.status = str(text)
        self.status_changed.emit(self.status)

    def sync_focus(self, force=False):
        desired = self.accepts_input()
        if self.session is not None and self.session.opened and (force or desired != self._focused):
            if self.session.set_focus(desired):
                self._focused = desired
            else:
                self._set_status(self.session.last_error)
        if not desired:
            self._motion = False

    def reset(self):
        self._motion = False
        self._transaction = 0
        if self.session is not None and self.session.opened:
            self.session.set_focus(False)
        self._focused = False

    def set_settings(self, settings):
        if not isinstance(settings, SpaceMouseSettings):
            raise ValueError("Expected validated navigation settings.")
        self.reset()
        self.settings = settings
        self.sync_focus(force=True)

    def _set_camera(self, value):
        if not self.accepts_input():
            return False
        if not self.viewport.set_sdk_camera_matrix(value):
            return False
        self.motion_applied.emit()
        return True

    def _set_extents(self, value):
        if not self.accepts_input():
            return False
        if not self.viewport.set_sdk_view_extents(value):
            return False
        self.motion_applied.emit()
        return True

    def _get_pivot(self):
        self._refresh_pivot_scene()
        if self._pivot is not None:
            return self._pivot
        bounds = self.viewport.sdk_model_extents()
        return tuple((a + b) / 2 for a, b in zip(bounds[:3], bounds[3:]))

    def _set_pivot(self, value):
        self._refresh_pivot_scene()
        self._pivot = _point(value)
        self._update_pivot_marker()

    def _set_pivot_visible(self, value):
        self._refresh_pivot_scene()
        self._pivot_visible = bool(value)
        self._update_pivot_marker()

    def _update_pivot_marker(self):
        self.viewport.set_sdk_pivot(self._get_pivot(), self._pivot_visible)

    def _refresh_pivot_scene(self):
        scene = (id(self.viewport.result), self.viewport.sdk_model_extents())
        if scene != self._pivot_scene:
            self._pivot = None
            self._pivot_user = self._pivot_visible = False
            self._pivot_scene = scene
            self.viewport.set_sdk_pivot((0., 0., 0.), False)

    def _selection_empty(self):
        item = self.viewport.selected_bore
        return item is None or not getattr(item, "enabled", True)

    def _selection_extents(self):
        if self._selection_empty() or self.viewport.block is None:
            return None
        from .model import Bore, effective_steps
        from .placement_preview import target_frame
        feature = self.viewport.selected_bore
        if not isinstance(feature, Bore):
            return None
        steps = effective_steps(self.viewport.block, feature)
        if not steps:
            return None
        radius = max(max(step.diameter, step.end_diameter or step.diameter) for step in steps) / 2
        depth = sum(step.length for step in steps)
        origin, frame = target_frame(self.viewport.block, feature.face, feature.u, feature.v)
        corners = np.array([(x, y, z) for x in (-radius, radius) for y in (-radius, radius)
                            for z in (0, depth)]) @ frame + origin
        return tuple(corners.min(axis=0)) + tuple(corners.max(axis=0))

    def _set_hit_origin(self, value):
        self._hit_origin = _point(value)

    def _set_hit_direction(self, value):
        direction = np.asarray(_point(value))
        length = float(np.linalg.norm(direction))
        if length < 1e-12:
            return False
        self._hit_direction = tuple(direction / length)

    def _set_hit_aperture(self, value):
        if not math.isfinite(value) or value < 0:
            return False
        self._hit_aperture = float(value)

    def _set_hit_selection_only(self, value):
        self._hit_selection_only = bool(value)

    def _hit_test(self):
        result = self.viewport.result
        if (result is None or self._hit_origin is None or self._hit_direction is None
                or self._hit_selection_only):
            return None
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
        from .imported_models import CAD_LOCK
        with CAD_LOCK:
            if self._hit_shape is not result.shape:
                self._intersector = IntCurvesFace_ShapeIntersector()
                self._intersector.Load(result.shape, 1e-6)
                self._hit_shape = result.shape
            ray = gp_Lin(gp_Pnt(*self._hit_origin), gp_Dir(*self._hit_direction))
            self._intersector.Perform(ray, 0.0, 1e12)
            if not self._intersector.IsDone() or not self._intersector.NbPnt():
                return None
            nearest = min(range(1, self._intersector.NbPnt() + 1), key=self._intersector.WParameter)
            point = self._intersector.Pnt(nearest)
            return point.X(), point.Y(), point.Z()

    def _set_motion(self, value):
        self._motion = bool(value) and self.accepts_input()

    def _set_transaction(self, value):
        self._transaction = int(value)

    def close(self):
        self._focus_timer.stop()
        self.reset()
        if self.session is not None:
            if self.session.opened:
                try:
                    self.session.write("active", SDKValue(ValueType.BOOL, False))
                except SDKError:
                    pass  # NlClose also releases the connection if deactivation fails.
            self.session.close()
        self._intersector = self._hit_shape = None


def open_driver_settings():
    """Open the installed vendor control panel without a shell or guessed flags."""
    from PySide6.QtCore import QProcess
    root = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
    program = root / "3Dconnexion/3DxWare/3DxWinCore/3DxSmartUi.exe"
    if not program.is_file():
        return False
    return bool(QProcess.startDetached(str(program), [])[0])


class SpaceMouseSettingsDialog(QDialog):
    def __init__(self, settings, status, parent=None):
        super().__init__(parent)
        self.setWindowTitle("3D mouse — Manifold Design Studio")
        self.setObjectName("spaceMouseSettings")
        self.setMinimumWidth(490)
        layout = QVBoxLayout(self)
        title = QLabel("3Dconnexion navigation")
        title.setObjectName("panelTitle")
        layout.addWidget(title)
        self.status_label = QLabel(str(status))
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.enabled = QCheckBox("Enable 3D mouse navigation")
        self.enabled.setChecked(settings.enabled)
        layout.addWidget(self.enabled)
        note = QLabel("Navigation uses the official 3Dconnexion SDK. Adjust speed, axis directions, "
                      "and navigation modes in 3Dconnexion Settings. Navigation pauses during dialogs "
                      "and when the main window is inactive.")
        note.setWordWrap(True)
        layout.addWidget(note)
        driver = QPushButton("Open 3Dconnexion Settings")
        driver.clicked.connect(self._open_settings)
        layout.addWidget(driver)
        about = QPushButton("About 3Dconnexion SDK")
        about.clicked.connect(lambda: QMessageBox.information(self, "3Dconnexion SDK", SDK_ATTRIBUTION))
        layout.addWidget(about)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _open_settings(self):
        if not open_driver_settings():
            self.status_label.setText("3Dconnexion Settings was not found. Install the current 3DxWare driver.")

    def value(self):
        return SpaceMouseSettings(enabled=self.enabled.isChecked())
