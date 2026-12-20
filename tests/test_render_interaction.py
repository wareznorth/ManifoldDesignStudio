"""Sustained input must produce frames before mouse movement stops."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from manifold_studio import geometry, model
from manifold_studio.viewport import ManifoldViewport


@pytest.fixture(scope="session")
def interaction_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def interaction_view(interaction_app):
    project = model.Project(block=model.Block(60, 50, 40), bores=[model.Bore("Port", "TOP", 30, 25, [model.Step(10, 20)])])
    result = geometry.build_model(project)
    widget = ManifoldViewport()
    widget.resize(480, 360)
    widget.set_model(result, project.block)
    widget.show()
    interaction_app.processEvents()
    widget._timer.stop()
    widget._render()
    yield widget
    widget._timer.stop()
    widget._settle_timer.stop()
    widget.close()
    widget.deleteLater()
    interaction_app.processEvents()


@pytest.mark.parametrize("mode", ("Solid", "X-ray"))
def test_continuous_orbit_renders_before_release_and_refines_after_idle(interaction_view, interaction_app, mode):
    widget = interaction_view
    widget.set_render_mode(mode)
    widget._timer.stop()
    count = []
    widget.view_changed.connect(lambda: count.append(widget.yaw))
    before_mesh = widget.result.triangles.copy()
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(160, 160))
    for index in range(36):
        position = QPointF(161 + index * 2, 160 + index // 3)
        event = QMouseEvent(QEvent.Type.MouseMove, position, position, Qt.MouseButton.NoButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)
        QTest.qWait(5)
        interaction_app.processEvents()
    # The previous restarting 15ms debounce produced zero frames here.
    assert len(count) >= 3
    assert len(set(count)) >= 3
    assert widget._drag is not None and widget._interactive_frame
    assert widget._last_error == ""
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(231, 171))
    QTest.qWait(180)
    interaction_app.processEvents()
    assert widget._drag is None
    assert not widget._interaction_active and not widget._interactive_frame
    assert widget._depth is not None and np.isfinite(widget._depth).any()
    np.testing.assert_array_equal(widget.result.triangles, before_mesh)


def test_cached_grid_and_edges_repaint_without_reprojecting_geometry(interaction_view, monkeypatch):
    widget = interaction_view
    widget.show_grid = True
    widget.set_selected_bore(None)
    widget.grab()  # Build the current-camera edge cache once.
    cache = widget._edge_cache
    assert cache is not None
    assert widget._grid_screen_cache is not None
    def unexpected(*args, **kwargs):
        raise AssertionError("A stationary edge repaint reprojected all model edges")
    monkeypatch.setattr(widget, "_project", unexpected)
    widget.grab()
    assert widget._edge_cache is cache


def test_plane_preview_keeps_original_mesh_and_does_not_schedule_raster(interaction_view):
    widget = interaction_view
    widget._timer.stop()
    result = widget.result
    image_key = widget._image.cacheKey()
    for position in (10, 15, 22, 35):
        widget.set_section_preview("X", position, True)
        assert widget.section_preview == ("X", position, True)
        assert not widget._timer.isActive()
    assert widget.result is result and widget._image.cacheKey() == image_key
    widget.clear_section_preview()
    assert widget.section_preview is None


def test_offscreen_fallback_remains_usable_without_gpu(interaction_view):
    widget = interaction_view
    assert widget._gpu is None
    assert widget.renderer_info["backend"] == "software"
    widget._gpu_failed("simulated unavailable context")
    widget._timer.stop()
    widget._render()
    assert not widget._last_error
    assert widget._image is not None and not widget._image.isNull()
    assert widget.renderer_info["reason"] == "simulated unavailable context"
