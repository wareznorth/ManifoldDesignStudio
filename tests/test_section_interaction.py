"""Interactive section input must stay cheap until the final plane is applied."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from manifold_studio import geometry, model, section_view
from manifold_studio.gui import MainWindow, numeric_value


@pytest.fixture(scope="session")
def interaction_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def interaction_window(interaction_app, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(model.Project(name="Interactive section test", block=model.Block(60, 50, 40), bores=[
        model.Bore("Through port", "TOP", 30, 25, [model.Step(8, 1)], through=True)
    ]))
    window.display_mode.setCurrentText("Section")
    yield window
    window.dirty = False
    window.close()
    window.deleteLater()
    interaction_app.processEvents()


def record_sections(monkeypatch):
    original = section_view.section_model
    calls = []
    def section(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)
    monkeypatch.setattr(section_view, "section_model", section)
    return calls


def test_long_drag_updates_plane_without_exact_solves_then_applies_final_plane_once(interaction_window, monkeypatch):
    window = interaction_window
    calls = record_sections(monkeypatch)
    model_changes = []
    original_set_model = window.viewport.set_model
    def set_model(*args, **kwargs):
        model_changes.append(args[0])
        return original_set_model(*args, **kwargs)
    monkeypatch.setattr(window.viewport, "set_model", set_model)
    original = window.result
    camera = (window.viewport.yaw, window.viewport.elevation, window.viewport.zoom, window.viewport.pan.copy())
    window.section_slider.setSliderDown(True)
    observed_positions = []
    for value in (180, 270, 410, 620, 730):
        window.section_slider.setValue(value)
        observed_positions.append(window.viewport.section_preview[1])
        QTest.qWait(45)
        assert calls == []
    # Holding still while the mouse is still down must not run the old idle
    # debounce. That was the source of intermittent blocking during a drag.
    QTest.qWait(230)
    assert calls == []
    assert len(set(observed_positions)) == 5
    assert window.viewport.section_preview == ("X", pytest.approx(43.8), False)
    assert window.viewport.result is original
    assert model_changes == [original]  # One existing mesh swap, no per-event swaps.
    assert not window._section_timer.isActive()
    window.section_slider.setSliderDown(False)
    assert len(calls) == 1
    assert calls[0][0][2:4] == ("X", pytest.approx(43.8))
    assert window.viewport.cap_plane == ("X", pytest.approx(43.8))
    assert window.viewport.section_preview is None
    assert window.viewport.result is not original
    QTest.qWait(210)
    assert len(calls) == 1  # No stale timer runs a second exact solve.
    assert (window.viewport.yaw, window.viewport.elevation, window.viewport.zoom) == camera[:3]
    assert np.array_equal(window.viewport.pan, camera[3])


def test_sustained_numeric_input_shows_each_plane_then_solves_only_latest_idle_value(interaction_window, monkeypatch):
    window = interaction_window
    calls = record_sections(monkeypatch)
    seen = []
    for value in (11.0, 13.0, 17.0, 19.0, 23.0, 27.0):
        window.section_position.setValue(value)
        seen.append(window.viewport.section_preview)
        QTest.qWait(40)
        assert calls == []
    assert [item[1] for item in seen] == [11, 13, 17, 19, 23, 27]
    QTest.qWait(250)
    assert len(calls) == 1
    assert calls[0][0][3] == 27
    assert window.viewport.cap_plane == ("X", 27)
    assert window.viewport.section_preview is None


def test_leaving_section_mode_cancels_drag_and_pending_exact_work(interaction_window, monkeypatch):
    window = interaction_window
    calls = record_sections(monkeypatch)
    window.section_slider.setSliderDown(True)
    window.section_slider.setValue(810)
    window.display_mode.setCurrentText("Solid")
    assert window.viewport.result is window.result
    assert window.viewport.section_preview is None
    assert not window._section_dragging
    window.section_slider.setSliderDown(False)
    QTest.qWait(220)
    assert calls == []
    window.display_mode.setCurrentText("Section")
    calls.clear()
    window.section_position.setValue(16)
    assert window._section_timer.isActive()
    window.display_mode.setCurrentText("X-ray")
    QTest.qWait(220)
    assert calls == []
    assert window.viewport.section_preview is None
    assert window.viewport.render_mode == "X-ray"


def test_replacing_project_cancels_old_preview_and_sections_new_geometry_once(interaction_window, monkeypatch):
    window = interaction_window
    calls = record_sections(monkeypatch)
    previous = window.result
    window.section_slider.setSliderDown(True)
    window.section_slider.setValue(350)
    assert window.set_project(model.Project(name="Replacement", block=model.Block(80, 55, 45)))
    assert window.result is not previous
    assert window.viewport.section_preview is None
    assert not window._section_dragging
    assert len(calls) == 1
    assert calls[0][0][0] is window.result
    window.section_slider.setSliderDown(False)
    QTest.qWait(220)
    assert len(calls) == 1


def test_camera_motion_reuses_existing_section_mesh_and_never_rebuilds_cad(interaction_window, monkeypatch):
    window = interaction_window
    shown = window.viewport.result
    rebuilds = []
    def unexpected(*args, **kwargs):
        rebuilds.append(True)
        raise AssertionError("Camera interaction must reuse the existing solid and mesh")
    monkeypatch.setattr(geometry, "build_model", unexpected)
    monkeypatch.setattr(geometry, "_mesh", unexpected)
    monkeypatch.setattr(section_view, "section_model", unexpected)
    window.view_combo.setCurrentText("Front")
    QTest.mousePress(window.viewport, Qt.MouseButton.LeftButton, pos=QPoint(120, 120))
    QTest.mouseMove(window.viewport, QPoint(160, 145))
    QTest.mouseRelease(window.viewport, Qt.MouseButton.LeftButton, pos=QPoint(160, 145))
    QTest.mousePress(window.viewport, Qt.MouseButton.RightButton, pos=QPoint(140, 120))
    QTest.mouseMove(window.viewport, QPoint(165, 135))
    QTest.mouseRelease(window.viewport, Qt.MouseButton.RightButton, pos=QPoint(165, 135))
    window.viewport.fit_view()
    QTest.qWait(100)
    assert not rebuilds
    assert window.viewport.result is shown
    assert not window._section_timer.isActive()


def test_save_and_export_during_preview_keep_complete_geometry_and_metrics(interaction_window, tmp_path, monkeypatch):
    window = interaction_window
    calls = record_sections(monkeypatch)
    original = window.result
    project_data = model.to_dict(window.project)
    metric_text = {key: label.text() for key, label in window.metric_values.items()}
    window.section_slider.setSliderDown(True)
    window.section_slider.setValue(230)
    window.project_path = tmp_path / "full.manifold.json"
    assert window.save_project()
    assert model.to_dict(model.load_project(window.project_path)) == project_data
    destination = tmp_path / "full.step"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(destination), ""))
    window.export_step()
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(destination)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    assert geometry.shape_volume(reader.OneShape()) == pytest.approx(original.volume, rel=1e-8)
    assert calls == []
    assert window.result is original
    assert {key: label.text() for key, label in window.metric_values.items()} == metric_text
    window.section_slider.setSliderDown(False)
    assert len(calls) == 1
    assert numeric_value(window.section_position) == pytest.approx(13.8)
