"""Rendering checks for real internal surfaces, hidden edges and section voids."""
import copy
import math
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from manifold_studio import geometry, model
from manifold_studio.viewport import ManifoldViewport


@pytest.fixture(scope="session")
def viewport_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture(scope="module")
def horizontal_passage():
    project = model.Project(name="Hidden horizontal passage", block=model.Block(60, 50, 40), bores=[
        model.Bore("Blind cross drilling", "FRONT", 30, 20, [model.Step(10, 35)]),
    ])
    return project, geometry.build_model(project)


@pytest.fixture
def viewport(viewport_app):
    widget = ManifoldViewport()
    widget.resize(640, 480)
    widget.show_grid = False
    widget.show_edges = False
    widget.show()
    viewport_app.processEvents()
    yield widget
    widget._timer.stop()
    widget.close()
    widget.deleteLater()
    viewport_app.processEvents()


def render(widget):
    widget._timer.stop()
    widget._render()
    assert not widget._last_error
    assert widget._image is not None


def pixel_at(widget, point):
    x, y, _ = widget._project([point], *widget._render_size)[0]
    return widget._image.pixelColor(int(x), int(y))


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return np.frombuffer(image.bits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4).copy()


def test_xray_draws_occluded_real_cavity_walls_even_without_edges(viewport, horizontal_passage):
    project, result = horizontal_passage
    viewport.set_model(result, project.block)
    viewport.set_view("Top")
    render(viewport)
    # This point lies on the horizontal cylinder's upper inner wall, under
    # 16 mm of stock. An ordinary top view must hide it behind the stock skin.
    wall = (33, 20, 24)
    assert not viewport._point_visible(wall)
    assert viewport._point_visible((33, 20, 40))
    solid = pixel_at(viewport, wall)
    assert solid.alpha() == 255 and solid.red() > 80
    outer = viewport._stock_triangle_mask(result.triangles)
    assert outer.any() and (~outer).sum() > 20
    viewport.set_render_mode("X-ray")
    render(viewport)
    internal = pixel_at(viewport, wall)
    # Cyan internal-surface fill is present without any edge overlay. Fading
    # the outer stock alone would not produce this color or this coverage.
    assert internal.green() > internal.red() * 1.8
    assert internal.blue() > internal.red() * 2
    assert 50 < internal.alpha() < 255


def test_hidden_internal_edges_are_classified_and_add_visible_xray_lines(viewport, horizontal_passage):
    project, result = horizontal_passage
    viewport.set_model(result, project.block)
    viewport.set_view("Top")
    viewport.set_render_mode("X-ray")
    render(viewport)
    hidden = [points for edge in result.edges for points, visible, stock in viewport._classified_edge_segments(edge) if not visible and not stock]
    assert hidden  # The buried blind-end circle is a real occluded edge.
    assert viewport._stock_boundary_edge(np.array([0, 0, 0]), np.array([60, 0, 0]))
    assert not viewport._stock_boundary_edge(np.array([25, 0, 20]), np.array([30, 0, 25]))
    assert not viewport._point_visible((10000, 10000, 10000))
    baseline = pixels(viewport.grab().toImage())
    viewport.show_edges = True
    with_edges = pixels(viewport.grab().toImage())
    changed_near_hidden = 0
    for points in hidden:
        x, y = np.mean(points[:, :2], axis=0).astype(int)
        if 2 <= x < viewport.width() - 2 and 2 <= y < viewport.height() - 2:
            changed_near_hidden += np.count_nonzero(np.any(baseline[y-2:y+3, x-2:x+3, :3] != with_edges[y-2:y+3, x-2:x+3, :3], axis=2))
    assert changed_near_hidden > 10


