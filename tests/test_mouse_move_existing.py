"""Dragging an existing opening moves one committed feature transactionally."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from manifold_studio import geometry, imported_models, model
from manifold_studio.gui import MainWindow


@pytest.fixture(scope="session")
def move_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def original_project():
    return model.Project(name="Original direct-drag fixture", block=model.Block(100, 80, 60), bores=[
        model.Bore("First original cavity", "TOP", 30, 30, [model.Step(12, 10), model.Step(8, 10)],
                   library_source={"name": "Original independent profile", "record": [12, 10, 8, 10]}),
        model.Bore("Second original cavity", "TOP", 70, 50, [model.Step(10, 12)]),
    ])


@pytest.fixture
def move_window(move_app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *args: warnings.append(str(text)))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(original_project())
    window.show()
    move_app.processEvents()
    window.viewport.set_view("Top")
    window.viewport._timer.stop()
    yield window, warnings
    window.cancel_mouse_placement(notify=False)
    window.dirty = False
    window.close()
    window.deleteLater()
    move_app.processEvents()


def point_for(viewport, world):
    point = viewport._project([world])[0]
    return QPoint(round(float(point[0])), round(float(point[1])))


def pointer_move(viewport, point, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
    position = QPointF(point)
    event = QMouseEvent(QEvent.Type.MouseMove, position, position, Qt.MouseButton.NoButton, button, modifiers)
    QApplication.sendEvent(viewport, event)


def drag(window, start, end, button=Qt.MouseButton.LeftButton, modifiers=Qt.KeyboardModifier.NoModifier):
    viewport = window.viewport
    QTest.mousePress(viewport, button, modifiers, pos=start)
    pointer_move(viewport, end, button, modifiers)
    QTest.mouseRelease(viewport, button, modifiers, pos=end)


def camera(viewport):
    return (viewport.yaw, viewport.elevation, tuple(viewport.pan))


def test_click_selects_an_existing_cavity_without_moving_or_rebuilding(move_window, monkeypatch):
    window, warnings = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    original_camera = camera(window.viewport)
    monkeypatch.setattr(geometry, "build_model", lambda *args, **kwargs: pytest.fail("Click-only selection rebuilt CAD"))
    point = point_for(window.viewport, (70, 50, 60))
    QTest.mouseClick(window.viewport, Qt.MouseButton.LeftButton, pos=point)
    assert window.selected_feature().id == before.bores[1].id
    assert window.project == before and window.result is result and not window.dirty
    assert window._pending_placement is None and not window.viewport.placement_active
    assert camera(window.viewport) == original_camera and not warnings


def test_rapid_selection_then_double_click_press_can_drag_the_same_existing_feature(move_window):
    window, warnings = move_window
    original_id = window.project.bores[0].id
    # A previous zoom/pan makes an unintended fit-view operation observable.
    window.viewport.zoom = 1.3
    window.viewport.pan[:] = (12, -8)
    start = point_for(window.viewport, (30, 30, 60))
    end = point_for(window.viewport, (50, 40, 60))
    QTest.mouseClick(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    original_camera = camera(window.viewport)
    original_zoom = window.viewport.zoom
    position = QPointF(start)
    event = QMouseEvent(QEvent.Type.MouseButtonDblClick, position, position,
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window.viewport, event)
    pointer_move(window.viewport, end)
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=end)
    assert len(window.project.bores) == 2 and window.project.bores[0].id == original_id
    assert window.project.bores[0].u == pytest.approx(50, abs=0.3)
    assert window.project.bores[0].v == pytest.approx(40, abs=0.3)
    assert camera(window.viewport) == original_camera and window.viewport.zoom == original_zoom
    assert window._pending_move_id is None and window._pending_placement is None and not warnings


def test_existing_drag_updates_preview_then_replaces_same_feature_on_release(move_window, monkeypatch):
    window, warnings = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    calls = []
    build = geometry.build_model
    def record_build(project):
        calls.append(copy.deepcopy(project))
        return build(project)
    monkeypatch.setattr(geometry, "build_model", record_build)
    start = point_for(window.viewport, (30, 30, 60))
    end = point_for(window.viewport, (45, 40, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    pointer_move(window.viewport, end)
    assert window.viewport.placement_active and window._pending_move_id == before.bores[0].id
    assert window.project == before and window.result is result and not window.dirty and calls == []
    for x in (46, 47, 48, 49, 50):
        pointer_move(window.viewport, point_for(window.viewport, (x, 40, 60)))
    assert calls == [] and window.project == before
    end = point_for(window.viewport, (50, 40, 60))
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=end)
    assert len(calls) == 1 and len(window.project.bores) == 2
    placed = window.project.bores[0]
    assert placed.id == before.bores[0].id and placed.name == before.bores[0].name
    assert placed.steps == before.bores[0].steps and placed.library_source == before.bores[0].library_source
    assert placed.face == "TOP" and placed.u == pytest.approx(50, abs=0.3) and placed.v == pytest.approx(40, abs=0.3)
    assert window.project.bores[1] == before.bores[1]
    assert window._pending_move_id is None and window._pending_placement is None and window.dirty
    assert not warnings


def test_drag_keeps_the_grab_point_offset_instead_of_snapping_the_center_to_mouse(move_window):
    window, _ = move_window
    original_id = window.project.bores[0].id
    # This point lies within the 12 mm mouth but away from its center.
    drag(window, point_for(window.viewport, (32, 31, 60)), point_for(window.viewport, (52, 41, 60)))
    placed = window.project.bores[0]
    assert placed.id == original_id
    assert placed.u == pytest.approx(50, abs=0.4) and placed.v == pytest.approx(40, abs=0.4)
    assert window._pending_move_id is None


def test_sub_threshold_opening_motion_does_not_orbit_or_move(move_window):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    original_camera = camera(window.viewport)
    start = point_for(window.viewport, (70, 50, 60))
    drag(window, start, start + QPoint(3, 0))
    assert camera(window.viewport) == original_camera
    assert window.project == before and not window.dirty and window._pending_placement is None
    assert window.selected_feature().id == before.bores[1].id


def test_empty_space_drag_still_orbits(move_window):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    original_camera = camera(window.viewport)
    drag(window, QPoint(35, 85), QPoint(75, 105))
    assert window.viewport.yaw != original_camera[0]
    assert window.project == before and not window.dirty and window._pending_placement is None


@pytest.mark.parametrize("button,modifiers,changes", [
    (Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, "pan"),
    (Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier, "orbit"),
])
def test_camera_gestures_over_an_opening_do_not_move_it(move_window, button, modifiers, changes):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    original_camera = camera(window.viewport)
    start = point_for(window.viewport, (30, 30, 60))
    drag(window, start, start + QPoint(35, 20), button, modifiers)
    if changes == "pan":
        assert tuple(window.viewport.pan) != original_camera[2]
        assert window.viewport.yaw == original_camera[0]
    else:
        assert window.viewport.yaw != original_camera[0]
        assert tuple(window.viewport.pan) == original_camera[2]
    assert window.project == before and not window.dirty and window._pending_placement is None


def test_suppressed_cavity_is_not_picked_for_dragging(move_window):
    window, _ = move_window
    proposed = copy.deepcopy(window.project)
    proposed.bores[0].enabled = False
    assert window.set_project(proposed)
    window.viewport.set_view("Top")
    before = copy.deepcopy(window.project)
    original_camera = camera(window.viewport)
    start = point_for(window.viewport, (30, 30, 60))
    drag(window, start, start + QPoint(40, 15))
    assert window.project == before and window._pending_placement is None and not window.dirty
    assert window.viewport.yaw != original_camera[0]


def test_invalid_existing_drop_preserves_original_and_never_duplicates(move_window):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    drag(window, point_for(window.viewport, (30, 30, 60)), point_for(window.viewport, (2, 2, 60)))
    assert window.project == before and window.result is result and not window.dirty
    assert len(window.project.bores) == 2
    assert window._pending_placement is None and window._pending_move_id is None
    assert not window.viewport.placement_active


def test_failed_exact_move_build_rolls_back_and_clears_drag_state(move_window, monkeypatch):
    window, warnings = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    monkeypatch.setattr(geometry, "build_model", lambda *args, **kwargs: (_ for _ in ()).throw(geometry.GeometryError("Original simulated exact cut failure")))
    drag(window, point_for(window.viewport, (30, 30, 60)), point_for(window.viewport, (50, 40, 60)))
    assert window.project == before and window.result is result and not window.dirty
    assert window._pending_placement is None and window._pending_move_id is None
    assert not window.viewport.placement_active
    assert any("simulated exact cut failure" in message for message in warnings)


def test_escape_rolls_back_drag_and_subsequent_mouse_release_cannot_place(move_window):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    start = point_for(window.viewport, (30, 30, 60))
    end = point_for(window.viewport, (50, 40, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    pointer_move(window.viewport, end)
    assert window.viewport.placement_active
    QTest.keyClick(window.viewport, Qt.Key.Key_Escape)
    assert window._pending_move_id is None and window._pending_placement is None
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=end)
    assert window.project == before and window.result is result and not window.dirty
    assert not window.viewport.placement_active


def test_escape_cancels_an_armed_opening_before_drag_threshold(move_window):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    start = point_for(window.viewport, (30, 30, 60))
    end = point_for(window.viewport, (50, 40, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.keyClick(window.viewport, Qt.Key.Key_Escape)
    pointer_move(window.viewport, end)
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=end)
    assert window.project == before and not window.dirty
    assert window._pending_placement is None and window._pending_move_id is None
    assert not window.viewport.placement_active


def test_backspace_cannot_unlock_the_face_of_an_existing_direct_drag(move_window):
    window, _ = move_window
    start = point_for(window.viewport, (30, 30, 60))
    end = point_for(window.viewport, (50, 40, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    pointer_move(window.viewport, end)
    assert window.viewport.placement_face == "TOP"
    QTest.keyClick(window.viewport, Qt.Key.Key_Backspace)
    assert window.viewport.placement_face == "TOP"
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=end)
    assert window.project.bores[0].face == "TOP"
    assert window.project.bores[0].u == pytest.approx(50, abs=0.3)


def test_dragging_back_to_original_location_does_not_rebuild_or_dirty(move_window, monkeypatch):
    window, _ = move_window
    before = copy.deepcopy(window.project)
    result = window.result
    monkeypatch.setattr(geometry, "build_model", lambda *args, **kwargs: pytest.fail("An unchanged placement rebuilt CAD"))
    start = point_for(window.viewport, (30, 30, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    pointer_move(window.viewport, point_for(window.viewport, (50, 40, 60)))
    assert window.viewport.placement_active
    pointer_move(window.viewport, start)
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    assert window.project == before and window.result is result and not window.dirty
    assert window._pending_placement is None and window._pending_move_id is None


def face_point(block, face, u, v):
    feature = model.Bore("Coordinate probe", face, u, v, [model.Step(8, 10)])
    return geometry.bore_axis(model.Project(block=block), feature)[0]


@pytest.mark.parametrize("face,view", [("TOP", "Top"), ("BOTTOM", "Bottom"), ("FRONT", "Front"),
                                       ("BACK", "Back"), ("LEFT", "Left"), ("RIGHT", "Right")])
def test_existing_drag_respects_each_face_coordinate_system(move_window, face, view):
    window, _ = move_window
    block = model.Block(100, 80, 60)
    feature = model.Bore("Original face cavity", face, 30, 25, [model.Step(8, 20)])
    assert window.set_project(model.Project(block=block, bores=[feature]))
    window.viewport.set_view(view)
    start = point_for(window.viewport, face_point(block, face, 30, 25))
    end = point_for(window.viewport, face_point(block, face, 50, 35))
    drag(window, start, end)
    assert len(window.project.bores) == 1 and window.project.bores[0].id == feature.id
    placed = window.project.bores[0]
    assert placed.face == face and placed.u == pytest.approx(50, abs=0.3) and placed.v == pytest.approx(35, abs=0.3)


def test_xray_opening_drag_remains_available(move_window):
    window, _ = move_window
    window.display_mode.setCurrentText("X-ray")
    original_id = window.project.bores[0].id
    drag(window, point_for(window.viewport, (30, 30, 60)), point_for(window.viewport, (50, 40, 60)))
    assert window.project.bores[0].id == original_id
    assert window.project.bores[0].u == pytest.approx(50, abs=0.3)
    assert window.display_mode.currentText() == "X-ray"


def test_section_display_does_not_pick_hidden_full_model_openings(move_window):
    window, _ = move_window
    window.display_mode.setCurrentText("Section")
    before = copy.deepcopy(window.project)
    original_camera = camera(window.viewport)
    drag(window, point_for(window.viewport, (30, 30, 60)), point_for(window.viewport, (50, 40, 60)))
    assert window.project == before and not window.dirty
    assert window._pending_placement is None and window._pending_move_id is None
    assert window.viewport.yaw != original_camera[0]
    assert window.display_mode.currentText() == "Section"


@pytest.fixture
def independent_step_feature(tmp_path):
    path = tmp_path / "original-direct-drag-cutter.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(5, 20).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    return imported_models.make_cavity(info, "TOP", 30, 30, "Original independent STEP", source_origin=(0, 0, 0),
        source_axis=(0, 0, 1), source_u=(1, 0, 0), rotation_degrees=37, frame_confirmed=True)


def test_existing_step_drag_preserves_source_and_per_motion_uses_prepared_geometry(move_window, independent_step_feature, monkeypatch):
    window, warnings = move_window
    feature = independent_step_feature
    assert window.set_project(model.Project(block=model.Block(100, 80, 60), imported_cavities=[feature]))
    window.viewport.set_view("Top")
    before = copy.deepcopy(window.project)
    start = point_for(window.viewport, (30, 30, 60))
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=start)
    pointer_move(window.viewport, point_for(window.viewport, (40, 35, 60)))
    assert window.viewport.placement_active and window.project == before
    inspect = imported_models.inspect_step
    build = geometry.build_model
    monkeypatch.setattr(imported_models, "inspect_step", lambda *args, **kwargs: pytest.fail("STEP reread during pointer motion"))
    monkeypatch.setattr(geometry, "build_model", lambda *args, **kwargs: pytest.fail("CAD rebuild during pointer motion"))
    for x in (41, 43, 45, 47, 50):
        pointer_move(window.viewport, point_for(window.viewport, (x, 40, 60)))
    assert window.project == before and not window.dirty
    monkeypatch.setattr(imported_models, "inspect_step", inspect)
    monkeypatch.setattr(geometry, "build_model", build)
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=point_for(window.viewport, (50, 40, 60)))
    assert len(window.project.imported_cavities) == 1 and not window.project.bores
    placed = copy.deepcopy(window.project.imported_cavities[0])
    assert placed.u == pytest.approx(50, abs=0.3) and placed.v == pytest.approx(40, abs=0.3)
    placed.u, placed.v = feature.u, feature.v
    assert placed == feature
    assert window._pending_move_id is None and not warnings
