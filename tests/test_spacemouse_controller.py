"""Official SDK accessors, foreground gating, exact picking, and preferences."""
import copy
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from manifold_studio import geometry, spacemouse
from manifold_studio.model import Block, Bore, Project, Step
from manifold_studio.spacemouse import (
    SETTINGS_KEY, SpaceMouseController, SpaceMouseSettings,
    SpaceMouseSettingsDialog, load_settings, save_settings,
)
from manifold_studio.spacemouse_sdk import SDKValue, ValueType
from manifold_studio.viewport import ManifoldViewport


@pytest.fixture(scope="session")
def input_app():
    return QApplication.instance() or QApplication([])


class FakeSession:
    """Exercise the typed property functions that the installed driver calls."""
    def __init__(self, name, specs, *, options):
        self.name, self.options = name, options
        self.accessors = {spec.name: spec for spec in specs}
        self.opened = False
        self.status = "Official SDK connected"
        self.last_error = "SDK focus unavailable"
        self.focus_calls = []
        self.writes = []
        self.open_count = self.close_count = 0
        self.open_success = self.focus_success = True

    def open(self):
        self.open_count += 1
        self.opened = self.open_success
        return self.opened

    def write(self, name, value):
        self.writes.append((name, value))

    def set_focus(self, value):
        self.focus_calls.append(bool(value))
        return self.focus_success

    def close(self):
        self.close_count += 1
        self.opened = False
        return True

    def get(self, name):
        return self.accessors[name].get()

    def set(self, name, value):
        return self.accessors[name].set(value)


@pytest.fixture
def controller(input_app, monkeypatch):
    view = ManifoldViewport()
    view.resize(640, 480)
    view.block = Block(40, 30, 20)
    monkeypatch.setattr(view, "_queue_render", lambda *args: None)
    active = [True]
    item = SpaceMouseController(view, lambda: active[0], settings=SpaceMouseSettings(),
                                session_factory=FakeSession)
    yield item, view, active
    item.close()
    view._timer.stop()
    view._settle_timer.stop()
    view.close()
    view.deleteLater()


def test_start_publishes_typed_sdk_accessors_and_default_matrix_order(controller):
    item, view, _ = controller
    statuses = []
    item.status_changed.connect(statuses.append)
    assert item.start()
    session = item.session
    assert session.name == "Manifold Design Studio" and session.options == 0
    assert session.focus_calls == [True] and item._focus_timer.isActive()
    assert statuses == [session.status]
    assert ("active", SDKValue(ValueType.BOOL, True)) in session.writes
    assert session.accessors["view.affine"].type == ValueType.MATRIX
    assert session.accessors["view.extents"].type == ValueType.BOX
    assert session.accessors["model.unitsToMeters"].type == ValueType.DOUBLE
    assert session.get("view.affine") == view.sdk_camera_matrix()
    assert session.get("coordinateSystem") == view.sdk_coordinate_system_matrix()
    assert session.get("views.front") == view.sdk_front_view_matrix()
    assert session.get("model.unitsToMeters") == .001
    assert not session.get("view.perspective") and session.get("view.rotatable")
    assert session.get("view.target") is None
    assert session.accessors["hit.lookat"].set is None
    assert session.accessors["hit.lookfrom"].get is None


def test_focus_loss_and_modal_activity_gate_reject_camera_updates(controller):
    item, view, active = controller
    assert item.start()
    session = item.session
    before = view.sdk_camera_matrix()
    moved = list(before)
    moved[12] += 5
    item._set_motion(True)
    assert item._motion
    active[0] = False
    item.sync_focus()
    assert session.focus_calls == [True, False] and not item._motion
    assert session.set("view.affine", moved) is False
    assert session.set("view.extents", view.sdk_view_extents()) is False
    assert view.sdk_camera_matrix() == before
    item.sync_focus()
    assert session.focus_calls == [True, False]
    active[0] = True
    item.sync_focus()
    assert session.focus_calls == [True, False, True]