def test_warm_section_caps_preserve_a_real_through_hole(viewport):
    # This shorter valid solid is the exact lower half of the displayed stock.
    # Its top face at Z=20 is a triangulated section cap with a circular void.
    section_project = model.Project(block=model.Block(60, 50, 20), bores=[
        model.Bore("Through", "TOP", 30, 25, [model.Step(10, 20)], through=True),
    ])
    result = geometry.build_model(section_project)
    viewport.set_model(result, model.Block(60, 50, 40), cap_plane=("Z", 20))
    viewport.set_view("Top")
    render(viewport)
    caps = viewport._cap_triangle_mask(result.triangles)
    triangles = result.triangles[caps]
    areas = np.linalg.norm(np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]), axis=1) / 2
    assert areas.sum() == pytest.approx(60 * 50 - math.pi * 5 ** 2, rel=0.002)
    metal = pixel_at(viewport, (10, 10, 20))
    void = pixel_at(viewport, (30, 25, 20))
    assert metal.red() > metal.green() > metal.blue() and metal.alpha() == 255
    assert metal.red() - metal.blue() > 60
    assert void.alpha() == 0


def test_modes_cap_tint_and_selection_do_not_change_camera_or_project(viewport, horizontal_passage):
    project, result = horizontal_passage
    before_project = copy.deepcopy(model.to_dict(project))
    before_triangles = result.triangles.copy()
    volume = geometry.shape_volume(result.shape)
    viewport.set_model(result, project.block)
    viewport.yaw, viewport.elevation, viewport.zoom = 0.37, -0.22, 1.8
    viewport.pan[:] = [13, -9]
    camera = (viewport.yaw, viewport.elevation, viewport.zoom, viewport.pan.copy())
    viewport.set_render_mode("X-ray")
    render(viewport)
    viewport.set_section_plane(("Z", 20))
    render(viewport)
    viewport.set_render_mode("Solid")
    viewport.set_model(result, project.block, cap_plane=("Y", 25))
    render(viewport)
    assert (viewport.yaw, viewport.elevation, viewport.zoom) == camera[:3]
    np.testing.assert_array_equal(viewport.pan, camera[3])
    np.testing.assert_array_equal(result.triangles, before_triangles)
    assert model.to_dict(project) == before_project
    assert geometry.shape_volume(result.shape) == pytest.approx(volume)
    with pytest.raises(ValueError):
        viewport.set_render_mode("Invalid")
    with pytest.raises(ValueError):
        viewport.set_section_plane(("Q", 12))


def test_imported_cavity_selection_paints_an_entry_marker_without_steps(viewport, horizontal_passage):
    project, result = horizontal_passage
    viewport.set_model(result, project.block)
    viewport.set_view("Top")
    render(viewport)
    baseline = pixels(viewport.grab().toImage())
    imported = model.ImportedCavity("Referenced CAD", "not-read-by-viewport.step", "a" * 64, "TOP", 30, 25, frame_confirmed=True)
    assert not hasattr(imported, "steps")
    viewport.set_selected_bore(imported)
    marked = pixels(viewport.grab().toImage())
    x, y, _ = viewport._project([[30, 25, 40]])[0].astype(int)
    patch = marked[y-12:y+13, x-12:x+13, :3]
    assert np.count_nonzero((patch[:, :, 0] > 220) & (patch[:, :, 1] > 100) & (patch[:, :, 2] < 150)) > 10
    assert np.any(marked != baseline)
    imported.enabled = False
    viewport.set_selected_feature(imported, radius=5)
    np.testing.assert_array_equal(pixels(viewport.grab().toImage()), baseline)


def test_section_tint_and_void_work_in_off_center_source_coordinates(viewport):
    source = model.Project(block=model.Block(60, 50, 20), bores=[model.Bore("Hole", "TOP", 30, 25, [model.Step(10, 20)], through=True)])
    result = geometry.build_model(source)
    offset = np.array([120, -75, 32])
    display = SimpleNamespace(triangles=result.triangles + offset, edges=[edge + offset for edge in result.edges])
    viewport.set_model(display, model.Block(60, 50, 40), bounds=(120, -75, 32, 180, -25, 72), cap_plane=("Z", 52))
    viewport.set_view("Top")
    render(viewport)
    assert pixel_at(viewport, (150, -50, 52)).alpha() == 0
    metal = pixel_at(viewport, (130, -65, 52))
    assert metal.red() - metal.blue() > 60
    assert viewport._stock_triangle_mask(display.triangles).any()
