"""Regression tests for edits that could otherwise be lost or exported stale."""

import copy
import math
import os
from pathlib import Path
import re

# This must precede QApplication creation, including on unattended build hosts.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader

from manifold_studio import geometry, model
from manifold_studio.gui import BoreDialog, MainWindow


@pytest.fixture(scope="session")
def qt_app():
    application = QApplication.instance() or QApplication([])
    yield application
    application.processEvents()


@pytest.fixture
def messages(monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *args: warnings.append((title, str(text))))
    monkeypatch.setattr(QMessageBox, "critical", lambda parent, title, text, *args: warnings.append((title, str(text))))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    return warnings


@pytest.fixture
def window(qt_app, messages):
    widget = MainWindow()
    # Use a small original project so regressions have simple, independent masses.
    assert widget.set_project(model.Project(name="Test manifold", block=model.Block(60, 50, 40), bores=[
        model.Bore("Port", "TOP", 25, 25, [model.Step(8, 10)])
    ]))
    yield widget
    widget.dirty = False
    widget.project_name.setText(widget.project.name)
    widget.close()
    widget.deleteLater()
    qt_app.processEvents()


def test_invalid_bore_stays_open_preserves_user_input_and_original(qt_app):
    original = model.Bore("Original", "TOP", 25, 25, [model.Step(12, 10)])
    unchanged = copy.deepcopy(original)
    editor = BoreDialog(model.Block(60, 50, 40), original)
    editor.show()
    qt_app.processEvents()
    editor.name_input.setText("Unsaved cavity name")
    editor.u_input.setValue(2)  # The 6 mm radius would cross the stock edge.
    editor.steps_table.cellWidget(0, 1).setValue(13)
    editor.accept()
    assert editor.isVisible()
    assert editor.result() != QDialog.DialogCode.Accepted
    assert editor.bore is None
    assert editor.error_label.text()
    assert editor.name_input.text() == "Unsaved cavity name"
    assert editor.u_input.value() == 2
    assert editor.steps_table.cellWidget(0, 1).value() == 13
    assert original == unchanged
    editor.u_input.setValue(25)
    editor.accept()
    assert editor.result() == QDialog.DialogCode.Accepted
    assert editor.bore.name == "Unsaved cavity name"
    assert editor.bore.steps[0].length == 13
    assert editor.bore.id == original.id
    editor.deleteLater()


@pytest.mark.parametrize("pending_text", [False, True])
def test_save_never_writes_old_stock_when_dimension_editor_has_pending_change(window, tmp_path, messages, pending_text):
    destination = tmp_path / "pending.manifold.json"
    window.project_path = destination
    if pending_text:
        # Simulates Ctrl+S while the spin editor still owns focus and has not
        # emitted editingFinished; keyboard tracking is disabled by the UI.
        window.width_input.lineEdit().setText("137.00")
    else:
        window.width_input.setValue(137)
    outcome = window.save_project()
    if outcome:
        assert model.load_project(destination).block.width == 137
        assert window.project.block.width == 137
        assert window.result.volume == pytest.approx(137 * 50 * 40 - math.pi * 4**2 * 10, rel=1e-9)
        assert window.dirty is False
    else:
        assert not destination.exists()
        assert messages  # Blocking the operation must be explicit to the user.


def test_step_export_uses_visible_pending_dimensions_not_previous_solid(window, tmp_path, monkeypatch, messages):
    destination = tmp_path / "current.step"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(destination), ""))
    window.width_input.lineEdit().setText("137.00")
    window.export_step()
    if not destination.exists():
        assert messages
        return
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(destination)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    assert geometry.shape_volume(reader.OneShape()) == pytest.approx(137 * 50 * 40 - math.pi * 4**2 * 10, rel=1e-8)
    assert window.project.block.width == 137


def test_failed_resize_preserves_last_valid_design_and_refuses_stale_save(window, tmp_path, messages):
    original = copy.deepcopy(window.project)
    valid_result = window.result
    window.width_input.setValue(20)  # Existing port at X=25 cannot fit.
    window.apply_block()
    assert messages
    assert window.project == original
    assert window.result is valid_result
    destination = tmp_path / "must-not-hide-invalid-edit.manifold.json"
    window.project_path = destination
    saved = window.save_project()
    if saved:
        # Reverting invalid fields is also an acceptable explicit recovery.
        assert window.width_input.value() == original.block.width
        assert model.load_project(destination) == original
    else:
        assert not destination.exists()
    assert window.result is valid_result or window.result.volume == pytest.approx(valid_result.volume)


