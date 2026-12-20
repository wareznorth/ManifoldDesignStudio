"""Selected cavity keyboard movement uses the same exact edit transaction."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from manifold_studio import geometry, imported_models, model
from manifold_studio.gui import MainWindow, numeric_value, set_number


@pytest.fixture(scope="session")
def nudge_app():
    return QApplication.instance() or QApplication([])


def design(face="TOP"):
    return model.Project(name="Original keyboard fixture", block=model.Block(100, 80, 60), bores=[
        model.Bore("Selected original cavity", face, 30, 25, [model.Step(10, 12), model.Step(6, 8)],
                   library_source={"record": {"manufacturer": "Original fixture", "steps": [10, 6]}}),
        model.Bore("Unselected original cavity", "TOP", 70, 55, [model.Step(8, 15)]),
    ])


@pytest.fixture
def nudge_window(nudge_app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[2])))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: warnings.append(str(args[2])))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(design())
    window.show()
    window.activateWindow()
    window.viewport.set_view("Top")
    window.viewport.setFocus()
    nudge_app.processEvents()
    yield window, warnings
    window.cancel_mouse_placement(notify=False)
    window.project_name.setText(window.project.name)
    window.dirty = False
    window.close()
    window.deleteLater()
    nudge_app.processEvents()


@pytest.mark.parametrize("key,modifiers,du,dv", [
    (Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier, 1, 0),
    (Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier, -1, 0),
    (Qt.Key.Key_Up, Qt.KeyboardModifier.NoModifier, 0, 1),
    (Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier, 0, -1),
    (Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier, .1, 0),
    (Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier, 0, 10),
    (Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, 1, 0),
])
def test_viewport_arrows_move_selected_cavity_with_mm_steps(nudge_window, key, modifiers, du, dv):
    window, warnings = nudge_window
    before = copy.deepcopy(window.project)
    selected = before.bores[0]
    camera = window.viewport.sdk_camera_matrix()
    history = window._history.state_count
    QTest.keyClick(window.viewport, key, modifiers)
    moved = window.project.bores[0]
    assert (moved.u, moved.v) == pytest.approx((selected.u + du, selected.v + dv))
    expected = copy.deepcopy(before)
    expected.bores[0].u += du
    expected.bores[0].v += dv
    assert window.project == expected
    assert window.selected_feature().id == selected.id
    assert window._history.state_count == history + 1 and window.dirty
    np.testing.assert_allclose(window.viewport.sdk_camera_matrix(), camera, atol=1e-10)
    assert not warnings


def test_keyboard_move_is_one_undoable_edit_with_selection_retained(nudge_window):
    window, warnings = nudge_window
    before = copy.deepcopy(window.project)
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    moved = copy.deepcopy(window.project)
    assert moved != before
    assert window.undo_project()
    assert window.project == before and not window.dirty
    assert window.selected_feature().id == before.bores[0].id
    assert window.redo_project()
    assert window.project == moved and window.dirty
    assert window.selected_feature().id == before.bores[0].id
    assert not warnings


def test_invalid_boundary_move_keeps_project_geometry_and_history(nudge_window):
    window, warnings = nudge_window
    project = design()
    project.bores[0].u = 5.1
    assert window.set_project(project)
    window.viewport.setFocus()
    before = copy.deepcopy(window.project)
    result, history = window.result, window._history.state_count
    QTest.keyClick(window.viewport, Qt.Key.Key_Left)
    assert window.project == before
    assert window.result is result
    assert window._history.state_count == history and not window.dirty
    assert window.status_message.text()
    assert not warnings  # Rejected keys must not create a modal warning loop.


def test_disabled_cavity_and_missing_selection_do_not_move(nudge_window):
    window, warnings = nudge_window
    project = design()
    project.bores[0].enabled = False
    assert window.set_project(project)
    window.viewport.setFocus()
    before, history = copy.deepcopy(window.project), window._history.state_count
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window._history.state_count == history
    window.feature_table.setCurrentCell(-1, -1)
    window.feature_table.clearSelection()
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window._history.state_count == history
    assert not warnings


def test_pending_stock_dimensions_are_not_committed_by_a_nudge(nudge_window):
    window, warnings = nudge_window
    before, result, history = copy.deepcopy(window.project), window.result, window._history.state_count
    set_number(window.width_input, before.block.width + 10)
    assert window._has_pending_block()
    window.viewport.setFocus()
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window.result is result
    assert window._history.state_count == history and not window.dirty
    assert numeric_value(window.width_input) == before.block.width + 10
    assert not warnings


def test_text_numeric_and_feature_list_arrows_keep_their_ordinary_behavior(nudge_window, nudge_app):
    window, warnings = nudge_window
    before, history = copy.deepcopy(window.project), window._history.state_count
    window.project_name.setFocus()
    window.project_name.setCursorPosition(4)
    QTest.keyClick(window.project_name, Qt.Key.Key_Left)
    assert window.project_name.cursorPosition() == 3
    window.width_input.setFocus()
    old_width = numeric_value(window.width_input)
    QTest.keyClick(window.width_input, Qt.Key.Key_Up)
    assert numeric_value(window.width_input) > old_width
    set_number(window.width_input, before.block.width)
    window.feature_table.setFocus()
    window.feature_table.selectRow(0)
    QTest.keyClick(window.feature_table, Qt.Key.Key_Down)
    nudge_app.processEvents()
    assert window.feature_table.currentRow() == 1
    assert window.project == before and window._history.state_count == history
    assert not warnings


def test_moving_imported_cavity_preserves_its_reviewed_source_frame(nudge_window, tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    window, warnings = nudge_window
    path = tmp_path / "original-keyboard-tool.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeBox(gp_Pnt(-2, -3, 0), 8, 6, 12).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    cavity = imported_models.make_cavity(imported_models.inspect_step(path), "TOP", 30, 25,
                                         source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0),
                                         rotation_degrees=27)
    assert window.set_project(model.Project(block=model.Block(100, 80, 60), imported_cavities=[cavity]))
    window.viewport.set_view("Top")
    window.viewport.setFocus()
    original = copy.deepcopy(window.project.imported_cavities[0])
    source = path.read_bytes()
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    expected = copy.deepcopy(original)
    expected.u += 1
    assert window.project.imported_cavities[0] == expected
    assert window.selected_feature().id == original.id
    assert path.read_bytes() == source
    assert window.undo_project() and window.project.imported_cavities[0] == original
    assert not warnings


@pytest.mark.parametrize("attribute,value", [
    ("_feature_press", (QPointF(10, 10), "selection", None)),
    ("_direct_drag", True),
    ("_drag", (QPointF(10, 10), Qt.MouseButton.MiddleButton)),
])
def test_arrows_do_not_interrupt_mouse_gestures(nudge_window, attribute, value):
    window, warnings = nudge_window
    before, history = copy.deepcopy(window.project), window._history.state_count
    setattr(window.viewport, attribute, value)
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window._history.state_count == history
    setattr(window.viewport, attribute, None if attribute != "_direct_drag" else False)
    assert not warnings


def test_pending_placement_and_project_name_are_preserved(nudge_window):
    window, warnings = nudge_window
    before, history = copy.deepcopy(window.project), window._history.state_count
    assert window.begin_mouse_placement(model.Bore("Unplaced original", "TOP", 50, 40, [model.Step(6, 10)]))
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.viewport.placement_active and window._pending_placement is not None
    assert window.project == before and window._history.state_count == history
    window.cancel_mouse_placement(notify=False)
    window.viewport.setFocus()
    window.project_name.setText("Unfinished original name")
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project_name.text() == "Unfinished original name"
    assert window.project == before and window._history.state_count == history
    assert not warnings


def test_edge_on_selected_face_requests_rotation_without_an_edit(nudge_window):
    window, warnings = nudge_window
    project = design(face="FRONT")
    assert window.set_project(project)
    window.viewport.set_view("Top")
    window.viewport.setFocus()
    before, result, history = copy.deepcopy(window.project), window.result, window._history.state_count
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window.result is result
    assert window._history.state_count == history and not window.dirty
    assert "edge-on" in window.status_message.text()
    assert not warnings


def test_kernel_failure_keeps_current_solid_selection_and_history(nudge_window, monkeypatch):
    window, warnings = nudge_window
    before, result, history = copy.deepcopy(window.project), window.result, window._history.state_count
    def fail(project):
        raise geometry.GeometryError("Original fixture kernel failure")
    monkeypatch.setattr(geometry, "build_model", fail)
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project == before and window.result is result
    assert window._history.state_count == history and not window.dirty
    assert window.selected_feature().id == before.bores[0].id
    assert "Original fixture kernel failure" in window.status_message.text()
    assert not window._nudge_busy and not warnings


def test_auto_repeat_is_throttled_but_deliberate_presses_are_not(nudge_window):
    window, warnings = nudge_window
    old_u = window.project.bores[0].u
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project.bores[0].u == old_u + 1
    def repeat():
        event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier, "", True)
        QApplication.sendEvent(window.viewport, event)
    repeat()
    assert window.project.bores[0].u == old_u + 1
    window._nudge_repeat_after = 0
    repeat()
    assert window.project.bores[0].u == old_u + 2
    repeat()
    assert window.project.bores[0].u == old_u + 2
    QTest.keyClick(window.viewport, Qt.Key.Key_Right)
    assert window.project.bores[0].u == old_u + 3
    assert not warnings


@pytest.mark.parametrize("modifiers", (Qt.KeyboardModifier.AltModifier, Qt.KeyboardModifier.MetaModifier))
def test_platform_arrow_shortcuts_do_not_move_features(nudge_window, modifiers):
    window, warnings = nudge_window
    before, history = copy.deepcopy(window.project), window._history.state_count
    QTest.keyClick(window.viewport, Qt.Key.Key_Right, modifiers)
    assert window.project == before and window._history.state_count == history
    assert not warnings
