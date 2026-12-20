"""Screen-directed, fixed-distance movements constrained to a feature's face."""
from __future__ import annotations

import math
import numpy as np


def face_delta(face, basis, dx, dy, distance):
    """Return face-coordinate deltas whose screen projection follows an arrow.

    Screen Y points upward here. Normalize in the face plane so the requested
    distance remains a physical millimetre distance after orbiting or rolling.
    """
    axes = {
        "TOP": (0, 1), "BOTTOM": (0, 1),
        "FRONT": (0, 2), "BACK": (0, 2),
        "LEFT": (1, 2), "RIGHT": (1, 2),
    }
    if face not in axes or (dx, dy) not in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        raise ValueError("A face and one arrow direction are required.")
    if not math.isfinite(distance) or not 0 < distance <= 1000:
        raise ValueError("The movement distance must be positive and finite.")
    basis = np.asarray(basis, dtype=float)
    if basis.shape != (3, 3) or not np.isfinite(basis).all():
        raise ValueError("A finite camera basis is required.")
    projection = basis[:2, axes[face]]
    if abs(float(np.linalg.det(projection))) < 1e-4:
        raise ValueError("The selected face is edge-on. Rotate the view toward it to move with arrows.")
    delta = np.linalg.solve(projection, (dx, dy))
    delta *= distance / np.linalg.norm(delta)
    return float(delta[0]), float(delta[1])