def test_disable_reset_and_close_release_sdk_focus(controller):
    item, _, _ = controller
    assert item.start()
    session = item.session
    session.set("motion", True)
    session.set("transaction", 7)
    item.set_settings(SpaceMouseSettings(enabled=False))
    assert not item.accepts_input() and not item._motion and item._transaction == 0
    assert session.focus_calls[-2:] == [False, False]
    assert not session.set("view.affine", session.get("view.affine"))
    item.set_settings(SpaceMouseSettings(enabled=True))
    assert item.accepts_input() and session.focus_calls[-1] is True
    item.close()
    assert session.focus_calls[-1] is False and session.close_count == 1
    assert ("active", SDKValue(ValueType.BOOL, False)) in session.writes
    assert not item._focus_timer.isActive()


def test_sdk_connection_and_focus_failure_are_visible(controller):
    item, _, _ = controller
    session = FakeSession("fixture", item._accessors(), options=0)
    session.open_success = False
    session.status = "Install the 3DxWare Navigation Library"
    item._session_factory = lambda *args, **kwargs: session
    assert not item.start()
    assert item.status == session.status and not item._focus_timer.isActive()
    session.open_success = True
    session.focus_success = False
    assert item.start()
    assert item.status == session.last_error and not item._focused


def test_camera_writes_emit_motion_without_modifying_design_or_exact_geometry(controller):
    item, view, _ = controller
    project = Project(block=view.block, bores=[Bore("Port", "TOP", 20, 15, [Step(8, 6)])])
    original = copy.deepcopy(project)
    result = geometry.build_model(project)
    view.result = result
    triangles = result.triangles.copy()
    cache = object()
    view._mesh_cache = cache
    signals = []
    item.motion_applied.connect(lambda: signals.append(True))
    assert item.start()
    pose = list(item.session.get("view.affine"))
    pose[12] += 5
    assert item.session.set("view.affine", pose)
    box = item.session.get("view.extents")
    expanded = tuple(value * 1.2 if i in (0, 1, 3, 4) else value for i, value in enumerate(box))
    assert item.session.set("view.extents", expanded)
    assert signals == [True, True] and project == original
    assert view.result is result and view._mesh_cache is cache
    np.testing.assert_array_equal(result.triangles, triangles)
    view._direct_drag = True
    assert not item.session.set("view.affine", pose)
    assert not item.session.set("view.extents", expanded)
    assert signals == [True, True]


def test_pivot_defaults_to_model_bounds_and_sdk_pivot_stays_session_local(controller):
    item, view, _ = controller
    view.source_bounds = (-10, -20, 5, 50, 40, 35)
    assert item._get_pivot() == (20, 10, 20)
    assert item.start()
    item.session.set("pivot.position", (2, 3, 4))
    item.session.set("pivot.visible", True)
    assert item.session.get("pivot.position") == (2, 3, 4)
    assert item.session.get("pivot.visible") is True
    assert item.session.get("pivot.user") is False
    assert view.source_bounds == (-10, -20, 5, 50, 40, 35)
    with pytest.raises(ValueError):
        item.session.set("pivot.position", (1, 2, float("nan")))
    assert item.session.get("pivot.position") == (2, 3, 4)


@pytest.mark.parametrize("change", ["result", "bounds"])
def test_replacing_scene_resets_sdk_pivot_and_hides_previous_scene_marker(controller, change):
    item, view, _ = controller
    assert item.start()
    item.session.set("pivot.position", (2, 3, 4))
    item.session.set("pivot.visible", True)
    assert item.session.get("pivot.position") == (2, 3, 4)
    assert item.session.get("pivot.visible") is True
    assert view._sdk_pivot_point == (2, 3, 4) and view._sdk_pivot_visible

    if change == "result":
        view.result = object()  # A new exact result can have the same stock bounds.
        expected_center = (20, 15, 10)
    else:
        view.source_bounds = (-10, -20, 5, 50, 40, 35)
        expected_center = (20, 10, 20)

    assert item.session.get("pivot.position") == expected_center
    assert item.session.get("pivot.visible") is False
    assert item.session.get("pivot.user") is False
    assert not view._sdk_pivot_visible


