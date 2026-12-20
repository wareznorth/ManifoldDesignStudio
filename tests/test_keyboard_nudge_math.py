"""Screen-relative keys retain exact face constraints and physical distance."""
import math

import numpy as np
import pytest

from manifold_studio.keyboard_nudge import face_delta


FACE_AXES = {"TOP": (0, 1), "BOTTOM": (0, 1), "FRONT": (0, 2),
             "BACK": (0, 2), "LEFT": (1, 2), "RIGHT": (1, 2)}
FACE_CAMERAS = {
    "TOP": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "BOTTOM": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
    "FRONT": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "BACK": ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
    "LEFT": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
    "RIGHT": ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
}


def check_movement(face, basis, dx, dy, distance):
    du, dv = face_delta(face, basis, dx, dy, distance)
    displacement = np.zeros(3)
    u_axis, v_axis = FACE_AXES[face]
    displacement[u_axis], displacement[v_axis] = du, dv
    assert np.linalg.norm(displacement) == pytest.approx(distance, abs=1e-10)
    assert displacement[3 - u_axis - v_axis] == 0
    screen = np.asarray(basis)[:2] @ displacement
    requested = np.array((dx, dy))
    assert np.dot(screen, requested) > 0
    assert screen[0] * dy - screen[1] * dx == pytest.approx(0, abs=1e-10)


@pytest.mark.parametrize("face", FACE_AXES)
@pytest.mark.parametrize("roll", (0., .7, math.pi / 2, -2.1))
@pytest.mark.parametrize("dx,dy", ((-1, 0), (1, 0), (0, 1), (0, -1)))
def test_all_face_views_and_rolls_move_in_the_requested_screen_direction(face, roll, dx, dy):
    basis = np.array(FACE_CAMERAS[face], dtype=float)
    c, s = math.cos(roll), math.sin(roll)
    right, up = basis[:2].copy()
    basis[0], basis[1] = c * right + s * up, -s * right + c * up
    check_movement(face, basis, dx, dy, .1)


@pytest.mark.parametrize("face", FACE_AXES)
@pytest.mark.parametrize("dx,dy", ((-1, 0), (1, 0), (0, 1), (0, -1)))
def test_oblique_view_uses_both_face_coordinates_without_camera_dependent_step_size(face, dx, dy):
    basis = np.array(((.8, .6, 0), (-.36, .48, .8), (.48, -.64, .6)))
    check_movement(face, basis, dx, dy, 10.)


@pytest.mark.parametrize("face,basis", [
    ("TOP", FACE_CAMERAS["RIGHT"]),
    ("FRONT", FACE_CAMERAS["TOP"]),
    ("LEFT", FACE_CAMERAS["FRONT"]),
])
def test_edge_on_face_is_rejected_instead_of_amplifying_movement(face, basis):
    with pytest.raises(ValueError):
        face_delta(face, basis, 1, 0, 1.)
