"""The native CAD camera must preserve screen placement and SDK navigation."""
from __future__ import annotations

import math
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from OCP.Graphic3d import Graphic3d_Camera
from OCP.gp import gp_Pnt
from PySide6.QtWidgets import QApplication

from manifold_studio.cad_viewport import configure_camera
from manifold_studio.model import Block
from manifold_studio.viewport import ManifoldViewport


def rotation(axis, angle):
    axis = np.asarray(axis, dtype=float)
    axis /= np.linalg.norm(axis)
    x, y, z = axis
    skew = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    return np.eye(3) + math.sin(angle) * skew + (1 - math.cos(angle)) * (skew @ skew)


def camera_pixels(camera, points, width, height):
    projected = np.array([camera.Project(gp_Pnt(*map(float, point))).Coord() for point in points])
    return np.column_stack(((1 + projected[:, 0]) * width / 2,
                            (1 - projected[:, 1]) * height / 2))


@pytest.mark.parametrize("size", [(1280, 720), (720, 1280), (640, 640), (1800, 300)])
@pytest.mark.parametrize("basis", [np.eye(3), rotation([1, 2, -1], .92),
                                   rotation([0, 1, 0], math.pi / 2) @ rotation([0, 0, 1], 1.13)])
@pytest.mark.parametrize("scale", [.25, 3.2, 25.])
def test_native_camera_reproduces_world_to_pixel_projection(size, basis, scale):
    width, height = size
    center = np.array([60., 40., 25.])
    offset = np.array([width / 2 + 47.3, height / 2 - 83.7])
    points = np.array([[x, y, z] for x in (0., 60., 120.)
                       for y in (0., 40., 80.) for z in (0., 25., 50.)])
    calls = []

    def current_camera(w, h):
        calls.append((w, h))
        return basis, center, scale, offset

    controller = SimpleNamespace(_camera=current_camera,
                                 _stock_bounds=lambda: (np.zeros(3), np.array([120., 80., 50.])))
    camera = Graphic3d_Camera()
    configure_camera(camera, controller, width, height)
    expected = np.column_stack(((points - center) @ basis[0] * scale + offset[0],
                                 -(points - center) @ basis[1] * scale + offset[1]))
    np.testing.assert_allclose(camera_pixels(camera, points, width, height), expected, atol=1e-9)
    dimensions = camera.ViewDimensions()
    np.testing.assert_allclose([dimensions.X(), dimensions.Y()], [width / scale, height / scale], atol=1e-9)
    assert camera.ProjectionType() == Graphic3d_Camera.Projection_Orthographic
    assert calls == [(width, height)]
    # The renderer is a consumer of camera data, not another navigation owner.
    np.testing.assert_array_equal(center, [60., 40., 25.])
    np.testing.assert_array_equal(offset, [width / 2 + 47.3, height / 2 - 83.7])


@pytest.fixture(scope="session")
def camera_app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("size", [(1060, 720), (520, 900)])
def test_native_camera_matches_viewport_after_sdk_pose_and_offcenter_zoom(camera_app, size, monkeypatch):
    view = ManifoldViewport()
    view.resize(*size)
    view.block = Block(120, 80, 50)
    monkeypatch.setattr(view, "_queue_render", lambda *_: None)
    try:
        view.yaw, view.elevation, view.roll = .37, -.22, .71
        view.pan[:] = [37, -21]
        view.zoom = 1.8
        pose = np.array(view.sdk_camera_matrix()).reshape(4, 4, order="F")
        transform = np.eye(4)
        transform[:3, :3] = rotation([2, -1, 3], 1.1)
        transform[:3, 3] = [11, -7, 5]
        assert view.set_sdk_camera_matrix((transform @ pose).ravel(order="F"))
        box = view.sdk_view_extents()
        qx, qy = 3.5, -4.2
        proposed = (box[0] / 1.7 + qx, box[1] / 1.7 + qy, box[2],
                    box[3] / 1.7 + qx, box[4] / 1.7 + qy, box[5])
        assert view.set_sdk_view_extents(proposed)
        camera = Graphic3d_Camera()
        configure_camera(camera, view, view.width(), view.height())
        points = np.array([[x, y, z] for x in (0., 120.) for y in (0., 80.) for z in (0., 50.)])
        np.testing.assert_allclose(camera_pixels(camera, points, view.width(), view.height()),
                                   view._project(points)[:, :2], atol=1e-9)
        np.testing.assert_allclose(np.array(view.sdk_camera_matrix()).reshape(4, 4, order="F"),
                                   transform @ pose, atol=1e-10)
    finally:
        view._timer.stop()
        view._settle_timer.stop()
        view.close()
        view.deleteLater()
