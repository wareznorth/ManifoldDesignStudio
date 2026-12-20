"""Mouse placement is a preview until an explicit, valid second click."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import numpy as np
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from manifold_studio import geometry, imported_models, model
from manifold_studio.gui import MainWindow
from manifold_studio.placement_preview import PlacementPreview


@pytest.fixture(scope="session")
def placement_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def placement_window(placement_app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *args: warnings.append(str(text)))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(model.Project(name="Original mouse-placement fixture", block=model.Block(100, 80, 60)))
    window.show()
    placement_app.processEvents()
    window.viewport.set_view("Top")
    window.viewport._timer.stop()
    yield window, warnings
    window.cancel_mouse_placement(notify=False)
    window.dirty = False
    window.close()
    window.deleteLater()
    placement_app.processEvents()


def bore_template():
    return model.Bore("Original test cavity", "TOP", 50, 40, [model.Step(10, 15), model.Step(6, 5)])


def screen_point(viewport, world):
    point = viewport._project([world])[0]
    return QPoint(round(float(point[0])), round(float(point[1])))


def move(viewport, point):
    position = QPointF(point)
    event = QMouseEvent(QEvent.Type.MouseMove, position, position, Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def click_world(window, world):
    QTest.mouseClick(window.viewport, Qt.MouseButton.LeftButton,
                     pos=screen_point(window.viewport, world))


def test_face_click_then_mouse_move_then_click_commits_once(placement_window):
    window, warnings = placement_window
    original = copy.deepcopy(window.project)
    template = bore_template()
    assert window.begin_mouse_placement(template)
    assert window.viewport.placement_active
    assert window.viewport.placement_face is None
    click_world(window, (50, 40, 60))
    assert window.viewport.placement_face == "TOP"
    assert window.project == original and not window.dirty
    assert window._pending_placement is not template
    move(window.viewport, screen_point(window.viewport, (65, 30, 60)))
    assert window.project == original
    click_world(window, (65, 30, 60))
    assert len(window.project.bores) == 1
    placed = window.project.bores[0]
    # Mouse positions are device-independent pixels, so allow their mm footprint.
    assert placed.face == "TOP"
    assert placed.u == pytest.approx(65, abs=0.3)
    assert placed.v == pytest.approx(30, abs=0.3)
    assert placed.id == template.id and placed.steps == template.steps
    assert template.u == 50 and template.v == 40
    assert window._pending_placement is None and not window.viewport.placement_active
    assert window.dirty and not warnings
    # The release ending placement must not create another cavity.
    assert window.feature_table.rowCount() == 1


def test_rapid_second_click_double_click_event_places_exactly_once(placement_window):
    window, warnings = placement_window
    assert window.begin_mouse_placement(bore_template())
    point = screen_point(window.viewport, (50, 40, 60))
    QTest.mouseClick(window.viewport, Qt.MouseButton.LeftButton, pos=point)
    assert window.viewport.placement_face == "TOP" and not window.project.bores
    # Qt substitutes this press event when the second click arrives within
    # the platform's double-click interval. Its release still places once.
    position = QPointF(point)
    event = QMouseEvent(QEvent.Type.MouseButtonDblClick, position, position,
                        Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(window.viewport, event)
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=point)
    assert len(window.project.bores) == 1 and window._pending_placement is None
    assert not window.viewport.placement_active and not warnings


def test_pointer_motion_is_only_an_overlay_and_escape_is_transactional(placement_window, monkeypatch):
    window, warnings = placement_window
    original = copy.deepcopy(window.project)
    result = window.result
    assert window.begin_mouse_placement(bore_template())
    click_world(window, (50, 40, 60))
    def unexpected_build(*args, **kwargs):
        pytest.fail("Moving a placement preview must not rebuild the exact CAD solid")
    monkeypatch.setattr(geometry, "build_model", unexpected_build)
    for x in range(20, 80, 2):
        move(window.viewport, screen_point(window.viewport, (x, 35, 60)))
    assert window.result is result and window.viewport.result is result
    assert window.project == original and not window.dirty
    QTest.keyClick(window.viewport, Qt.Key.Key_Escape)
    assert window._pending_placement is None and not window.viewport.placement_active
    assert window.project == original and window.result is result and not window.dirty
    assert not warnings


def test_invalid_edge_drop_can_be_corrected_without_losing_template(placement_window):
    window, _ = placement_window
    assert window.begin_mouse_placement(bore_template())
    click_world(window, (50, 40, 60))
    click_world(window, (2, 2, 60))
    assert window._pending_placement is not None
    assert window.viewport.placement_active and window.viewport.placement_face == "TOP"
    assert not window.project.bores and not window.dirty
    click_world(window, (30, 20, 60))
    assert len(window.project.bores) == 1
    assert window.project.bores[0].u == pytest.approx(30, abs=0.3)
    assert window._pending_placement is None


def test_failed_exact_cut_retains_preview_and_original_project(placement_window, monkeypatch):
    window, _ = placement_window
    original = copy.deepcopy(window.project)
    result = window.result
    assert window.begin_mouse_placement(bore_template())
    click_world(window, (50, 40, 60))
    build = geometry.build_model
    monkeypatch.setattr(geometry, "build_model", lambda *args, **kwargs: (_ for _ in ()).throw(geometry.GeometryError("Simulated failed exact cut")))
    click_world(window, (40, 30, 60))
    assert window.project == original and window.result is result and not window.dirty
    assert window._pending_placement is not None and window.viewport.placement_active
    monkeypatch.setattr(geometry, "build_model", build)
    click_world(window, (45, 35, 60))
    assert len(window.project.bores) == 1 and window._pending_placement is None


def test_section_selection_uses_full_stock_then_restores_inspection_mode(placement_window):
    window, _ = placement_window
    window.display_mode.setCurrentText("Section")
    clipped = window.viewport.result
    assert window.viewport.cap_plane is not None and clipped is not window.result
    assert window.begin_mouse_placement(bore_template())
    assert window.viewport.result is window.result and window.viewport.cap_plane is None
    click_world(window, (50, 40, 60))
    assert window.viewport.placement_face == "TOP"
    window.cancel_mouse_placement()
    assert window.display_mode.currentText() == "Section"
    assert window.viewport.result is clipped and window.viewport.cap_plane is not None
    assert not window.project.bores and not window.dirty


def test_section_controls_are_inactive_during_placement_and_enabled_after_cancel(placement_window):
    window, _ = placement_window
    window.display_mode.setCurrentText("Section")
    clipped = window.viewport.result
    assert window.begin_mouse_placement(bore_template())
    assert not window.section_bar.isEnabled() and not window.section_slider.isEnabled()
    assert not window.section_position.isEnabled() and not window.section_axis.isEnabled()
    value = window.section_slider.value()
    QTest.mouseClick(window.section_slider, Qt.MouseButton.LeftButton,
                     pos=QPoint(max(1, window.section_slider.width() - 10), window.section_slider.height() // 2))
    assert window.section_slider.value() == value
    # An already scheduled preview callback must respect the placement mode.
    window._show_section_preview()
    assert window.viewport.result is window.result and window.viewport.section_preview is None
    assert window.viewport.cap_plane is None and not window._section_preview_active
    window.cancel_mouse_placement()
    assert window.section_bar.isEnabled() and window.section_slider.isEnabled()
    assert window.section_position.isEnabled() and window.section_axis.isEnabled()
    assert window.viewport.result is clipped and window.viewport.cap_plane is not None


@pytest.mark.parametrize("dimension", ("width_input", "depth_input", "height_input"))
def test_typing_a_stock_dimension_cancels_preview_before_edit_is_committed(placement_window, dimension):
    window, _ = placement_window
    original = copy.deepcopy(window.project)
    result = window.result
    assert window.begin_mouse_placement(bore_template())
    click_world(window, (50, 40, 60))
    editor = getattr(window, dimension).lineEdit()
    editor.setFocus()
    editor.selectAll()
    QTest.keyClicks(editor, "140")
    # keyboardTracking is disabled: the text edit must cancel immediately,
    # before editingFinished rebuilds or any subsequent viewport click.
    assert window._pending_placement is None and not window.viewport.placement_active
    assert not window.placement_bar.isVisible()
    assert window.project == original and window.result is result and not window.dirty
    assert window._has_pending_block()


def test_changing_committed_stock_spin_value_cancels_pending_placement(placement_window):
    window, _ = placement_window
    assert window.begin_mouse_placement(bore_template())
    window.width_input.setValue(140)
    assert window._pending_placement is None and not window.viewport.placement_active
    assert window.project.block.width == 100 and window._has_pending_block()
    assert not window.project.bores and not window.dirty


@pytest.mark.parametrize("view,face,point,u,v", [
    ("Top", "TOP", (35, 25, 60), 35, 25),
    ("Bottom", "BOTTOM", (35, 25, 0), 35, 25),
    ("Front", "FRONT", (35, 0, 25), 35, 25),
    ("Back", "BACK", (35, 80, 25), 35, 25),
    ("Left", "LEFT", (0, 35, 25), 35, 25),
    ("Right", "RIGHT", (100, 35, 25), 35, 25),
])
def test_six_face_picking_keeps_current_coordinate_convention(placement_window, view, face, point, u, v):
    window, _ = placement_window
    window.viewport.set_view(view)
    assert window.begin_mouse_placement(bore_template())
    click_world(window, point)
    assert window.viewport.placement_face == face
    click_world(window, point)
    placed = window.project.bores[0]
    assert placed.face == face and placed.u == pytest.approx(u, abs=0.3) and placed.v == pytest.approx(v, abs=0.3)


@pytest.fixture
def original_step_template(tmp_path):
    path = tmp_path / "original-independent-cutter.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(4, 20).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    return imported_models.make_cavity(info, "TOP", 50, 40, "Original test STEP", source_origin=(0, 0, 0),
        source_axis=(0, 0, 1), source_u=(1, 0, 0), rotation_degrees=30, frame_confirmed=True)


def test_step_mouse_placement_preserves_reviewed_source_and_rotation(placement_window, original_step_template, monkeypatch):
    window, warnings = placement_window
    template = original_step_template
    assert window.begin_mouse_placement(template)
    click_world(window, (50, 40, 60))
    inspect = imported_models.inspect_step
    monkeypatch.setattr(imported_models, "inspect_step", lambda *args, **kwargs: pytest.fail("Pointer movement reread the STEP source"))
    for x in (30, 40, 50, 60):
        move(window.viewport, screen_point(window.viewport, (x, 30, 60)))
    monkeypatch.setattr(imported_models, "inspect_step", inspect)
    click_world(window, (60, 30, 60))
    assert not window.project.bores and len(window.project.imported_cavities) == 1
    placed = window.project.imported_cavities[0]
    assert placed.source_path == template.source_path and placed.source_sha256 == template.source_sha256
    assert placed.source_origin == template.source_origin and placed.source_axis == template.source_axis
    assert placed.source_u == template.source_u and placed.rotation_degrees == 30 and placed.frame_confirmed
    assert placed.u == pytest.approx(60, abs=0.3) and placed.v == pytest.approx(30, abs=0.3)
    assert window._pending_placement is None and not warnings


def test_changed_step_source_is_rejected_at_final_click(placement_window, original_step_template):
    window, _ = placement_window
    template = original_step_template
    assert window.begin_mouse_placement(template)
    click_world(window, (50, 40, 60))
    from pathlib import Path
    path = Path(template.source_path)
    path.write_bytes(path.read_bytes() + b"\n/* source changed during placement */\n")
    click_world(window, (60, 30, 60))
    assert not window.project.imported_cavities and not window.dirty
    assert window._pending_placement is not None and window.viewport.placement_active


@pytest.fixture
def asymmetric_step_template(tmp_path):
    """A translated rectangular cutter with +Y inward and +Z as source U."""
    path = tmp_path / "original-asymmetric-rotated-cutter.step"
    writer = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    shape = BRepPrimAPI_MakeBox(gp_Pnt(12, -6, 30), 9, 20, 12).Shape()
    assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    return imported_models.make_cavity(info, "TOP", 50, 40, "Original asymmetric STEP", source_origin=(15, -6, 36),
        source_axis=(0, 1, 0), source_u=(0, 0, 1), rotation_degrees=37, frame_confirmed=True)


@pytest.mark.parametrize("face", model.FACES)
def test_preview_of_rotated_asymmetric_step_agrees_with_exact_final_cutter(asymmetric_step_template, face):
    block = model.Block(100, 80, 60)
    template = asymmetric_step_template
    preview = PlacementPreview.create(block, template)
    points = np.concatenate(preview.world_edges(block, face, 35, 30))
    assert np.isfinite(points).all()
    feature = preview.feature_at(face, 35, 30)
    project = model.Project(block=block, imported_cavities=[feature])
    exact = imported_models.placed_shape(project, feature)
    exact_bounds = imported_models.shape_bounds(exact)
    preview_bounds = tuple(points.min(axis=0)) + tuple(points.max(axis=0))
    assert preview_bounds == pytest.approx(exact_bounds, abs=5e-6)
    assert preview.error_at(block, face, 35, 30) == ""
    assert template.face == "TOP" and template.u == 50 and template.v == 40
    # Check the exact solid independently: preview agrees with the mouth and
    # bottom positions even on faces that reverse the positive inward axis.
    entry, inward = geometry.bore_axis(project, feature)
    local_depths = (points - np.asarray(entry)) @ np.asarray(inward)
    assert local_depths.min() == pytest.approx(0, abs=5e-6)
    assert local_depths.max() == pytest.approx(20, abs=5e-6)


def test_quick_fit_checks_reject_edge_and_blind_depth_and_allow_explicit_breakthrough(original_step_template, monkeypatch):
    block = model.Block(100, 80, 60)
    preview = PlacementPreview.create(block, original_step_template)
    def unexpected(*args, **kwargs):
        pytest.fail("Fast fit checks must not reread or solve CAD")
    monkeypatch.setattr(imported_models, "inspect_step", unexpected)
    monkeypatch.setattr(geometry, "build_model", unexpected)
    assert preview.error_at(block, "TOP", 50, 40) == ""
    assert "side face" in preview.error_at(block, "TOP", 2, 40).lower()
    thin = model.Block(100, 80, 10)
    assert "depth" in preview.error_at(thin, "TOP", 50, 40).lower()
    preview.feature.allow_breakthrough = True
    assert preview.error_at(thin, "TOP", 50, 40) == ""
    bore_preview = PlacementPreview.create(block, bore_template())
    assert bore_preview.error_at(block, "TOP", 30, 30) == ""
    assert "inside" in bore_preview.error_at(block, "TOP", 5, 30).lower()
    assert "opposite face" in bore_preview.error_at(thin, "TOP", 30, 30).lower()
