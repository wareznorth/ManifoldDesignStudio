"""Undo/Redo restores committed design edits, selection, and save-point state."""
import copy
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

from manifold_studio import geometry, imported_models, model
from manifold_studio.gui import MainWindow


@pytest.fixture(scope="session")
def history_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def original_design():
    return model.Project(name="Original undo fixture", block=model.Block(100, 80, 60), bores=[
        model.Bore("Original first cavity", "TOP", 25, 25, [model.Step(10, 15)],
                   library_source={"record": {"manufacturer": "Original fixture", "dimensions": [10, 15]}}),
        model.Bore("Original second cavity", "TOP", 70, 50, [model.Step(8, 12)]),
    ])


@pytest.fixture
def history_window(history_app, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *args: warnings.append(str(text)))
    monkeypatch.setattr(QMessageBox, "critical", lambda parent, title, text, *args: warnings.append(str(text)))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(original_design())
    window.show()
    window.activateWindow()
    history_app.processEvents()
    yield window, warnings
    window.cancel_mouse_placement(notify=False)
    window.project_name.setText(window.project.name)
    window.dirty = False
    window.close()
    window.deleteLater()
    history_app.processEvents()


def move_first(window, *, u=40):
    candidate = copy.deepcopy(window.project)
    candidate.bores[0].u = u
    assert window._commit_project(candidate, selected_id=candidate.bores[0].id)
    return copy.deepcopy(window.project)


def test_successful_undo_redo_restore_saved_state_and_action_labels(history_window, tmp_path):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    moved = move_first(window)
    assert window.undo_action.isEnabled() and not window.redo_action.isEnabled()
    assert "Move" in window.undo_action.text()
    window.project_path = tmp_path / "saved-history.manifold.json"
    assert window.save_project()
    saved_bytes = window.project_path.read_bytes()
    assert not window.dirty and not window._history.dirty
    assert window.undo_project()
    assert window.project == original and window.dirty and window._history.dirty
    assert window.redo_project()
    assert window.project == moved and not window.dirty and not window._history.dirty
    assert window.project_path.read_bytes() == saved_bytes
    assert not warnings


def test_selection_before_and_after_edit_is_restored_in_both_directions(history_window):
    window, warnings = history_window
    first, second = (feature.id for feature in window.project.bores)
    window._select_feature_by_id(second)
    move_first(window)
    assert window.selected_feature().id == first
    assert window.undo_project() and window.selected_feature().id == second
    assert window.redo_project() and window.selected_feature().id == first
    assert not warnings


def test_new_branch_discards_redo_and_saved_branch_clean_point(history_window, tmp_path):
    window, _ = history_window
    move_first(window)
    window.project_path = tmp_path / "saved-branch.manifold.json"
    assert window.save_project()
    assert window.undo_project() and window._history.can_redo
    replacement = copy.deepcopy(window.project)
    replacement.bores[1].steps[0].length = 18
    assert window._commit_project(replacement, selected_id=replacement.bores[1].id)
    assert not window._history.can_redo and not window.redo_action.isEnabled()
    assert window.dirty
    assert window.undo_project() and window.dirty  # The saved branch was discarded.


def test_noop_and_invalid_or_failed_commits_do_not_add_history(history_window, monkeypatch):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    assert window._commit_project(copy.deepcopy(window.project))
    assert window._history.state_count == 1 and not window.dirty
    invalid = copy.deepcopy(original)
    invalid.bores[0].u = 1
    assert not window._commit_project(invalid)
    assert window._history.state_count == 1 and window.project == original and not window.dirty
    monkeypatch.setattr(geometry, "build_model", lambda *args: (_ for _ in ()).throw(geometry.GeometryError("Original simulated build failure")))
    changed = copy.deepcopy(original)
    changed.bores[0].u = 40
    assert not window._commit_project(changed)
    assert window._history.state_count == 1 and window.project == original and not window.dirty
    assert not window.undo_action.isEnabled() and not window.redo_action.isEnabled()
    assert len(warnings) == 2


def test_failed_undo_rebuild_retains_live_project_result_and_navigation(history_window, monkeypatch):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    moved = move_first(window)
    result = window.result
    target = window._history.peek_undo()
    build = geometry.build_model
    monkeypatch.setattr(geometry, "build_model", lambda *args: (_ for _ in ()).throw(geometry.GeometryError("Original simulated undo failure")))
    assert not window.undo_project()
    assert window.project == moved and window.result is result and window.dirty
    assert window._history.peek_undo().token == target.token
    assert window._history.can_undo and not window._history.can_redo
    monkeypatch.setattr(geometry, "build_model", build)
    assert window.undo_project() and window.project == original and not window.dirty
    assert len(warnings) == 1


