"""Interaction preview checks using original exact manifold geometry."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from manifold_studio import geometry, model
from manifold_studio.software_renderer import interaction_image


@pytest.fixture(scope="session", autouse=True)
def software_qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def project_from_top(triangles, width=600, height=500):
    projected = np.asarray(triangles, dtype=float).copy()
    # Orthographic top view, matching the viewport's clockwise visible winding.
    projected[:, :, 0] = triangles[:, :, 0] * 7 + 90
    projected[:, :, 1] = height - 75 - triangles[:, :, 1] * 7
    return projected


def outer_mask(triangles, block):
    outer = np.zeros(len(triangles), dtype=bool)
    for axis, maximum in enumerate((block.width, block.depth, block.height)):
        outer |= np.all(np.abs(triangles[:, :, axis]) < 1e-5, axis=1)
        outer |= np.all(np.abs(triangles[:, :, axis] - maximum) < 1e-5, axis=1)
    return outer


def rgba(image):
    converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(converted.bits(), dtype=np.uint8).reshape(converted.height(), converted.bytesPerLine())[:, :converted.width() * 4].reshape(converted.height(), converted.width(), 4).copy()


def test_fast_solid_and_xray_preserve_buried_passage_visibility():
    project = model.Project(block=model.Block(60, 50, 40), bores=[model.Bore("Hidden cross drilling", "FRONT", 30, 20, [model.Step(10, 35)])])
    result = geometry.build_model(project)
    triangles = result.triangles
    before = triangles.copy()
    projected = project_from_top(triangles)
    before_projection = projected.copy()
    light = np.full(len(triangles), 0.8)
    outer = outer_mask(triangles, project.block)
    caps = np.zeros(len(triangles), dtype=bool)
    solid = interaction_image(triangles, projected, light, 600, 500, "Solid", outer, caps)
    xray = interaction_image(triangles, projected, light, 600, 500, "X-ray", outer, caps)
    x, y = 30 * 7 + 90, 500 - 75 - 20 * 7
    skin = solid.pixelColor(x, y)
    wall = xray.pixelColor(x, y)
    assert skin.alpha() == 255 and skin.red() > 80
    assert wall.green() > wall.red() * 1.8 and wall.blue() > wall.red() * 2
    assert 50 < wall.alpha() < 255
    np.testing.assert_array_equal(triangles, before)
    np.testing.assert_array_equal(projected, before_projection)


def test_fast_section_preview_colors_material_and_keeps_the_through_void():
    project = model.Project(block=model.Block(60, 50, 20), bores=[model.Bore("Through", "TOP", 30, 25, [model.Step(10, 20)], through=True)])
    result = geometry.build_model(project)
    triangles = result.triangles
    cap = np.all(np.abs(triangles[:, :, 2] - 20) < 1e-5, axis=1)
    image = interaction_image(triangles, project_from_top(triangles), np.ones(len(triangles)), 600, 500, "Solid", outer_mask(triangles, project.block), cap)
    material = image.pixelColor(10 * 7 + 90, 500 - 75 - 10 * 7)
    hole = image.pixelColor(30 * 7 + 90, 500 - 75 - 25 * 7)
    assert material.red() > material.green() > material.blue()
    assert material.red() - material.blue() > 60
    assert material.alpha() == 255 and hole.alpha() == 0


def test_fast_preview_sorts_overlapping_visible_triangles_by_depth():
    # Original triangular display primitives isolate ordering independently of
    # a depth buffer: the near warm cap must overwrite the farther blue face.
    projected = np.array([[[20, 20, 8], [20, 80, 8], [80, 20, 8]], [[20, 20, 2], [20, 80, 2], [80, 20, 2]]], dtype=float)
    image = interaction_image(projected.copy(), projected, np.ones(2), 100, 100, "Solid", np.zeros(2, dtype=bool), np.array([True, False]))
    color = image.pixelColor(35, 35)
    assert color.red() > color.blue() + 60
    reversed_image = interaction_image(projected[::-1].copy(), projected[::-1], np.ones(2), 100, 100, "Solid", np.zeros(2, dtype=bool), np.array([False, True]))
    np.testing.assert_array_equal(rgba(image), rgba(reversed_image))


def test_fast_preview_rejects_invalid_inputs_and_accepts_empty_display():
    empty = np.empty((0, 3, 3))
    image = interaction_image(empty, empty, np.empty(0), 100, 80, "Solid", np.empty(0, bool), np.empty(0, bool))
    assert image.size().width() == 100 and image.pixelColor(50, 40).alpha() == 0
    with pytest.raises(ValueError):
        interaction_image(empty, empty, np.empty(0), 0, 80, "Solid", np.empty(0, bool), np.empty(0, bool))
    with pytest.raises(ValueError):
        interaction_image(empty, empty, np.empty(0), 100, 80, "Unknown", np.empty(0, bool), np.empty(0, bool))
    with pytest.raises(ValueError):
        interaction_image(np.zeros((1, 3, 3)), np.full((1, 3, 3), np.nan), np.ones(1), 100, 80, "Solid", np.zeros(1, bool), np.zeros(1, bool))
