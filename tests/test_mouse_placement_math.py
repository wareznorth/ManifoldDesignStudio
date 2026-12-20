"""Placement uses continuous stock-face coordinates, independent of hole meshes."""
import math

import numpy as np
import pytest

from manifold_studio.model import Block
from manifold_studio.mouse_placement import intersect_face, pick_face, screen_ray


def camera(yaw, elevation, *, scale=3.2, offset=(427, 283), center=(60, 40, 25)):
    yaw, elevation = math.radians(yaw), math.radians(elevation)
    eye = np.array([math.cos(elevation) * math.cos(yaw),
                    math.cos(elevation) * math.sin(yaw), math.sin(elevation)])
    right = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
    up = np.cross(eye, right)
    return np.array([right, up, eye]), np.array(center), scale, np.array(offset)


def project(camera, point):
    basis, center, scale, offset = camera
    transformed = (np.asarray(point) - center) @ basis.T
    return offset + transformed[:2] * (scale, -scale)


@pytest.mark.parametrize("face,yaw,elevation,point,uv", [
    ("TOP", -90, 90, (31, 27, 50), (31, 27)),
    ("BOTTOM", -90, -90, (31, 27, 0), (31, 27)),
    ("FRONT", -90, 0, (31, 0, 17), (31, 17)),
    ("BACK", 90, 0, (31, 80, 17), (31, 17)),
    ("LEFT", 180, 0, (0, 27, 17), (27, 17)),
    ("RIGHT", 0, 0, (120, 27, 17), (27, 17)),
])
def test_all_faces_roundtrip_to_unmirrored_model_coordinates(face, yaw, elevation, point, uv):
    block = Block()
    view = camera(yaw, elevation)
    pixel = project(view, point)
    hit = pick_face(block, view, pixel)
    locked = intersect_face(block, face, view, pixel)
    assert hit == locked
    assert hit.face == face and hit.inside
    assert (hit.u, hit.v) == pytest.approx(uv, abs=1e-8)
    assert hit.point == pytest.approx(point, abs=1e-8)


@pytest.mark.parametrize("point,face", [
    ((60, 40, 50), "TOP"), ((60, 0, 25), "FRONT"), ((120, 40, 25), "RIGHT"),
])
def test_isometric_picks_nearest_visible_stock_skin(point, face):
    view = camera(-55, 30)
    hit = pick_face(Block(), view, project(view, point))
    assert hit.face == face
    assert hit.point == pytest.approx(point, abs=1e-8)


def test_locked_face_does_not_switch_when_pointer_crosses_projected_edge():
    view = camera(-55, 30)
    # On the isometric image, this pixel belongs to the visible RIGHT face.
    pixel = project(view, (120, 40, 25))
    assert pick_face(Block(), view, pixel).face == "RIGHT"
    hit = intersect_face(Block(), "TOP", view, pixel)
    assert hit.face == "TOP"
    assert not hit.inside  # Projected motion stays on its chosen infinite plane.
    assert hit.point[2] == 50


def test_outside_pointer_is_not_clamped_to_valid_stock_coordinates():
    view = camera(-90, 90)
    pixel = project(view, (-2, 40, 50))
    assert pick_face(Block(), view, pixel) is None
    hit = intersect_face(Block(), "TOP", view, pixel)
    assert not hit.inside
    assert hit.u == pytest.approx(-2)


@pytest.mark.parametrize("point", [(0, 0, 50), (120, 80, 50), (0, 80, 50)])
def test_exact_face_edges_remain_selectable(point):
    view = camera(-90, 90)
    hit = pick_face(Block(), view, project(view, point))
    assert hit.face == "TOP" and hit.inside
    assert hit.point == pytest.approx(point, abs=1e-8)


def test_edge_on_selected_plane_is_unavailable_instead_of_jumping():
    view = camera(-90, 0)
    pixel = project(view, (40, 0, 20))
    assert intersect_face(Block(), "TOP", view, pixel) is None
    assert pick_face(Block(), view, pixel).face == "FRONT"


def test_three_face_corner_has_stable_tie_breaking():
    view = camera(-55, 30)
    pixel = project(view, (120, 0, 50))
    assert pick_face(Block(), view, pixel).face == "TOP"


def test_plane_behind_ray_origin_is_not_a_valid_intersection():
    view = camera(-55, 30)
    # This extreme pixel puts the ray below the stock and points further down.
    assert intersect_face(Block(), "TOP", view, view[3] + (0, 10000)) is None


def test_pan_zoom_and_camera_center_do_not_change_geometric_position():
    block = Block(180, 65, 45)
    point = (127, 28, 45)
    for scale, offset, center in ((0.2, (-125, 600), (90, 32.5, 22.5)),
                                 (17, (1500, -200), (3000, -4000, 1000))):
        view = camera(-55, 30, scale=scale, offset=offset, center=center)
        hit = pick_face(block, view, project(view, point))
        assert hit.face == "TOP" and hit.inside
        assert hit.point == pytest.approx(point, abs=1e-7)


def test_screen_ray_reprojects_to_requested_pixel_and_points_away_from_viewer():
    view = camera(-55, 30)
    pixel = (527, 128)
    origin, direction = screen_ray(view, pixel, front_distance=200)
    assert direction == pytest.approx(-view[0][2])
    assert np.linalg.norm(direction) == pytest.approx(1)
    assert project(view, origin) == pytest.approx(pixel)
    assert project(view, origin + direction * 10000) == pytest.approx(pixel)
    assert np.dot(origin - view[1], view[0][2]) == pytest.approx(200)


@pytest.mark.parametrize("pixel", [(math.nan, 20), (20, math.inf), (20,), (1, 2, 3)])
def test_nonfinite_or_malformed_pointer_is_rejected(pixel):
    with pytest.raises(ValueError):
        pick_face(Block(), camera(-55, 30), pixel)


def test_invalid_camera_stock_and_face_are_rejected():
    view = camera(-55, 30)
    with pytest.raises(ValueError):
        pick_face(Block(width=0), view, (200, 200))
    with pytest.raises(ValueError):
        pick_face(Block(), (np.zeros((3, 3)), view[1], view[2], view[3]), (200, 200))
    with pytest.raises(ValueError):
        intersect_face(Block(), "WRONG", view, (200, 200))