def test_save_and_reopen_restore_edited_project_and_clear_dirty_title(window, tmp_path, monkeypatch):
    destination = tmp_path / "saved.manifold.json"
    window.project_path = destination
    window.project_name.setText("Saved manifold")
    window.width_input.setValue(90)
    assert window.save_project()
    expected = copy.deepcopy(window.project)
    clean_title = window.windowTitle()
    assert window.dirty is False
    window.project_name.setText("Later unsaved name")
    window.rename_project()
    window.width_input.setValue(100)
    window.apply_block()
    assert window.dirty is True
    assert window.project.block.width == 100
    assert window.windowTitle() != clean_title
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(destination), ""))
    window.open_project()
    assert window.project == expected
    assert window.project_path == destination
    assert window.dirty is False
    assert window.windowTitle() == clean_title
    assert window.width_input.value() == 90


def test_corrupt_open_preserves_current_edited_design_and_path(window, tmp_path, monkeypatch, messages):
    previous_path = tmp_path / "current.manifold.json"
    window.project_path = previous_path
    window.project_name.setText("Keep my edits")
    window.rename_project()
    expected = copy.deepcopy(window.project)
    expected_result = window.result
    corrupt = tmp_path / "broken.manifold.json"
    corrupt.write_text('{"schema_version": 99}', encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(corrupt), ""))
    window.open_project()
    assert messages
    assert window.project == expected
    assert window.result is expected_result
    assert window.project_path == previous_path
    assert window.dirty is True


def test_cancel_new_keeps_pending_edits_instead_of_silently_discarding(window, monkeypatch):
    asked = []
    def cancel(*args, **kwargs):
        asked.append(True)
        return QMessageBox.StandardButton.Cancel
    monkeypatch.setattr(QMessageBox, "question", cancel)
    window.project_name.setText("Pending name")
    window.width_input.setValue(92)
    window.new_project()
    assert asked
    assert window.project_name.text() == "Pending name"
    assert window.width_input.value() == 92
    assert len(window.project.bores) == 1
    assert window.project.bores[0].name == "Port"


def test_through_summary_and_editor_show_actual_remaining_segment_length(window, qt_app):
    bore = model.Bore("Stepped through", "TOP", 25, 25,
                      [model.Step(16, 7), model.Step(8, 1)], through=True)
    assert window.set_project(model.Project(block=model.Block(60, 50, 40), bores=[bore]))
    window.feature_table.selectRow(0)
    window.selection_changed()
    assert re.search(r"\b33\b", window.selection_detail.text())
    editor = BoreDialog(window.project.block, bore)
    final = editor.steps_table.cellWidget(1, 1)
    assert not final.isEnabled()
    assert final.value() == 33
    editor.steps_table.cellWidget(0, 1).setValue(10)
    assert final.value() == 30
    assert re.search(r"\b30\b", editor.through_hint.text())
    editor.deleteLater()


def test_feature_toggle_changes_actual_volume_and_duplicate_is_distinct_and_placed(window):
    initial = window.result.volume
    original_id = window.project.bores[0].id
    window.feature_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert window.project.bores[0].enabled is False
    assert window.result.volume == pytest.approx(60 * 50 * 40, abs=1e-6)
    window.feature_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert window.project.bores[0].enabled is True
    assert window.result.volume == pytest.approx(initial, rel=1e-9)
    window.feature_table.selectRow(0)
    window.duplicate_selected_bore()
    assert len(window.project.bores) == 2
    original, duplicate = window.project.bores
    assert original.id == original_id
    assert duplicate.id != original.id
    assert duplicate.u != original.u
    assert duplicate.v == original.v
    assert model.validate_project(window.project) == []
    assert window.result.volume < initial
    assert window.selected_bore().id == duplicate.id


def test_duplicate_does_not_create_tangent_feature_when_only_boundary_position_remains(window, messages):
    project = model.Project(block=model.Block(18, 20, 20), bores=[
        model.Bore("Tight port", "TOP", 5, 10, [model.Step(6, 10)])
    ])
    assert window.set_project(project)
    original_result = window.result
    window.duplicate_selected_bore()
    assert len(window.project.bores) == 1
    assert window.result is original_result
    assert messages


def test_viewport_renders_a_finite_nonempty_solid_for_each_orthographic_preset(window, qt_app):
    window.resize(1120, 760)
    window.show()
    qt_app.processEvents()
    viewport = window.viewport
    for name in ("Isometric", "Top", "Front", "Right", "Back", "Left", "Bottom"):
        viewport.set_view(name)
        viewport._render()
        assert viewport._last_error == ""
        assert viewport._image is not None and not viewport._image.isNull()
        rgba = viewport._image.convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = np.frombuffer(rgba.constBits(), dtype=np.uint8).reshape((rgba.height(), rgba.width(), 4))
        coverage = np.count_nonzero(pixels[:, :, 3]) / (rgba.height() * rgba.width())
        assert 0.01 < coverage < 0.95
        assert viewport._depth is not None
        assert np.count_nonzero(np.isfinite(viewport._depth)) > 100