@pytest.mark.parametrize("face,expected", [
    ("TOP", (4, 9, 13, 16, 21, 20)),
    ("BOTTOM", (4, 9, 0, 16, 21, 7)),
    ("FRONT", (4, 0, 9, 16, 7, 21)),
    ("BACK", (4, 23, 9, 16, 30, 21)),
    ("LEFT", (0, 4, 9, 7, 16, 21)),
    ("RIGHT", (33, 4, 9, 40, 16, 21)),
])
def test_selected_cavity_extents_use_face_frame_depth_and_taper_radius(controller, face, expected):
    item, view, _ = controller
    view.selected_bore = Bore("Tapered", face, 10, 15, [Step(8, 3, 12), Step(6, 4)])
    assert not item._selection_empty()
    assert item._selection_extents() == expected
    view.selected_bore.enabled = False
    assert item._selection_empty() and item._selection_extents() is None
    view.selected_bore = None
    assert item._selection_empty() and item._selection_extents() is None


def test_through_selection_depth_resolves_to_stock_thickness(controller):
    item, view, _ = controller
    view.selected_bore = Bore("Through", "TOP", 20, 15, [Step(6, 1)], through=True)
    assert item._selection_extents() == (17, 12, 0, 23, 18, 20)


@pytest.fixture
def picking_controller(controller):
    item, view, _ = controller
    project = Project(block=view.block, bores=[
        Bore("Blind", "TOP", 15, 15, [Step(8, 6)]),
        Bore("Through", "TOP", 30, 15, [Step(6, 1)], through=True),
    ])
    view.result = geometry.build_model(project)
    assert item.start()
    item.session.set("hit.direction", (0, 0, -3))
    return item, view, project


@pytest.mark.parametrize("origin,expected", [
    ((5, 5, 30), (5, 5, 20)), ((15, 15, 30), (15, 15, 14)),
    ((30, 15, 30), None), ((50, 15, 30), None),
])
def test_exact_ray_distinguishes_stock_blind_floor_through_hole_and_miss(picking_controller, origin, expected):
    item, _, project = picking_controller
    before = copy.deepcopy(project)
    item.session.set("hit.lookfrom", origin)
    result = item.session.get("hit.lookat")
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)
    assert project == before


def test_ray_uses_nearest_forward_surface_and_invalid_direction_is_transactional(picking_controller):
    item, _, _ = picking_controller
    item.session.set("hit.lookfrom", (15, 15, -10))
    item.session.set("hit.direction", (0, 0, 10))
    assert item.session.get("hit.lookat") == pytest.approx((15, 15, 0))
    assert item.session.set("hit.direction", (0, 0, 0)) is False
    assert item._hit_direction == (0, 0, 1)
    item.session.set("hit.lookfrom", (15, 15, 30))
    assert item.session.get("hit.lookat") is None


def test_hit_selection_gate_aperture_and_replaced_shape_do_not_reuse_old_geometry(picking_controller):
    item, view, _ = picking_controller
    item.session.set("hit.lookfrom", (30, 15, 30))
    item.session.set("hit.aperture", 100.0)
    assert item.session.get("hit.lookat") is None
    old_intersector = item._intersector
    view.result = geometry.build_model(Project(block=view.block))
    assert item.session.get("hit.lookat") == pytest.approx((30, 15, 20))
    assert item._intersector is not old_intersector
    item.session.set("hit.selectionOnly", True)
    assert item.session.get("hit.lookat") is None
    item.session.set("hit.selectionOnly", False)
    assert item.session.set("hit.aperture", -1) is False
    assert item.session.set("hit.aperture", float("nan")) is False
    assert item._hit_aperture == 100
    view.result = None
    assert item.session.get("hit.lookat") is None


