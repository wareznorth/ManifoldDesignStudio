"""Official SDK camera poses and extents match the viewport's actual pixels."""
import math
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QWheelEvent
from PySide6.QtWidgets import QApplication

from manifold_studio.model import Block
from manifold_studio.viewport import ManifoldViewport


@pytest.fixture(scope="session")
def sdk_camera_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def view(sdk_camera_app, monkeypatch):
    widget = ManifoldViewport()
    widget.resize(640, 480)
    widget.block = Block(120, 80, 50)
    widget.result = SimpleNamespace(triangles=np.array([[[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]]))
    widget.yaw, widget.elevation, widget.roll = .37, -.22, .7
    widget.zoom = 1.8
    widget.pan[:] = [23, -11]
    widget._test_frames = []
    monkeypatch.setattr(widget, "_queue_render", lambda delay=25: widget._test_frames.append(delay))
    yield widget
    widget._timer.stop()
    widget._settle_timer.stop()
    widget.close()
    widget.deleteLater()


def matrix(widget):
    # SDK's native default is column-major, using column-vector transforms.
    return np.array(widget.sdk_camera_matrix()).reshape(4, 4, order="F")


def snapshot(widget):
    return (widget.yaw, widget.elevation, widget.roll, widget.zoom, *widget.pan,
            widget._sdk_camera_distance, *widget._sdk_view_center,
            widget._sdk_depth_extents)


def sdk_pixels(widget, points):
    homogeneous = np.column_stack((points, np.ones(len(points))))
    local = (np.linalg.inv(matrix(widget)) @ homogeneous.T).T
    left, bottom, _, right, top, _ = widget.sdk_view_extents()
    return np.column_stack(((local[:, 0] - left) * widget.width() / (right - left),
                            (top - local[:, 1]) * widget.height() / (top - bottom)))


def rotation(axis, angle):
    axis = np.array(axis, dtype=float)
    axis /= np.linalg.norm(axis)
    x, y, z = axis
    cross = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    return np.eye(3) + math.sin(angle) * cross + (1 - math.cos(angle)) * (cross @ cross)


def test_sdk_pose_and_projection_reproduce_rolled_panned_view_pixels(view):
    points = np.array([[x, y, z] for x in (0, 120) for y in (0, 80) for z in (0, 50)])
    np.testing.assert_allclose(sdk_pixels(view, points), view._project(points)[:, :2], atol=1e-10)
    np.testing.assert_allclose(matrix(view)[:3, :3].T @ matrix(view)[:3, :3], np.eye(3), atol=1e-14)


def test_set_camera_pose_preserves_physical_scale_and_pivot_projection(view):
    before, box = matrix(view), view.sdk_view_extents()
    scale = view._camera()[2]
    center = np.array([60., 40., 25.])
    center_pixel = view._project([center])[0, :2]
    transform = np.eye(4)
    transform[:3, :3] = rotation([1, 2, -1], .8)
    transform[:3, 3] = center - transform[:3, :3] @ center
    proposed = transform @ before
    assert view.set_sdk_camera_matrix(proposed.ravel(order="F"))
    np.testing.assert_allclose(matrix(view), proposed, atol=1e-10)
    assert view._camera()[2] == pytest.approx(scale, rel=1e-12)
    np.testing.assert_allclose(view.sdk_view_extents(), box, atol=1e-10)
    np.testing.assert_allclose(view._project([center])[0, :2], center_pixel, atol=1e-10)


def test_set_extents_zoom_keeps_camera_origin_and_offcenter_rectangle(view):
    pose = matrix(view)
    old = view.sdk_view_extents()
    half_width, half_height = (old[3] - old[0]) / 4, (old[4] - old[1]) / 4
    proposed = (3 - half_width, -5 - half_height, -17.,
                3 + half_width, -5 + half_height, 241.)
    assert view.set_sdk_view_extents(proposed)
    np.testing.assert_allclose(matrix(view), pose, atol=1e-10)
    np.testing.assert_allclose(view.sdk_view_extents(), proposed, atol=1e-10)
    points = np.array([[10, 20, 0], [80, 50, 25], [40, 10, 50]])
    np.testing.assert_allclose(sdk_pixels(view, points), view._project(points)[:, :2], atol=1e-10)


def test_pose_and_extents_callback_order_produces_the_same_camera(view, sdk_camera_app):
    other = ManifoldViewport()
    other.resize(view.size())
    other.block = view.block
    other._queue_render = lambda *_: None
    other.yaw, other.elevation, other.roll = view.yaw, view.elevation, view.roll
    other.zoom, other.pan[:] = view.zoom, view.pan
    pose = matrix(view)
    pose[:3, :3] = rotation([2, -1, 3], 1.1) @ pose[:3, :3]
    pose[:3, 3] += [20, -15, 8]
    box = view.sdk_view_extents()
    extents = tuple(1.5 * value if index in (0, 1, 3, 4) else value for index, value in enumerate(box))
    try:
        assert view.set_sdk_camera_matrix(pose.ravel(order="F"))
        assert view.set_sdk_view_extents(extents)
        assert other.set_sdk_view_extents(extents)
        assert other.set_sdk_camera_matrix(pose.ravel(order="F"))
        np.testing.assert_allclose(matrix(view), matrix(other), atol=1e-10)
        np.testing.assert_allclose(view.sdk_view_extents(), other.sdk_view_extents(), atol=1e-10)
        points = np.array([[0, 0, 0], [120, 80, 50], [60, 40, 25]])
        np.testing.assert_allclose(view._project(points), other._project(points), atol=1e-10)
    finally:
        other._settle_timer.stop()
        other.close()
        other.deleteLater()


@pytest.mark.parametrize("angle", [0., math.pi / 2, -math.pi / 2, math.pi, 2.9, -3.1])
def test_sdk_rotations_roundtrip_through_view_poles(view, angle):
    proposed = np.eye(4)
    proposed[:3, :3] = rotation([1, 0, 0], angle)
    proposed[:3, 3] = [60, -150, 80]
    scale = view._camera()[2]
    assert view.set_sdk_camera_matrix(proposed.ravel(order="F"))
    np.testing.assert_allclose(matrix(view), proposed, atol=1e-10)
    assert view._camera()[2] == pytest.approx(scale)


def test_sdk_coordinate_system_and_front_orientation_agree(view):
    coordinates = np.array(view.sdk_coordinate_system_matrix()).reshape(4, 4, order="F")
    front = np.array(view.sdk_front_view_matrix()).reshape(4, 4, order="F")
    np.testing.assert_array_equal(coordinates @ [2, 3, 4, 1], [2, 4, -3, 1])
    np.testing.assert_array_equal(coordinates @ front, np.eye(4))
    assert np.linalg.det(coordinates[:3, :3]) == 1


def test_sdk_model_extents_follow_the_displayed_source_bounds(view):
    assert view.sdk_model_extents() == (0., 0., 0., 120., 80., 50.)
    view.source_bounds = (-20, -70, 5, 60, 10, 85)
    assert view.sdk_model_extents() == (-20., -70., 5., 60., 10., 85.)


@pytest.mark.parametrize("bad", ["size", "nan", "scale", "reflection", "projective", "translation"])
def test_invalid_sdk_poses_are_transactionally_rejected(view, bad):
    proposed = matrix(view)
    if bad == "size":
        values = [0.] * 15
    else:
        if bad == "nan":
            proposed[0, 0] = float("nan")
        elif bad == "scale":
            proposed[:3, 0] *= 2
        elif bad == "reflection":
            proposed[:3, 0] *= -1
        elif bad == "projective":
            proposed[3, 0] = .1
        else:
            proposed[0, 3] = 1e13
        values = proposed.ravel(order="F")
    before = snapshot(view)
    assert not view.set_sdk_camera_matrix(values)
    assert snapshot(view) == before
    assert not view._test_frames


@pytest.mark.parametrize("bad", [
    (0, 0, 0, 0, 10, 100),
    (10, 0, 0, 0, 10, 100),
    (0, 0, 0, 10, 10, 100),
    (0, 0, 100, 10, 7.5, 0),
    (0, 0, 0, float("nan"), 10, 100),
    (0, 0, 0, 10, 7.5),
])
def test_invalid_sdk_extents_are_transactionally_rejected(view, bad):
    before = snapshot(view)
    assert not view.set_sdk_view_extents(bad)
    assert snapshot(view) == before
    assert not view._test_frames


def test_sdk_updates_keep_meshes_and_result_identity(view):
    result, triangles = view.result, view.result.triangles.copy()
    cache = object()
    view._mesh_cache = cache
    pose = matrix(view)
    pose[:3, 3] += [12, -8, 5]
    assert view.set_sdk_camera_matrix(pose.ravel(order="F"))
    box = view.sdk_view_extents()
    assert view.set_sdk_view_extents(tuple(value * 1.1 if i in (0, 1, 3, 4) else value for i, value in enumerate(box)))
    assert view.result is result and view._mesh_cache is cache
    np.testing.assert_array_equal(result.triangles, triangles)
    assert view._test_frames == [0, 0]


def test_dragged_feature_blocks_both_sdk_camera_writes(view):
    view._direct_drag = True
    before = snapshot(view)
    assert not view.set_sdk_camera_matrix(view.sdk_camera_matrix())
    assert not view.set_sdk_view_extents(view.sdk_view_extents())
    assert snapshot(view) == before


def test_fit_and_preset_clear_sdk_frustum_offsets(view):
    basis = view._basis().copy()
    box = view.sdk_view_extents()
    shifted = (box[0] + 3, box[1] - 4, box[2], box[3] + 3, box[4] - 4, box[5])
    assert view.set_sdk_view_extents(shifted)
    view.fit_view()
    np.testing.assert_allclose(view._basis(), basis, atol=1e-14)
    assert view.zoom == 1
    np.testing.assert_array_equal(view.pan, [0, 0])
    np.testing.assert_array_equal(view._sdk_view_center, [0, 0])
    view.set_view("Front")
    assert view.roll == 0 and view._sdk_camera_distance is None


def test_set_model_fit_preserves_the_entire_camera_orientation(view):
    basis = view._basis().copy()
    view.set_model(view.result, view.block, fit=True)
    np.testing.assert_allclose(view._basis(), basis, atol=1e-14)
    assert view.zoom == 1
    np.testing.assert_array_equal(view.pan, [0, 0])


def test_sdk_pivot_changes_only_the_overlay_and_copies_the_point(view, monkeypatch):
    overlays = []
    monkeypatch.setattr(view, "_request_overlay", lambda: overlays.append(True))
    result, triangles = view.result, view.result.triangles.copy()
    cache = object()
    view._mesh_cache = cache
    before = snapshot(view)
    point = np.array([65., 30., 20.])
    assert view.set_sdk_pivot(point, True)
    point[:] = 0
    assert view._sdk_pivot_point == (65., 30., 20.)
    assert view._sdk_pivot_visible
    assert view.set_sdk_pivot([65, 30, 20], True)
    assert overlays == [True]
    assert snapshot(view) == before
    assert view.result is result and view._mesh_cache is cache
    np.testing.assert_array_equal(view.result.triangles, triangles)
    assert view._test_frames == []
    assert view.set_sdk_pivot(None, False)
    assert view._sdk_pivot_point is None and not view._sdk_pivot_visible
    assert overlays == [True, True]


@pytest.mark.parametrize("point", [[1, 2], [1, 2, 3, 4], [1, float("nan"), 3],
                                   [1, 2, 1e13], ["invalid", 2, 3]])
def test_sdk_pivot_rejects_invalid_points_without_overlay_changes(view, monkeypatch, point):
    assert view.set_sdk_pivot([60, 40, 25], True)
    overlays = []
    monkeypatch.setattr(view, "_request_overlay", lambda: overlays.append(True))
    assert not view.set_sdk_pivot(point, False)
    assert view._sdk_pivot_point == (60., 40., 25.) and view._sdk_pivot_visible
    assert not overlays and not view._test_frames


def pivot_pixels(view):
    image = QImage(view.size(), QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    view._paint_sdk_pivot(painter)
    painter.end()
    pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(view.height(), image.bytesPerLine())
    rgba = pixels[:, :view.width() * 4].reshape(view.height(), view.width(), 4)
    return rgba.copy()


def test_sdk_pivot_marker_tracks_camera_projection_and_visibility(view):
    point = [75, 30, 27]
    assert view.set_sdk_pivot(point, True)
    centers = []
    for _ in range(2):
        projected = view._project([point])[0, :2]
        pixels = pivot_pixels(view)
        y, x = np.nonzero(pixels[:, :, 3])
        assert len(x) > 30
        np.testing.assert_allclose([np.mean(x) + .5, np.mean(y) + .5], projected, atol=.6)
        # Include the pen cap and antialiased fringe around the eight-pixel arms.
        assert np.max(np.abs(x + .5 - projected[0])) <= 10
        assert np.max(np.abs(y + .5 - projected[1])) <= 10
        strongest = np.argmax(pixels[y, x, 3])
        np.testing.assert_allclose(pixels[y[strongest], x[strongest], :3], [88, 213, 206], atol=1)
        centers.append(projected)
        view.pan += [35, -20]
        view.roll += .5
    assert np.linalg.norm(centers[0] - centers[1]) > 10
    assert view.set_sdk_pivot(point, False)
    assert not pivot_pixels(view)[:, :, 3].any()
    assert not view._test_frames


def test_mouse_wheel_does_not_snap_fit_relative_sdk_zoom_to_old_limit(view):
    view.fit_view()
    box = view.sdk_view_extents()
    tight = tuple(value / 50 if i in (0, 1, 3, 4) else value for i, value in enumerate(box))
    assert view.set_sdk_view_extents(tight)
    assert view.zoom == pytest.approx(50.)
    event = QWheelEvent(QPointF(100, 100), QPointF(100, 100), QPoint(), QPoint(0, -120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    view.wheelEvent(event)
    assert view.zoom == pytest.approx(50. * math.exp(-.12))
