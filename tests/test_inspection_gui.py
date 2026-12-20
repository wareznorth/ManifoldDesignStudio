"""Inspection must never change engineering geometry; Move must preserve identity."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from manifold_studio import geometry, model
from manifold_studio.gui import MainWindow, numeric_value, set_number
from manifold_studio.imported_models import inspect_step, make_cavity
from manifold_studio.placement_dialog import PlacementDialog


@pytest.fixture(scope="session")
def inspection_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def inspection_window(inspection_app, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(model.Project(name="Original test block", block=model.Block(60, 50, 40), bores=[
        model.Bore("Port", "TOP", 30, 25, [model.Step(8, 40)], through=True)
    ]))
    yield window
    window.dirty = False
    window.close()
    window.deleteLater()
    inspection_app.processEvents()


@pytest.mark.parametrize("axis", ("X", "Y", "Z"))
@pytest.mark.parametrize("upper", (False, True))
def test_section_and_exports_keep_full_project_and_metrics(inspection_window, tmp_path, monkeypatch, axis, upper):
    window = inspection_window
    before = model.to_dict(window.project)
    result = window.result
    triangles = result.triangles.copy()
    metrics = {key: value.text() for key, value in window.metric_values.items()}
    window.display_mode.setCurrentText("Section")
    window.section_axis.setCurrentText(axis)
    window.section_side.setCurrentIndex(1 if upper else 0)
    window._update_display()
    assert window.viewport.result is not result
    assert 0 < window.viewport.result.volume < result.volume
    assert window.viewport.cap_plane == (axis, numeric_value(window.section_position))
    assert window.result is result
    assert model.to_dict(window.project) == before
    assert np.array_equal(result.triangles, triangles)
    assert {key: value.text() for key, value in window.metric_values.items()} == metrics
    assert not window.dirty
    window.project_path = tmp_path / "full-project.manifold.json"
    assert window.save_project()
    assert model.to_dict(model.load_project(window.project_path)) == before
    step = tmp_path / "full-model.step"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(step), ""))
    window.export_step()
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(step)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    shape = reader.OneShape()
    assert geometry.shape_volume(shape) == pytest.approx(result.volume, abs=1e-5)
    # Both stock points survive export even though one is hidden by the display section.
    for point in ((10, 10, 10), (50, 40, 20)):
        assert BRepClass3d_SolidClassifier(shape, gp_Pnt(*point), 1e-7).State() == TopAbs_IN
    window.display_mode.setCurrentText("Solid")
    assert window.viewport.result is result


def test_mode_and_section_controls_preserve_camera_and_sync_mm(inspection_window):
    window = inspection_window
    window.viewport.zoom = 1.7
    window.viewport.pan[:] = (8, -6)
    camera = (window.viewport.yaw, window.viewport.elevation, window.viewport.zoom, window.viewport.pan.copy())
    for mode in ("X-ray", "Section", "Solid"):
        window.display_mode.setCurrentText(mode)
        assert (window.viewport.yaw, window.viewport.elevation, window.viewport.zoom) == camera[:3]
        assert np.array_equal(window.viewport.pan, camera[3])
    window.display_mode.setCurrentText("Section")
    window.section_axis.setCurrentText("Y")
    window.section_slider.setValue(750)
    assert numeric_value(window.section_position) == pytest.approx(37.5)
    window.section_position.setValue(20)
    assert window.section_slider.value() == 400
    window.center_section_on_selected()
    assert numeric_value(window.section_position) == 25
    assert not window.dirty


def test_move_dialog_cancel_invalid_and_nudges_preserve_original(inspection_window):
    window = inspection_window
    before = model.to_dict(window.project)
    dialog = PlacementDialog(window.project, window.project.bores[0].id, window)
    dialog.step_input.setValue(1.25)
    dialog.nudge(1, -1)
    assert numeric_value(dialog.u_input) == pytest.approx(31.25)
    assert numeric_value(dialog.v_input) == pytest.approx(23.75)
    dialog.u_input.setValue(0.25)
    dialog.step_input.setValue(1)
    dialog.nudge(-1, 0)
    assert numeric_value(dialog.u_input) == dialog.u_input.value() == 0
    dialog.nudge(1, 0)
    assert numeric_value(dialog.u_input) == dialog.u_input.value() == 1
    dialog.reject()
    assert dialog.project is None
    assert model.to_dict(window.project) == before
    invalid = PlacementDialog(window.project, window.project.bores[0].id, window)
    invalid.u_input.setValue(1)
    invalid.accept()
    assert invalid.result() != QDialog.DialogCode.Accepted
    assert invalid.project is None and invalid.error_label.text()
    assert numeric_value(invalid.u_input) == 1
    assert model.to_dict(window.project) == before
    assert not window.dirty


def test_move_bore_commits_only_placement_and_retains_section(inspection_window):
    window = inspection_window
    original = copy.deepcopy(window.project.bores[0])
    window.display_mode.setCurrentText("Section")
    dialog = PlacementDialog(window.project, original.id, window)
    dialog.face_input.setCurrentIndex(dialog.face_input.findData("FRONT"))
    assert "X" in dialog.u_label.text() and "Z" in dialog.v_label.text()
    dialog.u_input.setValue(20)
    dialog.v_input.setValue(20)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert window.project.bores[0] == original
    assert window._commit_project(dialog.project, selected_id=original.id, built_result=dialog.build_result)
    moved = window.project.bores[0]
    assert (moved.face, moved.u, moved.v) == ("FRONT", 20, 20)
    assert moved.id == original.id and moved.steps == original.steps and moved.through == original.through
    assert window.result is dialog.build_result
    assert window.viewport.result is not window.result
    assert window.dirty and window.selected_feature().id == moved.id


def test_imported_move_preserves_source_and_rotates_asymmetric_cutter(inspection_window, tmp_path):
    window = inspection_window
    path = tmp_path / "original-asymmetric-tool.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeBox(gp_Pnt(-2, -3, 0), 8, 6, 12).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    imported = make_cavity(inspect_step(path), "TOP", 30, 25, source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0))
    assert window.set_project(model.Project(block=model.Block(60, 50, 40), imported_cavities=[imported]))
    original = copy.deepcopy(imported)
    dialog = PlacementDialog(window.project, imported.id, window)
    dialog.u_input.setValue(35)
    dialog.v_input.setValue(30)
    dialog.rotation_input.setValue(90)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted, dialog.error_label.text()
    moved = dialog.feature
    assert (moved.u, moved.v, moved.rotation_degrees) == (35, 30, 90)
    for field in ("id", "source_path", "source_sha256", "source_origin", "source_axis", "source_u", "source_kind", "reference_box", "enabled", "frame_confirmed"):
        assert getattr(moved, field) == getattr(original, field)
    assert imported == original
    shape = dialog.build_result.shape
    assert BRepClass3d_SolidClassifier(shape, gp_Pnt(35, 25, 37), 1e-7).State() == TopAbs_OUT
    assert BRepClass3d_SolidClassifier(shape, gp_Pnt(40, 30, 37), 1e-7).State() == TopAbs_IN