@pytest.fixture
def sdk_window(input_app, monkeypatch):
    from manifold_studio.gui import MainWindow
    monkeypatch.setattr(spacemouse, "load_settings", lambda: SpaceMouseSettings())
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(Project(name="SDK preservation", block=Block(40, 30, 20)))
    window._spacemouse._session_factory = FakeSession
    monkeypatch.setattr(window.viewport, "_queue_render", lambda *args: None)
    yield window
    window.dirty = False
    window.close()
    window.deleteLater()
    input_app.processEvents()


def test_main_window_modal_inactive_and_feature_drag_gates_sdk(sdk_window, input_app):
    window = sdk_window
    window.show()
    window.activateWindow()
    input_app.processEvents()
    assert window._spacemouse_is_active()
    assert window._spacemouse.start()
    dialog = QDialog(window)
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    dialog.show()
    input_app.processEvents()
    assert QApplication.activeModalWidget() is dialog
    assert not window._spacemouse_is_active()
    window._spacemouse.sync_focus()
    assert window._spacemouse.session.focus_calls[-1] is False
    dialog.close()
    window.activateWindow()
    input_app.processEvents()
    assert window._spacemouse_is_active()
    window.viewport._feature_press = object()
    assert not window._spacemouse_is_active()
    window.viewport._feature_press = None
    window.hide()
    assert not window._spacemouse_is_active()
    dialog.deleteLater()


def test_main_window_navigation_preserves_dirty_state_history_and_project(sdk_window):
    window = sdk_window
    controller = window._spacemouse
    controller.active = lambda: True
    assert controller.start()
    before = copy.deepcopy(window.project)
    result = window.result
    history = window._history.state_count
    dirty = window.dirty, window._history.dirty
    pose = list(controller.session.get("view.affine"))
    pose[12] += 3
    assert controller.session.set("view.affine", pose)
    assert controller.session.set("view.extents", controller.session.get("view.extents"))
    assert window.project == before and window.result is result
    assert window._history.state_count == history
    assert (window.dirty, window._history.dirty) == dirty


def test_settings_roundtrip_and_invalid_data_fallback_without_registry_writes(tmp_path):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings = SpaceMouseSettings(enabled=False)
    save_settings(settings, store)
    assert load_settings(store) == settings
    for value in ("not json", "[1]", '{"version":2}', '{"version":1,"enabled":1}',
                  '{"version":1,"enabled":"false"}', '{"version":1,"deadzone":0}',
                  json.dumps({"version": 1, "enabled": None}), "[" * 300):
        store.setValue(SETTINGS_KEY, value)
        assert load_settings(store) == SpaceMouseSettings()
    for value in (None, {}, 0):
        with pytest.raises(ValueError):
            save_settings(value, store)


@pytest.mark.parametrize("value", [None, 0, 1, "true", [], float("nan")])
def test_invalid_settings_are_rejected(value):
    with pytest.raises(ValueError):
        SpaceMouseSettings(enabled=value)


def test_dialog_cancel_preserves_value_and_vendor_credit_is_available(input_app, monkeypatch):
    settings = SpaceMouseSettings()
    dialog = SpaceMouseSettingsDialog(settings, "<b>Literal SDK status</b>")
    assert dialog.status_label.textFormat() == Qt.TextFormat.PlainText
    dialog.enabled.setChecked(False)
    assert dialog.value() == SpaceMouseSettings(enabled=False)
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected and settings.enabled
    monkeypatch.setattr(spacemouse, "open_driver_settings", lambda: False)
    dialog._open_settings()
    assert "Install" in dialog.status_label.text()
    notices = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: notices.append(args[2]))
    next(button for button in dialog.findChildren(QPushButton) if button.text() == "About 3Dconnexion SDK").click()
    assert notices == [spacemouse.SDK_ATTRIBUTION]
    dialog.deleteLater()