def test_actual_duplicate_suppress_delete_resize_and_rename_all_undo(history_window):
    window, warnings = history_window
    states = [copy.deepcopy(window.project)]
    window._select_feature_by_id(window.project.bores[1].id)
    window.duplicate_selected_bore()
    assert len(window.project.bores) == 3
    states.append(copy.deepcopy(window.project))
    window.feature_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not window.project.bores[0].enabled
    states.append(copy.deepcopy(window.project))
    window._select_feature_by_id(window.project.bores[0].id)
    window.delete_selected_bore()
    assert len(window.project.bores) == 2
    states.append(copy.deepcopy(window.project))
    window.width_input.setValue(125)
    assert window._history.state_count == len(states)
    assert window.apply_block()
    states.append(copy.deepcopy(window.project))
    window.project_name.setText("Renamed original fixture")
    window.rename_project()
    assert window.project.name == "Renamed original fixture"
    states.append(copy.deepcopy(window.project))
    assert window._history.state_count == len(states)
    for expected in reversed(states[:-1]):
        assert window.undo_project()
        assert window.project == expected
    assert not window._history.can_undo and not window.dirty
    for expected in states[1:]:
        assert window.redo_project()
        assert window.project == expected
    assert not warnings


@pytest.mark.parametrize("operation", ("new", "open", "set"))
def test_replacing_document_resets_history_instead_of_undoing_across_files(history_window, tmp_path, monkeypatch, operation):
    window, warnings = history_window
    move_first(window)
    replacement = model.Project(name="Different original document", block=model.Block(80, 70, 50))
    if operation == "new":
        window.new_project()
        assert window.project == model.new_project()
    elif operation == "open":
        path = tmp_path / "different.manifold.json"
        model.save_project(replacement, path)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(path), ""))
        window.open_project()
        assert window.project == replacement and window.project_path == path
    else:
        assert window.set_project(replacement)
        assert window.project == replacement
    assert window._history.state_count == 1
    assert not window._history.can_undo and not window._history.can_redo and not window.dirty
    assert not window.undo_action.isEnabled() and not window.redo_action.isEnabled()
    assert not warnings


def test_failed_save_does_not_move_clean_marker(history_window, tmp_path, monkeypatch):
    window, warnings = history_window
    move_first(window)
    window.project_path = tmp_path / "failed-save.manifold.json"
    monkeypatch.setattr(model, "save_project", lambda *args: (_ for _ in ()).throw(OSError("Original simulated save failure")))
    assert not window.save_project()
    assert window.dirty and window._history.dirty
    assert window.undo_project() and not window.dirty
    assert window.redo_project() and window.dirty
    assert len(warnings) == 1


