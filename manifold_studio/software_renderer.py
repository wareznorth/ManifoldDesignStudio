"""Fast, approximate interaction images for the CPU viewport fallback.

Triangles are painter-sorted during a drag; final stationary images continue to
use the accurate depth-buffered renderer. No geometry or project is modified.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter


_LEVELS = 32
_SOLID = tuple(QBrush(QColor(*(int(component * level / (_LEVELS - 1)) for component in (167, 186, 207)))) for level in range(_LEVELS))
_CAP = tuple(QBrush(QColor(*(int(component * (0.8 + 0.2 * level / (_LEVELS - 1))) for component in (228, 171, 108)))) for level in range(_LEVELS))
_XRAY_INNER = tuple(QBrush(QColor(int(65 * (0.62 + 0.38 * level / (_LEVELS - 1))), int(183 * (0.62 + 0.38 * level / (_LEVELS - 1))), int(224 * (0.62 + 0.38 * level / (_LEVELS - 1))), 110)) for level in range(_LEVELS))
_XRAY_OUTER = QBrush(QColor(125, 151, 181, 16))
_XRAY_CAP = QBrush(QColor(228, 170, 106, 145))


def interaction_image(triangles, projected, illumination, width, height, render_mode, outer_mask, cap_mask):
    """Paint a responsive mesh preview without a Python per-pixel depth buffer.

    ``projected`` follows the viewport convention: screen X/Y with larger Z
    nearer the viewer. Its front-facing triangles have clockwise screen winding.
    Solid mode culls back faces; X-ray keeps all internal walls and only culls
    rear outer stock skin. Original transparent stock and warm cap colors remain.
    """
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError("Interaction image dimensions must be positive.")
    if render_mode not in ("Solid", "X-ray"):
        raise ValueError("Render mode must be Solid or X-ray.")
    world = np.asarray(triangles)
    screen = np.asarray(projected, dtype=np.float64)
    if world.ndim != 3 or world.shape[1:] != (3, 3) or screen.shape != world.shape:
        raise ValueError("Triangles and projected triangles must have matching N×3×3 shapes.")
    count = len(screen)
    light = np.asarray(illumination, dtype=np.float64)
    outer = np.asarray(outer_mask, dtype=bool)
    caps = np.asarray(cap_mask, dtype=bool)
    if light.shape != (count,) or outer.shape != (count,) or caps.shape != (count,):
        raise ValueError("Illumination and triangle masks must have one value per triangle.")
    if not np.isfinite(screen).all() or not np.isfinite(light).all():
        raise ValueError("Projected coordinates and illumination must be finite.")
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    if count == 0:
        return image
    x, y = screen[:, :, 0], screen[:, :, 1]
    area = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (y[:, 1] - y[:, 0]) * (x[:, 2] - x[:, 0])
    visible = (np.abs(area) > 0.05) & (x.max(axis=1) >= 0) & (x.min(axis=1) < width) & (y.max(axis=1) >= 0) & (y.min(axis=1) < height)
    if render_mode == "Solid":
        visible &= area < 0
    else:
        visible &= (~outer) | (area < 0)
    indices = np.flatnonzero(visible)
    indices = indices[np.argsort(screen[indices, :, 2].mean(axis=1), kind="stable")]
    levels = np.clip(np.rint(light * (_LEVELS - 1)), 0, _LEVELS - 1).astype(np.intp)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)
    # Reuse the three point wrappers rather than allocating a polygon and three
    # QPointF wrappers for every triangle of every mouse-move frame.
    a, b, c = QPointF(), QPointF(), QPointF()
    points = (a, b, c)
    ax, ay, bx, by, cx, cy = a.setX, a.setY, b.setX, b.setY, c.setX, c.setY
    draw, set_brush = painter.drawConvexPolygon, painter.setBrush
    previous_brush = None
    try:
        for index in indices:
            level = levels[index]
            if render_mode == "Solid":
                brush = _CAP[level] if caps[index] else _SOLID[level]
            else:
                brush = _XRAY_CAP if caps[index] else _XRAY_OUTER if outer[index] else _XRAY_INNER[level]
            if brush is not previous_brush:
                set_brush(brush)
                previous_brush = brush
            triangle = screen[index]
            ax(triangle[0, 0]); ay(triangle[0, 1])
            bx(triangle[1, 0]); by(triangle[1, 1])
            cx(triangle[2, 0]); cy(triangle[2, 1])
            draw(points)
    finally:
        painter.end()
    return image
