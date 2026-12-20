"""Orthographic stock-face picking, independent of display meshes and CAD builds.

The camera tuple has the same format as ``ManifoldViewport._camera()``. Its
basis rows are screen right, screen up and the direction towards the viewer.
Picking uses the original stock envelope so a cavity opening cannot accidentally
select its internal floor or an opposite face through the hole.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class FaceHit:
    face: str
    u: float
    v: float
    point: tuple[float, float, float]
    inside: bool


# Plane axis, high/low bound, U axis, V axis. Opposing faces deliberately use
# the same positive world coordinates as model.face_dimensions / bore_axis.
_FACES = {
    "TOP": (2, True, 0, 1),
    "BOTTOM": (2, False, 0, 1),
    "FRONT": (1, False, 0, 2),
    "BACK": (1, True, 0, 2),
    "LEFT": (0, False, 1, 2),
    "RIGHT": (0, True, 1, 2),
}


def _camera_values(camera):
    basis, center, scale, offset = camera
    basis = np.asarray(basis, dtype=float)
    center = np.asarray(center, dtype=float)
    offset = np.asarray(offset, dtype=float)
    scale = float(scale)
    if (basis.shape != (3, 3) or center.shape != (3,) or offset.shape != (2,)
            or not all(np.all(np.isfinite(item)) for item in (basis, center, offset))
            or not math.isfinite(scale) or scale <= 0
            or not np.allclose(basis @ basis.T, np.eye(3), atol=1e-8, rtol=0)):
        raise ValueError("Picking requires a finite orthonormal camera and positive scale.")
    return basis, center, scale, offset


def screen_ray(camera, position, front_distance=10000.0):
    """Return (origin, direction) for one screen position in logical pixels.

    ``front_distance`` puts the ray origin that far towards the viewer from
    the camera's center plane. The stock helpers choose it from block bounds;
    callers using this lower-level function must put it in front of their scene.
    """
    basis, center, scale, offset = _camera_values(camera)
    pixel = np.asarray(position, dtype=float)
    distance = float(front_distance)
    if (pixel.shape != (2,) or not np.all(np.isfinite(pixel))
            or not math.isfinite(distance) or distance <= 0):
        raise ValueError("Picking requires a finite screen position and positive ray distance.")
    x, y = (pixel - offset) / scale
    origin = center + x * basis[0] - y * basis[1] + distance * basis[2]
    return origin, -basis[2].copy()


def _stock_ray(block, camera, position):
    dims = np.asarray((block.width, block.depth, block.height), dtype=float)
    if dims.shape != (3,) or not np.all(np.isfinite(dims)) or np.any(dims <= 0):
        raise ValueError("Picking requires positive, finite stock dimensions.")
    center = np.asarray(camera[1], dtype=float)
    # Every stock point lies behind this camera-aligned origin plane. This
    # also handles cameras fitted to source bounds rather than the stock.
    distance = float(np.linalg.norm(dims) + np.linalg.norm(center) + 1.0)
    origin, direction = screen_ray(camera, position, distance)
    return dims, origin, direction


def _intersect(dims, face, origin, direction):
    try:
        axis, high, u_axis, v_axis = _FACES[face]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unknown stock face {face!r}.") from exc
    denominator = float(direction[axis])
    if abs(denominator) <= 1e-10:
        return None
    plane = dims[axis] if high else 0.0
    distance = (plane - origin[axis]) / denominator
    if distance < 0:
        return None
    point = origin + distance * direction
    point[axis] = plane
    u, v = float(point[u_axis]), float(point[v_axis])
    tolerance = max(float(np.max(dims)), 1.0) * 1e-9
    inside = (-tolerance <= u <= dims[u_axis] + tolerance
              and -tolerance <= v <= dims[v_axis] + tolerance)
    if inside:
        # Suppress only floating-point edge noise; never constrain an outside
        # pointer to the edge and accidentally turn an invalid click valid.
        u = min(max(u, 0.0), float(dims[u_axis]))
        v = min(max(v, 0.0), float(dims[v_axis]))
        point[u_axis], point[v_axis] = u, v
    return FaceHit(face, u, v, tuple(float(value) for value in point), bool(inside)), distance


def intersect_face(block, face, camera, position):
    """Map the pointer onto one locked face's plane.

    Outside-plane hits retain their coordinates with ``inside=False`` so the
    caller can hide or mark the preview invalid. An edge-on plane or a plane
    behind the ray origin returns ``None``. Cavity holes never affect mapping.
    """
    dims, origin, direction = _stock_ray(block, camera, position)
    result = _intersect(dims, face, origin, direction)
    return result[0] if result is not None else None


def pick_face(block, camera, position):
    """Return the nearest visible face of the stock envelope, or ``None``.

    An exact shared edge is resolved deterministically in face-list order.
    Faces viewed edge-on cannot be selected.
    """
    dims, origin, direction = _stock_ray(block, camera, position)
    candidates = []
    for face, (axis, high, _, _) in _FACES.items():
        normal_sign = 1.0 if high else -1.0
        if normal_sign * direction[axis] >= -1e-10:
            continue
        result = _intersect(dims, face, origin, direction)
        if result is not None and result[0].inside:
            candidates.append(result)
    if not candidates:
        return None
    nearest = min(item[1] for item in candidates)
    tolerance = max(float(np.max(dims)), 1.0) * 1e-9
    return next(hit for hit, distance in candidates if distance <= nearest + tolerance)