def test_text_editor_undo_redo_does_not_undo_geometry(history_window, history_app):
    window, warnings = history_window
    moved = move_first(window)
    editor = window.project_name
    editor.setFocus()
    editor.setCursorPosition(len(editor.text()))
    history_app.processEvents()
    assert QApplication.focusWidget() is editor
    before = editor.text()
    QTest.keyClicks(editor, " local text")
    assert editor.text() == before + " local text"
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert editor.text() == before
    assert window.project == moved and window._history.state_count == 2
    QTest.keyClick(editor, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert editor.text() == before + " local text"
    assert window.project == moved
    # Exercise the explicit project-shortcut focus guard as well.
    window._history_shortcut(False)
    assert editor.text() == before and window.project == moved
    assert not warnings


def test_spinbox_text_undo_preserves_project_history(history_window, history_app):
    window, warnings = history_window
    moved = move_first(window)
    editor = window.width_input.lineEdit()
    editor.setFocus()
    editor.selectAll()
    history_app.processEvents()
    QTest.keyClicks(editor, "135")
    assert float(editor.text()) == 135
    assert window.project == moved and window._history.state_count == 2
    QTest.keyClick(editor, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert float(editor.text()) == 100
    assert window.project == moved and window._history.state_count == 2
    QTest.keyClick(editor, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert float(editor.text()) == 135
    assert window.project == moved and window._history.state_count == 2
    # Remove the uncommitted editor value before teardown.
    window.width_input.setValue(window.project.block.width)
    assert not warnings


def test_save_with_pending_name_and_dimension_preserves_both_through_history(history_window, tmp_path):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    window.project_name.setText("Renamed with unapplied stock")
    window.width_input.lineEdit().setText("137.00")
    window.project_path = tmp_path / "rename-and-resize.manifold.json"
    assert window.save_project()
    saved = model.load_project(window.project_path)
    assert saved.name == "Renamed with unapplied stock" and saved.block.width == 137
    assert window.project == saved and not window.dirty
    while window._history.can_undo:
        assert window.undo_project()
    assert window.project == original
    while window._history.can_redo:
        assert window.redo_project()
    assert window.project == saved and not window.dirty
    assert not warnings


def test_invalid_project_name_cannot_enter_undo_history(history_window):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    # The visible editor also limits length. Exercise the controller guard
    # independently, as an integration can reconfigure a Qt input widget.
    window.project_name.setMaxLength(1000)
    window.project_name.setText("X" * 201)
    window.rename_project()
    assert window.project == original
    assert window._history.state_count == 1 and not window.dirty
    assert not window._history.can_undo and not model.validate_project(window.project)
    assert warnings and "200" in warnings[-1]
    # Avoid repeating the rejected rename when the test window closes.
    window.project_name.setText(window.project.name)


def test_viewport_keyboard_shortcuts_undo_and_redo_project(history_window, history_app):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    moved = move_first(window)
    window.viewport.setFocus()
    history_app.processEvents()
    QTest.keyClick(window.viewport, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert window.project == original and not window.dirty
    QTest.keyClick(window.viewport, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert window.project == moved and window.dirty
    assert not warnings


def test_undo_cancels_uncommitted_placement_before_undoing_last_project_edit(history_window):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    moved = move_first(window)
    pending = model.Bore("Uncommitted original cavity", "TOP", 50, 40, [model.Step(6, 10)])
    assert window.begin_mouse_placement(pending)
    assert window.undo_project()
    assert window._pending_placement is None and window.project == moved
    assert window._history.state_count == 2
    assert window.undo_project() and window.project == original
    assert not warnings


def test_undo_discards_pending_dimension_editor_before_last_committed_edit(history_window):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    moved = move_first(window)
    window.width_input.setValue(135)
    assert window.undo_project()
    assert window.width_input.value() == original.block.width
    assert window.project == moved and window._history.state_count == 2
    assert window.undo_project() and window.project == original
    assert not warnings


def test_one_mouse_drag_creates_one_history_step_and_preserves_provenance(history_window, history_app):
    window, warnings = history_window
    original = copy.deepcopy(window.project)
    viewport = window.viewport
    viewport.set_view("Top")
    history_app.processEvents()
    def point(u, v):
        projected = viewport._project([[u, v, window.project.block.height]])[0]
        return QPoint(round(float(projected[0])), round(float(projected[1])))
    start, end = point(25, 25), point(45, 35)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    for u, v in ((35, 30), (40, 32), (45, 35)):
        position = QPointF(point(u, v))
        event = QMouseEvent(QEvent.Type.MouseMove, position, position, Qt.MouseButton.NoButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        assert window.project == original and window._history.state_count == 1
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    moved = copy.deepcopy(window.project)
    assert moved.bores[0].u == pytest.approx(45, abs=0.3)
    assert moved.bores[0].id == original.bores[0].id
    assert moved.bores[0].library_source == original.bores[0].library_source
    assert window._history.state_count == 2
    assert window.undo_project() and window.project == original
    assert window.redo_project() and window.project == moved
    assert not warnings


@pytest.fixture
def original_history_step(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    path = tmp_path / "original-gui-history.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(4, 20).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    return imported_models.make_cavity(info, "TOP", 45, 40, "Original history STEP",
        source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)


def test_missing_enabled_step_blocks_undo_without_advancing_history(history_window, original_history_step):
    window, warnings = history_window
    source = original_history_step
    path = Path(source.source_path)
    assert window.set_project(model.Project(block=model.Block(100, 80, 60), imported_cavities=[source]))
    original = copy.deepcopy(window.project)
    window.delete_selected_bore()
    deleted = copy.deepcopy(window.project)
    result = window.result
    retained = path.read_bytes()
    path.unlink()
    assert not window.undo_project()
    assert window.project == deleted and window.result is result and window.dirty
    assert window._history.can_undo and not window._history.can_redo
    path.write_bytes(retained)
    assert window.undo_project() and window.project == original and not window.dirty
    assert len(warnings) == 1 and "missing" in warnings[0].lower()


def test_disabled_missing_step_remains_undoable_without_reading_asset(history_window, tmp_path):
    window, warnings = history_window
    disabled = model.ImportedCavity("Disabled original source", str(tmp_path / "missing-original.step"), "0" * 64,
        "TOP", 40, 40, enabled=False, frame_confirmed=True)
    original = model.Project(block=model.Block(100, 80, 60), imported_cavities=[disabled])
    assert window.set_project(original)
    candidate = copy.deepcopy(window.project)
    candidate.bores.append(model.Bore("New original bore", "TOP", 25, 25, [model.Step(6, 10)]))
    assert window._commit_project(candidate)
    assert window.undo_project() and window.project == original and not window.dirty
    assert not warnings
