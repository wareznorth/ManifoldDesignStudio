"""Accelerated CAD display with responsive input and a CPU fallback."""
from __future__ import annotations

import math
import os
import time
from typing import Any

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget


class ManifoldViewport(QWidget):
    view_changed = Signal()
    placement_changed = Signal(str)
    placement_requested = Signal(str, float, float)
    placement_cancelled = Signal()
    feature_selected = Signal(str)
    feature_nudge_requested = Signal(int, int, float, bool)
    feature_move_started = Signal(str)
    feature_move_dropped = Signal(str, float, float)
    feature_move_cancelled = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("manifoldViewport")
        self.setMinimumSize(380, 300)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Click a cavity, then use arrow keys to move it on its face.\n"
                        "1 mm per step · Shift: 0.1 mm · Ctrl: 10 mm")
        self.result: Any = None
        self.block: Any = None
        self.selected_bore: Any = None
        self.source_bounds = None
        self.frame_marker = None
        self.scene_label = "Solid model  /  millimeters"
        self.empty_text = "Building your manifold…"
        self.yaw = math.radians(-55)
        self.elevation = math.radians(30)
        self.roll = 0.0
        self.zoom = 1.0
        self.pan = np.zeros(2)
        self._sdk_camera_distance = None
        self._sdk_view_center = np.zeros(2)
        self._sdk_depth_extents = None
        self._sdk_pivot_point = None
        self._sdk_pivot_visible = False
        self.show_edges = True
        self.show_grid = True
        self.render_mode = "Solid"
        self.cap_plane = None
        self.selection_radius = None
        self.section_preview = None
        self._gpu = None
        self._gpu_attempted = False
        self._gpu_error = ""
        self._mesh_cache = None
        self._edge_cache = None
        self._grid_world_cache = None
        self._grid_screen_cache = None
        self._interactive_frame = False
        self._interaction_active = False
        self.last_frame_ms = 0.0
        self._drag = None
        self._placement_preview = None
        self._tool_preview = None
        self.placement_face = None
        self.placement_hit = None
        self._placement_error = ""
        self._placement_pointer = None
        self._placement_press = None
        self._placement_offset = (0., 0.)
        self._feature_press = None
        self._direct_drag = False
        self._pick_project = None
        self._pick_footprints = {}
        self.pick_enabled = True
        self._image = None
        self._solid_image = None
        self._depth = None
        self._depth_tolerance = 1e-5
        self._render_size = (0, 0)
        self._last_error = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._render)
        self._settle_timer = QTimer(self)
        self._settle_timer.setSingleShot(True)
        self._settle_timer.timeout.connect(self._finish_interaction)

    def set_model(self, result, block, fit=False, bounds=None, cap_plane=None):
        previous = (id(self.result), self.source_bounds, self.cap_plane,
                    self._stock_bounds()[1].tolist() if self.block is not None else None)
        self.result, self.block = result, block
        self.source_bounds = bounds
        self.cap_plane = self._validated_plane(cap_plane)
        current = (id(result), bounds, self.cap_plane, self._stock_bounds()[1].tolist())
        if previous != current:
            self._mesh_cache = None
            self._edge_cache = None
            if self._gpu is not None:
                self._gpu.invalidate_model()
        if fit:
            self.zoom = 1.0
            self.pan[:] = 0
            self._reset_sdk_camera_frame()
        self._queue_render(0)

    def set_selected_bore(self, bore, radius=None):
        self.selected_bore = bore
        self.selection_radius = radius
        self.update()

    def set_selected_feature(self, feature, radius=None):
        self.set_selected_bore(feature, radius)

    @property
    def placement_active(self):
        return self._placement_preview is not None

    def begin_placement(self, preview):
        self.end_placement()
        self._placement_preview = preview
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.placement_changed.emit("Click a block face to choose the placement plane. Escape cancels.")
        self._request_overlay()

    def end_placement(self):
        self._placement_preview = None
        self.placement_face = self.placement_hit = None
        self._placement_pointer = self._placement_press = None
        self._placement_error = ""
        self._placement_offset = (0., 0.)
        self.cancel_feature_drag()
        self._drag = None
        self.unsetCursor()
        self._request_overlay()

    def set_pick_project(self, project, imported_footprints):
        self._pick_project = project
        self._pick_footprints = imported_footprints

    def set_tool_preview(self, preview, face, u, v):
        """Show a stationary tool without changing geometry or input mode."""
        error = preview.error_at(self.block, face, u, v) if self.block is not None else ""
        self._tool_preview = (preview, face, float(u), float(v), error)
        self._request_overlay()

    def clear_tool_preview(self):
        self._tool_preview = None
        self._request_overlay()

    def cancel_feature_drag(self):
        self._feature_press = None
        self._direct_drag = False
        self._placement_offset = (0., 0.)
        self.unsetCursor()

    def _feature_at(self, position):
        if not self.pick_enabled or self._pick_project is None or self.placement_active:
            return None
        from .feature_picking import pick_feature
        selected = self.selected_bore.id if self.selected_bore is not None else None
        return pick_feature(self._pick_project, self._camera(), (position.x(), position.y()),
                            imported_footprints=self._pick_footprints, selected_id=selected)

    def reselect_placement_face(self):
        if self.placement_active and not self._direct_drag:
            self.placement_face = None
            self._update_placement_pointer(self._placement_pointer)

    def _update_placement_pointer(self, position):
        from .mouse_placement import intersect_face, pick_face
        if not self.placement_active:
            return
        self._placement_pointer = position
        self.placement_hit = None
        if position is not None and self.block is not None:
            xy = (position.x(), position.y())
            if self.placement_face is None:
                self.placement_hit = pick_face(self.block, self._camera(), xy)
            else:
                self.placement_hit = intersect_face(self.block, self.placement_face, self._camera(), xy)
                if self.placement_hit is not None and self._placement_offset != (0., 0.):
                    from .mouse_placement import FaceHit
                    from .model import face_dimensions
                    from .placement_preview import target_frame
                    hit = self.placement_hit
                    u, v = hit.u + self._placement_offset[0], hit.v + self._placement_offset[1]
                    width, height, _ = face_dimensions(self.block, hit.face)
                    point = tuple(target_frame(self.block, hit.face, u, v)[0])
                    self.placement_hit = FaceHit(hit.face, u, v, point, 0 <= u <= width and 0 <= v <= height)
        hit = self.placement_hit
        if self.placement_face is None:
            message = f"Click to select {hit.face.title()} face. Then move and click to place." if hit else "Click a block face to choose the placement plane. Escape cancels."
            self._placement_error = ""
        elif hit is None:
            self._placement_error = "Face is edge-on. Orbit with the middle button or choose another face."
            message = self._placement_error
        else:
            self._placement_error = (self._placement_preview.error_at(self.block, hit.face, hit.u, hit.v)
                                     if hit.inside else "Move the cavity onto the selected face.")
            axes = ("X", "Y") if hit.face in ("TOP", "BOTTOM") else ("X", "Z") if hit.face in ("FRONT", "BACK") else ("Y", "Z")
            action = "Release to move. Escape cancels." if self._direct_drag else "Click to place. Escape cancels."
            message = f"{hit.face.title()}  ·  {axes[0]} {hit.u:.2f}  /  {axes[1]} {hit.v:.2f} mm  ·  " + (self._placement_error or action)
        self.placement_changed.emit(message)
        self._request_overlay()

    def set_render_mode(self, mode):
        if mode not in ("Solid", "X-ray"):
            raise ValueError("Render mode must be 'Solid' or 'X-ray'.")
        if mode != self.render_mode:
            self.render_mode = mode
            self._queue_render(0)

    @staticmethod
    def _validated_plane(plane):
        if plane is None:
            return None
        if not isinstance(plane, (tuple, list)) or len(plane) != 2:
            raise ValueError("Section plane must be (axis, position_mm) or None.")
        axis, position = str(plane[0]).upper(), float(plane[1])
        if axis not in ("X", "Y", "Z") or not math.isfinite(position):
            raise ValueError("Section plane requires X, Y, or Z and a finite position.")
        return axis, position

    def set_section_plane(self, cap_plane):
        self.cap_plane = self._validated_plane(cap_plane)
        self._mesh_cache = None
        if self._gpu is not None:
            self._gpu.invalidate_model()
        self._queue_render(0)

    def set_section_preview(self, axis, position_mm, keep_positive=False):
        axis, position = self._validated_plane((axis, position_mm))
        self.section_preview = (axis, position, bool(keep_positive))
        self._request_overlay()

    def clear_section_preview(self):
        if self.section_preview is not None:
            self.section_preview = None
            self._request_overlay()

    def _request_overlay(self):
        if self._gpu is not None:
            self._gpu.request_frame()
        else:
            self.update()

    def update(self, *args):
        super().update(*args)
        gpu = getattr(self, "_gpu", None)
        if gpu is not None:
            gpu.request_frame()

    def _ensure_gpu(self):
        if self._gpu_attempted:
            return
        self._gpu_attempted = True
        if QGuiApplication.platformName().lower() in ("offscreen", "minimal"):
            return
        if os.environ.get("MANIFOLD_STUDIO_RENDERER", "").lower() == "software":
            return
        try:
            renderer = os.environ.get("MANIFOLD_STUDIO_RENDERER", "cad").lower()
            if renderer == "opengl":
                from .gl_viewport import GLCanvas as Canvas, supports_opengl as supported
            else:
                from .cad_viewport import CADCanvas as Canvas, supports_native_cad as supported
            if supported():
                self._gpu = Canvas(self)
                self._gpu.setGeometry(self.rect())
                self._gpu.show()
        except Exception as exc:
            self._gpu_failed(str(exc))

    def _gpu_failed(self, error):
        self._gpu_error = str(error)
        if self._gpu is not None:
            self._gpu._cleanup()
            self._gpu.hide()
            self._gpu.deleteLater()
            self._gpu = None
        self._queue_render(0)

    def close_renderer(self):
        """Release native resources while Qt's drawable is still alive."""
        self._timer.stop()
        self._settle_timer.stop()
        if self._gpu is not None:
            self._gpu._cleanup()

    @property
    def renderer_info(self):
        if self._gpu is not None and self._gpu.ready:
            return dict(self._gpu.backend_info)
        return {"backend": "software", "reason": self._gpu_error}

    def showEvent(self, event):
        super().showEvent(event)
        self._ensure_gpu()

    def _finish_interaction(self):
        self._interaction_active = False
        self._queue_render(0)

    def set_frame_marker(self, origin, axis, source_u):
        self.frame_marker = (np.asarray(origin, dtype=float), np.asarray(axis, dtype=float), np.asarray(source_u, dtype=float))
        self.update()

    def fit_view(self):
        self.zoom = 1.0
        self.pan[:] = 0
        self._reset_sdk_camera_frame()
        if self.placement_active:
            self._update_placement_pointer(self._placement_pointer)
        self._queue_render(0)

    def set_view(self, name):
        views = {
            "Isometric": (-55, 30), "Top": (-90, 90),
            "Front": (-90, 0), "Right": (0, 0),
            "Back": (90, 0), "Left": (180, 0), "Bottom": (-90, -90),
        }
        yaw, elevation = views.get(name, views["Isometric"])
        self.yaw, self.elevation = math.radians(yaw), math.radians(elevation)
        self.roll = 0.0
        self.pan[:] = 0
        self._reset_sdk_camera_frame()
        if self.placement_active:
            self._update_placement_pointer(self._placement_pointer)
        self._queue_render(0)

    def _queue_render(self, delay=25):
        # Coalesce input without restarting the deadline on every mouse event.
        # A rapid stream must still produce frames while the pointer is moving.
        delay = min(max(0, delay), 16)
        if not self._timer.isActive() or self._timer.remainingTime() > delay:
            self._timer.start(delay)

    def _basis(self):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        ce, se = math.cos(self.elevation), math.sin(self.elevation)
        eye = np.array([ce * c, ce * s, se])
        right = np.array([-s, c, 0.0])
        up = np.cross(eye, right)
        if self.roll:
            cr, sr = math.cos(self.roll), math.sin(self.roll)
            right, up = cr * right + sr * up, -sr * right + cr * up
        return np.array([right, up, eye])

    def _camera_bounds(self):
        if self.source_bounds is not None:
            minimum = np.asarray(self.source_bounds[:3], dtype=float)
            maximum = np.asarray(self.source_bounds[3:], dtype=float)
        elif self.block is None:
            minimum, maximum = np.full(3, -50.0), np.full(3, 50.0)
        else:
            minimum = np.zeros(3)
            maximum = np.array([self.block.width, self.block.depth, self.block.height], dtype=float)
        return minimum, maximum

    def _camera_fit_scale(self, basis, width, height):
        minimum, maximum = self._camera_bounds()
        center = (minimum + maximum) / 2
        corners = np.array([[x, y, z] for x in (minimum[0], maximum[0]) for y in (minimum[1], maximum[1]) for z in (minimum[2], maximum[2])])
        projected = (corners - center) @ basis.T
        extent = np.maximum(np.ptp(projected[:, :2], axis=0), 1)
        return min(width * 0.74 / extent[0], height * 0.71 / extent[1])

    def _camera(self, width=None, height=None):
        width, height = width or self.width(), height or self.height()
        basis = self._basis()
        minimum, maximum = self._camera_bounds()
        center = (minimum + maximum) / 2
        scale = self._camera_fit_scale(basis, width, height) * self.zoom
        canvas_center = np.array([width / 2, height / 2 + 8 * height / max(self.height(), 1)])
        canvas_center += self.pan * np.array([width / max(self.width(), 1), height / max(self.height(), 1)])
        return basis, center, scale, canvas_center

    def _reset_sdk_camera_frame(self):
        self._sdk_camera_distance = None
        self._sdk_view_center[:] = 0
        self._sdk_depth_extents = None

    def sdk_model_extents(self):
        """World millimetre bounds for the Navigation Library's model query."""
        minimum, maximum = self._camera_bounds()
        return tuple(float(value) for value in (*minimum, *maximum))

    def _sdk_model_diagonal(self):
        minimum, maximum = self._camera_bounds()
        return max(float(np.linalg.norm(maximum - minimum)), 1e-6)

    @staticmethod
    def sdk_coordinate_system_matrix():
        """Column-major host-Z-up to Navigation Library Y-up affine."""
        return (1., 0., 0., 0., 0., 0., -1., 0.,
                0., 1., 0., 0., 0., 0., 0., 1.)

    @staticmethod
    def sdk_front_view_matrix():
        """Front camera orientation, looking from negative host Y toward +Y."""
        return (1., 0., 0., 0., 0., 0., 1., 0.,
                0., -1., 0., 0., 0., 0., 0., 1.)

    def sdk_camera_matrix(self):
        """Camera-to-world pose in the SDK's default column-major storage.

        The 16 values group world-space right, up, backward, then position.
        Both the screen pan and the viewport's eight-pixel vertical offset are
        represented in the pose, so SDK projection matches actual pixels.
        """
        basis, center, scale, _ = self._camera()
        distance = (2.0 * self._sdk_model_diagonal() if self._sdk_camera_distance is None
                    else self._sdk_camera_distance)
        qx, qy = self._sdk_view_center
        position = (center - (self.pan[0] / scale + qx) * basis[0]
                    + ((self.pan[1] + 8.0) / scale - qy) * basis[1]
                    + distance * basis[2])
        matrix = np.eye(4)
        matrix[:3, :3] = basis
        matrix[3, :3] = position
        return tuple(float(value) for value in matrix.flat)

    def sdk_view_extents(self):
        """Orthographic view box in view-frame millimetres.

        XY are the actual projection rectangle. Z is carried for the SDK and
        does not introduce clipping into this viewport's orthographic renderer.
        """
        scale = self._camera()[2]
        half = np.array([self.width(), self.height()], dtype=float) / (2.0 * scale)
        lower, upper = self._sdk_view_center - half, self._sdk_view_center + half
        near, far = ((0.0, 4.0 * self._sdk_model_diagonal()) if self._sdk_depth_extents is None
                     else self._sdk_depth_extents)
        return (float(lower[0]), float(lower[1]), float(near),
                float(upper[0]), float(upper[1]), float(far))

    def set_sdk_pivot(self, point, visible):
        """Update the Navigation Library's world-space pivot overlay only."""
        if point is None:
            position = None
        else:
            try:
                values = np.asarray(point, dtype=float)
            except (TypeError, ValueError, OverflowError):
                return False
            if (values.shape != (3,) or not np.isfinite(values).all()
                    or np.max(np.abs(values)) > 1e12):
                return False
            position = tuple(float(value) for value in values)
        visible = bool(visible)
        if position != self._sdk_pivot_point or visible != self._sdk_pivot_visible:
            self._sdk_pivot_point, self._sdk_pivot_visible = position, visible
            self._request_overlay()
        return True

    def _sdk_camera_changed(self):
        self._interaction_active = True
        self._settle_timer.start(140)
        if self.placement_active:
            self._update_placement_pointer(self._placement_pointer)
        self._queue_render(0)

    def set_sdk_camera_matrix(self, values):
        """Apply an SDK camera pose without re-fitting or changing model data."""
        if self._feature_press is not None or self._direct_drag:
            return False
        try:
            matrix = np.asarray(values, dtype=float)
            if matrix.shape not in ((16,), (4, 4)):
                return False
            matrix = matrix.reshape(4, 4)
        except (TypeError, ValueError, OverflowError):
            return False
        if (not np.isfinite(matrix).all() or np.max(np.abs(matrix)) > 1e12
                or not np.allclose(matrix[:, 3], [0., 0., 0., 1.], rtol=0, atol=1e-8)):
            return False
        basis, position = matrix[:3, :3], matrix[3, :3]
        if (not np.allclose(basis @ basis.T, np.eye(3), rtol=0, atol=1e-6)
                or not math.isclose(float(np.linalg.det(basis)), 1.0, rel_tol=0, abs_tol=1e-6)):
            return False
        _, center, scale, _ = self._camera()
        zoom = scale / self._camera_fit_scale(basis, self.width(), self.height())
        qx, qy = self._sdk_view_center
        pan = np.array([scale * (np.dot(center - position, basis[0]) - qx),
                        scale * (np.dot(position - center, basis[1]) + qy) - 8.0])
        if not math.isfinite(zoom) or zoom <= 0 or not np.isfinite(pan).all() or np.max(np.abs(pan)) > 1e9:
            return False
        eye = basis[2]
        horizontal = math.hypot(float(eye[0]), float(eye[1]))
        yaw = math.atan2(float(eye[1]), float(eye[0])) if horizontal > 1e-10 else self.yaw
        elevation = math.atan2(float(eye[2]), horizontal)
        level_right = np.array([-math.sin(yaw), math.cos(yaw), 0.0])
        level_up = np.cross(eye, level_right)
        roll = math.atan2(float(np.dot(basis[0], level_up)), float(np.dot(basis[0], level_right)))
        self.yaw, self.elevation, self.roll = yaw, elevation, roll
        self.zoom, self.pan[:] = float(zoom), pan
        self._sdk_camera_distance = float(np.dot(position - center, eye))
        self._sdk_camera_changed()
        return True

    def set_sdk_view_extents(self, values):
        """Apply SDK orthographic zoom while keeping its camera pose stable."""
        if self._feature_press is not None or self._direct_drag:
            return False
        try:
            box = np.asarray(values, dtype=float)
        except (TypeError, ValueError, OverflowError):
            return False
        if box.shape != (6,) or not np.isfinite(box).all() or np.max(np.abs(box)) > 1e12:
            return False
        widths = box[3:5] - box[:2]
        if np.any(widths <= 0) or box[5] < box[2]:
            return False
        scales = np.array([self.width(), self.height()], dtype=float) / widths
        if (not math.isclose(float(scales[0]), float(scales[1]), rel_tol=1e-5, abs_tol=1e-8)
                or not 1e-4 <= min(scales) <= max(scales) <= 1e6):
            return False
        scale = float(np.mean(scales))
        basis, center, _, _ = self._camera()
        position = np.array(self.sdk_camera_matrix()).reshape(4, 4)[3, :3]
        qx, qy = (box[:2] + box[3:5]) / 2.0
        pan = np.array([scale * (np.dot(center - position, basis[0]) - qx),
                        scale * (np.dot(position - center, basis[1]) + qy) - 8.0])
        zoom = scale / self._camera_fit_scale(basis, self.width(), self.height())
        if not math.isfinite(zoom) or not np.isfinite(pan).all() or np.max(np.abs(pan)) > 1e9:
            return False
        self.zoom, self.pan[:] = float(zoom), pan
        self._sdk_view_center[:] = (qx, qy)
        self._sdk_depth_extents = (float(box[2]), float(box[5]))
        self._sdk_camera_changed()
        return True

    def _project(self, points, width=None, height=None):
        basis, center, scale, offset = self._camera(width, height)
        values = (np.asarray(points, dtype=float) - center) @ basis.T
        values[..., 0] = values[..., 0] * scale + offset[0]
        values[..., 1] = -values[..., 1] * scale + offset[1]
        return values

    def _stock_bounds(self):
        if self.source_bounds is not None:
            return np.asarray(self.source_bounds[:3]), np.asarray(self.source_bounds[3:])
        if self.block is not None:
            return np.zeros(3), np.array([self.block.width, self.block.depth, self.block.height])
        return np.zeros(3), np.ones(3)

    def _stock_triangle_mask(self, triangles):
        """Identify real outer stock skin, not cavity walls behind that skin."""
        triangles = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
        minimum, maximum = self._stock_bounds()
        outer = np.zeros(len(triangles), dtype=bool)
        for axis in range(3):
            for position in (minimum[axis], maximum[axis]):
                outer |= np.all(np.abs(triangles[:, :, axis] - position) <= 1e-5, axis=1)
        return outer

    def _cap_triangle_mask(self, triangles):
        triangles = np.asarray(triangles, dtype=float).reshape(-1, 3, 3)
        if self.cap_plane is None:
            return np.zeros(len(triangles), dtype=bool)
        axis, position = self.cap_plane
        return np.all(np.abs(triangles[:, :, "XYZ".index(axis)] - position) <= 1e-5, axis=1)

    def _xray_image(self, triangles, projected, illumination, width, height):
        result = QImage(width, height, QImage.Format.Format_RGBA8888)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        outer = self._stock_triangle_mask(triangles)
        caps = self._cap_triangle_mask(triangles)
        # Every real internal surface participates, including those hidden by
        # the stock skin. Painter sorting shows overlapping passages through it.
        for index in np.argsort(np.mean(projected[:, :, 2], axis=1)):
            if caps[index]:
                color = QColor(228, 170, 106, 145)
            elif outer[index]:
                color = QColor(125, 151, 181, 16)
            else:
                intensity = 0.62 + 0.38 * illumination[index]
                color = QColor(int(65 * intensity), int(183 * intensity), int(224 * intensity), 110)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(*point[:2]) for point in projected[index]]))
        painter.end()
        return result

    def _render(self):
        if self.result is None or self.width() < 2 or self.height() < 2:
            return
        if self._gpu is not None:
            self._gpu.request_frame()
            return
        started = time.perf_counter()
        # A modest raster size keeps interaction usable without GPU drivers.
        ratio = min(1.0, 1000 / self.width(), 760 / self.height())
        width, height = max(2, int(self.width() * ratio)), max(2, int(self.height() * ratio))
        try:
            if self._mesh_cache is None:
                triangles = np.asarray(self.result.triangles, dtype=float).reshape(-1, 3, 3)
                normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
                normals /= np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-15)
                self._mesh_cache = (triangles, normals, self._stock_triangle_mask(triangles), self._cap_triangle_mask(triangles))
            triangles, world_normals, outer, caps = self._mesh_cache
            projected = self._project(triangles, width, height)
            basis = self._basis()
            light = np.array([-0.35, 0.45, 0.82])
            light /= np.linalg.norm(light)
            normals = world_normals @ basis.T
            illumination = 0.43 + 0.57 * np.abs(normals @ light)
            if self._interaction_active:
                from .software_renderer import interaction_image
                self._image = interaction_image(triangles, projected, illumination, width, height, self.render_mode, outer, caps)
                self._interactive_frame = True
                self._render_size = (width, height)
                self._last_error = ""
                self.last_frame_ms = (time.perf_counter() - started) * 1000
                self.update()
                self.view_changed.emit()
                return
            rgba = np.zeros((height, width, 4), dtype=np.uint8)
            depth = np.full((height, width), -np.inf, dtype=np.float32)
            # Cool satin aluminum, with enough tonal separation to read bore walls.
            base = np.array([167, 186, 207], dtype=float)
            colors = np.clip(base[None, :] * illumination[:, None], 0, 255).astype(np.uint8)
            colors[caps] = np.clip(np.array([228, 171, 108])[None, :] * (0.8 + 0.2 * illumination[caps, None]), 0, 255).astype(np.uint8)
            for tri, color in zip(projected, colors):
                x0, y0, z0 = tri[0]
                x1, y1, z1 = tri[1]
                x2, y2, z2 = tri[2]
                denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
                if abs(denominator) < 1e-9:
                    continue
                xmin = max(0, int(math.floor(min(x0, x1, x2))))
                xmax = min(width - 1, int(math.ceil(max(x0, x1, x2))))
                ymin = max(0, int(math.floor(min(y0, y1, y2))))
                ymax = min(height - 1, int(math.ceil(max(y0, y1, y2))))
                if xmin > xmax or ymin > ymax:
                    continue
                yy, xx = np.ogrid[ymin:ymax + 1, xmin:xmax + 1]
                xx, yy = xx + 0.5, yy + 0.5
                a = ((y1 - y2) * (xx - x2) + (x2 - x1) * (yy - y2)) / denominator
                b = ((y2 - y0) * (xx - x2) + (x0 - x2) * (yy - y2)) / denominator
                c = 1 - a - b
                z = a * z0 + b * z1 + c * z2
                local_depth = depth[ymin:ymax + 1, xmin:xmax + 1]
                visible = (a >= -1e-7) & (b >= -1e-7) & (c >= -1e-7) & (z > local_depth)
                local_depth[visible] = z[visible]
                pixels = rgba[ymin:ymax + 1, xmin:xmax + 1]
                pixels[visible, :3] = color
                pixels[visible, 3] = 255
            self._solid_image = QImage(rgba.data, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
            self._image = self._xray_image(triangles, projected, illumination, width, height) if self.render_mode == "X-ray" else self._solid_image
            self._depth = depth
            minimum, maximum = self._stock_bounds()
            self._depth_tolerance = max(float(np.max(maximum - minimum)) * 0.002, 1e-5)
            self._render_size = (width, height)
            self._interactive_frame = False
            self._edge_cache = None
            self._last_error = ""
        except Exception as exc:
            self._last_error = str(exc)
        self.update()
        self.last_frame_ms = (time.perf_counter() - started) * 1000
        self.view_changed.emit()

    def paintEvent(self, event):
        if self._gpu is not None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_background(painter)
        if self._image is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.rect(), self._image)
        if self.show_edges and not self._interactive_frame and self.result is not None and self._depth is not None:
            self._paint_edges(painter)
        self._paint_overlays(painter)
        painter.end()

    def _paint_background(self, painter):
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor("#152338"))
        gradient.setColorAt(1, QColor("#0d1728"))
        painter.fillRect(self.rect(), gradient)
        if self.show_grid and self.block is not None:
            self._paint_grid(painter)

    def _paint_overlays(self, painter):
        if self.selected_bore is not None and self.block is not None and not self.placement_active:
            self._paint_selection(painter)
        if self.placement_active:
            self._paint_placement(painter)
        elif self._tool_preview is not None and self.block is not None:
            self._paint_tool_outline(painter, *self._tool_preview)
        if self.frame_marker is not None:
            self._paint_frame_marker(painter)
        if self.section_preview is not None:
            self._paint_section_preview(painter)
        self._paint_sdk_pivot(painter)
        self._paint_axes(painter)
        painter.setPen(QColor("#a7bad1"))
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        painter.drawText(24, 31, "ORTHOGRAPHIC")
        painter.setPen(QColor("#607b98"))
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(24, 49, self.scene_label)
        painter.setPen(QColor("#8ea4bf"))
        help_text = ("Release to move   ·   Escape to restore original position" if self._direct_drag else
                     "Middle-drag to orbit   ·   Right-drag to pan   ·   Scroll to zoom   ·   Esc to cancel" if self.placement_active else
                     "Drag cavity / arrows to move   ·   Drag block to orbit   ·   Right-drag to pan   ·   Scroll to zoom")
        painter.drawText(24, self.height() - 22, help_text)
        if self.result is None:
            painter.setPen(QColor("#d3deeb"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.empty_text)
        if self._last_error:
            painter.setPen(QColor("#ffba9d"))
            painter.drawText(QRectF(24, 70, self.width() - 48, 70), Qt.TextFlag.TextWordWrap, self._last_error)

    def _paint_sdk_pivot(self, painter):
        if not self._sdk_pivot_visible or self._sdk_pivot_point is None:
            return
        x, y = self._project([self._sdk_pivot_point])[0, :2]
        if (not math.isfinite(x) or not math.isfinite(y)
                or not -10 <= x <= self.width() + 10
                or not -10 <= y <= self.height() + 10):
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#58d5ce"), 1.6))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(x, y), 5, 5)
        painter.drawLine(QLineF(x - 8, y, x + 8, y))
        painter.drawLine(QLineF(x, y - 8, x, y + 8))
        painter.restore()

    def _paint_placement(self, painter):
        from .placement_preview import target_frame
        hit = self.placement_hit
        face = self.placement_face or (hit.face if hit else None)
        if face is None:
            return
        from .model import face_dimensions
        width, height, _ = face_dimensions(self.block, face)
        # Paint the chosen stock envelope even where an existing opening occurs.
        corners = [target_frame(self.block, face, u, v)[0] for u, v in ((0, 0), (width, 0), (width, height), (0, height))]
        screen = self._project(corners)
        painter.setPen(QPen(QColor("#78d8ee"), 1.8, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(70, 190, 220, 25))
        painter.drawPolygon(QPolygonF([QPointF(*point[:2]) for point in screen]))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.placement_face is None or hit is None:
            return
        self._paint_tool_outline(painter, self._placement_preview, face, hit.u, hit.v, self._placement_error)

    def _paint_tool_outline(self, painter, preview, face, u, v, error):
        from .placement_preview import target_frame
        color = QColor("#ff847a" if error else "#7aefb6")
        painter.setPen(QPen(color, 1.4))
        edges = preview.world_edges(self.block, face, u, v)
        if edges:
            segments = np.concatenate([np.stack((edge[:-1], edge[1:]), axis=1) for edge in edges if len(edge) > 1])
            projected = self._project(segments)
            painter.drawLines([QLineF(float(a[0]), float(a[1]), float(b[0]), float(b[1])) for a, b in projected[:, :, :2]])
        origin = target_frame(self.block, face, u, v)[0]
        center = QPointF(*self._project([origin])[0, :2])
        painter.setPen(QPen(color, 2))
        painter.drawLine(center + QPointF(-9, 0), center + QPointF(9, 0))
        painter.drawLine(center + QPointF(0, -9), center + QPointF(0, 9))
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        painter.drawText(center + QPointF(14, -13), preview.feature.name)

    def _paint_section_preview(self, painter):
        axis, position, keep_positive = self.section_preview
        minimum, maximum = self._stock_bounds()
        index = "XYZ".index(axis)
        other = [i for i in range(3) if i != index]
        points = []
        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
            point = minimum.copy()
            point[index] = position
            point[other[0]] = maximum[other[0]] if a else minimum[other[0]]
            point[other[1]] = maximum[other[1]] if b else minimum[other[1]]
            points.append(point)
        projected = self._project(points)
        painter.setPen(QPen(QColor("#ffb66f"), 2, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(245, 164, 80, 40))
        painter.drawPolygon(QPolygonF([QPointF(*point[:2]) for point in projected]))
        painter.setPen(QColor("#ffd09c"))
        painter.drawText(QPointF(*projected[0, :2]) + QPointF(8, -10), f"{axis} = {position:g} mm · {'upper' if keep_positive else 'lower'} side")

    def _paint_grid(self, painter):
        maximum = max(self.block.width, self.block.depth)
        spacing = 10 if maximum <= 250 else 25 if maximum <= 600 else 100
        extent = math.ceil(maximum / spacing) * spacing
        grid_key = (extent, spacing)
        if self._grid_world_cache is None or self._grid_world_cache[0] != grid_key:
            lines = []
            for value in range(-int(extent), int(extent * 2) + 1, spacing):
                lines.extend(([[value, -extent, -0.7], [value, extent * 2, -0.7]],
                              [[-extent, value, -0.7], [extent * 2, value, -0.7]]))
            self._grid_world_cache = (grid_key, np.asarray(lines, dtype=float))
        minimum, maximum_bound = self._stock_bounds()
        screen_key = (grid_key, self.width(), self.height(), self.yaw, self.elevation, self.roll,
                      self.zoom, *self.pan, *minimum, *maximum_bound)
        if self._grid_screen_cache is None or self._grid_screen_cache[0] != screen_key:
            projected = self._project(self._grid_world_cache[1])
            lines = [QLineF(float(a[0]), float(a[1]), float(b[0]), float(b[1])) for a, b in projected[:, :, :2]]
            self._grid_screen_cache = (screen_key, lines)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setPen(QPen(QColor(59, 82, 108, 55), 1))
        painter.drawLines(self._grid_screen_cache[1])
        painter.restore()

    def _point_visible(self, point):
        if self._depth is None:
            return False
        width, height = self._render_size
        if not width or not height:
            return False
        projected = self._project([point], width, height)[0]
        return self._projected_point_visible(projected)

    def _projected_point_visible(self, projected):
        width, height = self._render_size
        if not 0 <= projected[0] < width or not 0 <= projected[1] < height:
            return False
        x, y = int(projected[0]), int(projected[1])
        return bool(projected[2] + self._depth_tolerance >= self._depth[y, x])

    def _stock_boundary_edge(self, start, end):
        minimum, maximum = self._stock_bounds()
        planes = 0
        for axis in range(3):
            planes += any(abs(start[axis] - position) <= 1e-5 and abs(end[axis] - position) <= 1e-5 for position in (minimum[axis], maximum[axis]))
        return planes >= 2

    def _classified_edge_segments(self, edge):
        width, height = self._render_size
        edge = np.asarray(edge, dtype=float).reshape(-1, 3)
        for start, end in zip(edge[:-1], edge[1:]):
            screen = self._project([start, end], width, height)
            count = max(1, min(128, int(math.ceil(np.linalg.norm(screen[1, :2] - screen[0, :2]) / 8))))
            stock = self._stock_boundary_edge(start, end)
            for index in range(count):
                a = screen[0] + (screen[1] - screen[0]) * (index / count)
                b = screen[0] + (screen[1] - screen[0]) * ((index + 1) / count)
                yield np.array([a, b]), self._projected_point_visible((a + b) / 2), stock

    def _paint_edges(self, painter):
        width, height = self._render_size
        if not width or not height:
            return
        ratio_x, ratio_y = self.width() / width, self.height() / height
        key = (id(self.result), id(self._depth), self.render_mode, width, height,
               self.width(), self.height(), self.yaw, self.elevation, self.roll, self.zoom, *self.pan)
        if self._edge_cache is None or self._edge_cache[0] != key:
            arrays = [np.stack((edge[:-1], edge[1:]), axis=1) for edge in self.result.edges if len(edge) > 1]
            groups = {}
            if arrays:
                segments = np.concatenate(arrays)
                screen = self._project(segments, width, height)
                difference = screen[:, 1] - screen[:, 0]
                counts = np.clip(np.ceil(np.linalg.norm(difference[:, :2], axis=1) / 8).astype(int), 1, 128)
                owners = np.repeat(np.arange(len(segments)), counts)
                indices = np.arange(len(owners)) - np.repeat(np.cumsum(counts) - counts, counts)
                a = screen[owners, 0] + difference[owners] * (indices / counts[owners])[:, None]
                b = screen[owners, 0] + difference[owners] * ((indices + 1) / counts[owners])[:, None]
                midpoint = (a + b) / 2
                valid = (midpoint[:, 0] >= 0) & (midpoint[:, 0] < width) & (midpoint[:, 1] >= 0) & (midpoint[:, 1] < height)
                visible = np.zeros(len(midpoint), dtype=bool)
                xy = midpoint[valid, :2].astype(int)
                visible[valid] = midpoint[valid, 2] + self._depth_tolerance >= self._depth[xy[:, 1], xy[:, 0]]
                minimum, maximum = self._stock_bounds()
                boundary = np.zeros((len(segments), 3), dtype=bool)
                for limit in (minimum, maximum):
                    boundary |= np.all(np.abs(segments - limit[None, None, :]) <= 1e-5, axis=1)
                stock = (boundary.sum(axis=1) >= 2)[owners]
                for is_visible in (False, True):
                    for is_stock in (False, True):
                        mask = valid & (visible == is_visible) & (stock == is_stock)
                        groups[(is_visible, is_stock)] = [QLineF(float(start[0] * ratio_x), float(start[1] * ratio_y),
                                                               float(end[0] * ratio_x), float(end[1] * ratio_y))
                                                         for start, end in zip(a[mask], b[mask])]
            self._edge_cache = (key, groups)
        for (visible, stock), lines in self._edge_cache[1].items():
            if self.render_mode == "X-ray":
                color = QColor(139, 166, 194, 95) if stock else QColor(118, 227, 250, 230 if visible else 160)
                pen = QPen(color, 1.0, Qt.PenStyle.SolidLine if visible else Qt.PenStyle.DashLine)
            elif visible:
                pen = QPen(QColor(30, 45, 63, 200), 1.0)
            else:
                continue
            painter.setPen(pen)
            painter.drawLines(lines)

    def _paint_selection(self, painter):
        bore = self.selected_bore
        if not getattr(bore, "enabled", True):
            return
        steps = getattr(bore, "steps", None)
        radius = self.selection_radius
        if radius is None:
            radius = steps[0].diameter / 2 if steps else getattr(bore, "selection_radius", None)
        face = str(bore.face).upper()
        if face not in ("TOP", "BOTTOM", "FRONT", "BACK", "LEFT", "RIGHT"):
            return
        if face in ("TOP", "BOTTOM"):
            entry = [bore.u, bore.v, self.block.height if face == "TOP" else 0]
        elif face in ("FRONT", "BACK"):
            entry = [bore.u, 0 if face == "FRONT" else self.block.depth, bore.v]
        else:
            entry = [0 if face == "LEFT" else self.block.width, bore.u, bore.v]
        painter.setPen(QPen(QColor("#ffad66"), 2.0))
        center = self._project([entry])[0]
        if not steps:
            point = QPointF(*center[:2])
            painter.drawLine(point + QPointF(-9, 0), point + QPointF(9, 0))
            painter.drawLine(point + QPointF(0, -9), point + QPointF(0, 9))
            painter.drawEllipse(point, 4, 4)
        if radius is None or not math.isfinite(float(radius)) or radius <= 0:
            return
        theta = np.linspace(0, math.tau, 73)
        a, b = bore.u + np.cos(theta) * radius, bore.v + np.sin(theta) * radius
        if face in ("TOP", "BOTTOM"):
            points = np.stack([a, b, np.full_like(a, self.block.height if face == "TOP" else 0)], axis=1)
        elif face in ("FRONT", "BACK"):
            points = np.stack([a, np.full_like(a, 0 if face == "FRONT" else self.block.depth), b], axis=1)
        else:
            points = np.stack([np.full_like(a, 0 if face == "LEFT" else self.block.width), a, b], axis=1)
        projected = self._project(points)
        painter.setPen(QPen(QColor("#ffad66"), 2.4))
        for start, end in zip(projected[:-1], projected[1:]):
            painter.drawLine(QPointF(*start[:2]), QPointF(*end[:2]))

    def _paint_axes(self, painter):
        origin = np.array([self.width() - 68, self.height() - 69])
        basis = self._basis()
        axes = [("X", QColor("#ee847e")), ("Y", QColor("#8acb98")), ("Z", QColor("#86b3f1"))]
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        painter.setBrush(QColor("#18283d"))
        painter.setPen(QPen(QColor("#30445e"), 1))
        painter.drawEllipse(QPointF(*origin), 43, 43)
        ordered = sorted(enumerate(axes), key=lambda item: basis[2, item[0]])
        for index, (label, color) in ordered:
            direction = np.array([basis[0, index], -basis[1, index]])
            end = origin + direction * 29
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(*origin), QPointF(*end))
            text = origin + direction * 37
            painter.drawText(QRectF(text[0] - 7, text[1] - 8, 14, 16), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_frame_marker(self, painter):
        origin, axis, source_u = self.frame_marker
        if not np.isfinite(np.concatenate([origin, axis, source_u])).all():
            return
        axis_length, u_length = np.linalg.norm(axis), np.linalg.norm(source_u)
        if axis_length < 1e-12 or u_length < 1e-12:
            return
        length = max(self.block.width, self.block.depth, self.block.height) * 0.28
        points = self._project([origin, origin + axis / axis_length * length, origin + source_u / u_length * length])
        start = QPointF(*points[0, :2])
        painter.setBrush(QColor("#f5b16d"))
        painter.setPen(QPen(QColor("#ffffff"), 1))
        painter.drawEllipse(start, 4, 4)
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        painter.setPen(QColor("#ffd09c"))
        painter.drawText(start + QPointF(8, -8), "ENTRY DATUM")
        for index, title, color in [(1, "INWARD", "#9bd6ae"), (2, "SOURCE U", "#90baf3")]:
            end = QPointF(*points[index, :2])
            painter.setPen(QPen(QColor(color), 2))
            painter.drawLine(start, end)
            direction = points[index, :2] - points[0, :2]
            norm = np.linalg.norm(direction)
            if norm > 1e-5:
                unit = direction / norm
                perpendicular = np.array([-unit[1], unit[0]])
                for sign in (-1, 1):
                    arrow = points[index, :2] - unit * 8 + perpendicular * sign * 4
                    painter.drawLine(end, QPointF(*arrow))
            painter.drawText(end + QPointF(6, 4), title)

    def resizeEvent(self, event):
        if self._gpu is not None:
            self._gpu.setGeometry(self.rect())
        if self.placement_active:
            self._update_placement_pointer(self._placement_pointer)
        self._queue_render(80)
        super().resizeEvent(event)

    def leaveEvent(self, event):
        if self.placement_active and self._drag is None and not self._direct_drag:
            self._update_placement_pointer(None)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if self._direct_drag:
            event.accept()
            return
        if self.placement_active and event.button() == Qt.MouseButton.LeftButton:
            self._placement_press = event.position()
            self._update_placement_pointer(event.position())
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            picked = self._feature_at(event.position())
            if picked is not None:
                self._feature_press = (event.position(), picked.feature_id, picked.hit)
                self._drag = None
                self.feature_selected.emit(picked.feature_id)
                self.setCursor(Qt.CursorShape.OpenHandCursor)
                event.accept()
                return
        self._drag = (event.position(), event.button())
        self._interaction_active = True
        self._settle_timer.stop()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._feature_press is not None:
            pressed, feature_id, initial_hit = self._feature_press
            if not self._direct_drag and event.buttons() & Qt.MouseButton.LeftButton:
                if (event.position() - pressed).manhattanLength() >= QApplication.startDragDistance():
                    armed = self._feature_press
                    self.feature_move_started.emit(feature_id)
                    if self.placement_active and self._placement_preview.feature.id == feature_id:
                        feature = self._placement_preview.feature
                        self._feature_press = armed
                        self._direct_drag = True
                        self.placement_face = feature.face
                        self._placement_offset = (feature.u - initial_hit.u, feature.v - initial_hit.v)
                        self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    else:
                        self.cancel_feature_drag()
            if self._direct_drag:
                self._update_placement_pointer(event.position())
            event.accept()
            return
        if self._drag is None:
            if self.placement_active:
                self._update_placement_pointer(event.position())
                event.accept()
            elif event.buttons() == Qt.MouseButton.NoButton:
                self.setCursor(Qt.CursorShape.OpenHandCursor) if self._feature_at(event.position()) else self.unsetCursor()
            return
        previous, button = self._drag
        delta = event.position() - previous
        if button == Qt.MouseButton.MiddleButton or (button == Qt.MouseButton.LeftButton and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            self.yaw += delta.x() * 0.008
            self.elevation = float(np.clip(self.elevation + delta.y() * 0.008, -math.pi / 2, math.pi / 2))
        else:
            self.pan += [delta.x(), delta.y()]
        self._drag = (event.position(), button)
        if self.placement_active:
            self._update_placement_pointer(event.position())
        self._queue_render(15)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._feature_press is not None and event.button() == Qt.MouseButton.LeftButton:
            if self._direct_drag:
                self._update_placement_pointer(event.position())
                hit = self.placement_hit
                if hit is not None and hit.inside and not self._placement_error:
                    self.feature_move_dropped.emit(hit.face, hit.u, hit.v)
                else:
                    self.feature_move_cancelled.emit(self._placement_error or "The cavity must stay on its selected face.")
            self.cancel_feature_drag()
            event.accept()
            return
        if self.placement_active and event.button() == Qt.MouseButton.LeftButton:
            pressed, self._placement_press = self._placement_press, None
            self._update_placement_pointer(event.position())
            hit = self.placement_hit
            if pressed is not None and (event.position() - pressed).manhattanLength() <= 5 and hit is not None:
                if self.placement_face is None:
                    self.placement_face = hit.face
                    self._update_placement_pointer(event.position())
                elif hit.inside and not self._placement_error:
                    self.placement_requested.emit(hit.face, hit.u, hit.v)
            event.accept()
            return
        self._drag = None
        self._settle_timer.start(100)
        self.setCursor(Qt.CursorShape.CrossCursor) if self.placement_active else self.unsetCursor()
        self._queue_render(0)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        on_feature = (event.button() == Qt.MouseButton.LeftButton
                      and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                      and self._feature_at(event.position()) is not None)
        if self.placement_active or on_feature:
            self.mousePressEvent(event)
        else:
            self.fit_view()
        event.accept()

    def wheelEvent(self, event):
        if self._feature_press is not None:
            event.accept()
            return
        self._interaction_active = True
        self._settle_timer.start(140)
        # SDK poses preserve physical scale across rotations; the resulting
        # fit-relative zoom can lie outside the ordinary mouse-wheel range.
        # Move smoothly back toward that range instead of snapping at a limit.
        lower, upper = min(0.15, self.zoom), max(15.0, self.zoom)
        self.zoom = float(np.clip(self.zoom * math.exp(event.angleDelta().y() / 1000), lower, upper))
        if self.placement_active:
            self._update_placement_pointer(event.position())
        self._queue_render(0)
        event.accept()

    def keyPressEvent(self, event):
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                  Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if event.key() in arrows and self.selected_bore is not None:
            modifiers = event.modifiers()
            if modifiers & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier):
                super().keyPressEvent(event)
                return
            if (not self.placement_active and self._feature_press is None
                    and not self._direct_drag and self._drag is None):
                step = 1.
                if modifiers & Qt.KeyboardModifier.ShiftModifier:
                    step *= .1
                if modifiers & Qt.KeyboardModifier.ControlModifier:
                    step *= 10.
                dx, dy = arrows[event.key()]
                self.feature_nudge_requested.emit(dx, dy, step, event.isAutoRepeat())
            event.accept()
        elif (self.placement_active or self._feature_press is not None) and event.key() == Qt.Key.Key_Escape:
            self.placement_cancelled.emit()
        elif self.placement_active and event.key() == Qt.Key.Key_Backspace:
            self.reselect_placement_face()
        elif event.key() == Qt.Key.Key_F:
            self.fit_view()
        else:
            super().keyPressEvent(event)
