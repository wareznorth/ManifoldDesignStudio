"""Open CASCADE AIS rendering in Qt's existing OpenGL framebuffer.

Qt owns the context, framebuffer, input, and overlays. OCCT owns the CAD
presentation and lighting. Camera changes never rebuild a presentation.
"""
from __future__ import annotations

import ctypes
import os
import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QOpenGLContext, QPainter
from PySide6.QtWidgets import QApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from OCP.AIS import AIS_InteractiveContext
from OCP.Aspect import (
    Aspect_DisplayConnection, Aspect_NeutralWindow, Aspect_GFM_VER,
    Aspect_GT_Rectangular, Aspect_GDM_Lines,
)
from OCP.Graphic3d import Graphic3d_Camera, Graphic3d_RTM_BLEND_OIT, Graphic3d_TOSM_FRAGMENT
from OCP.OpenGl import OpenGl_FrameBuffer, OpenGl_GraphicDriver
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.V3d import V3d_Viewer
from OCP.gp import gp_Dir, gp_Pnt

from .gl_viewport import requested_format, supports_opengl


def supports_native_cad():
    """The Qt context bridge currently uses Windows' WGL interface."""
    return os.name == "nt" and supports_opengl()


def native_format():
    """Prefer GL 4.5 for OCCT's multisampled transparency shaders."""
    candidate = requested_format()
    candidate.setVersion(4, 5)
    probe = QOpenGLContext()
    probe.setFormat(candidate)
    if probe.create() and probe.format().majorVersion() >= 4:
        return candidate
    return requested_format()


def configure_camera(camera, controller, width, height):
    """Match the controller's orthographic projection, including roll and pan."""
    width, height = max(int(width), 1), max(int(height), 1)
    basis, center, scale, offset = controller._camera(width, height)
    basis, center, offset = np.asarray(basis), np.asarray(center), np.asarray(offset)
    target = (center - (offset[0] - width / 2) / scale * basis[0]
              + (offset[1] - height / 2) / scale * basis[1])
    low, high = controller._stock_bounds()
    diagonal = max(float(np.linalg.norm(np.asarray(high) - low)), 1.)
    distance = 2. * diagonal
    eye = target + distance * basis[2]
    camera.SetProjectionType(Graphic3d_Camera.Projection_Orthographic)
    camera.SetEyeAndCenter(gp_Pnt(*eye), gp_Pnt(*target))
    camera.SetUp(gp_Dir(*basis[1]))
    camera.SetAspect(width / height)
    # OCCT's scale is the smaller view dimension, including portrait windows.
    camera.SetScale(min(width, height) / scale)
    camera.SetZRange(max(diagonal * 1e-5, 1e-4), 4. * diagonal)


def _capsule(pointer):
    if not pointer:
        raise RuntimeError("Qt did not provide a native OpenGL context.")
    make = ctypes.pythonapi.PyCapsule_New
    make.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    make.restype = ctypes.py_object
    return make(int(pointer), None, None)


class CADCanvas(QOpenGLWidget):
    """Native CAD child; the parent retains editing and navigation behavior."""
    def __init__(self, controller):
        super().__init__(controller)
        self.controller = self.viewport = controller
        self.setFormat(native_format())
        self.setUpdateBehavior(QOpenGLWidget.UpdateBehavior.NoPartialUpdate)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ready = False
        self.error = ""
        self.backend_info = {}
        self.last_frame_ms = 0.
        self.frame_count = 0
        self._presentation_count = 0
        self._scene_key = self._grid_key = None
        self._view = self._gl_context = self._fbo = None
        self._context = self._viewer = self._driver = self._display = self._window = self._lights = None
        self._presentation = None
        self._fallback_timer = QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._report_failure)
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self._check_initialization)
        self._startup_timer.start(2500)
        QApplication.instance().aboutToQuit.connect(self._cleanup)

    def invalidate_model(self):
        self._scene_key = None
        self.update()

    def request_frame(self):
        self.update()

    def _check_initialization(self):
        if not self.ready and not self.error and self.isVisible():
            self._fail("The native CAD renderer could not initialize its OpenGL context.")

    def _fail(self, error):
        self.ready = False
        self.error = str(error)
        self._fallback_timer.start(0)

    def _report_failure(self):
        self.controller._gpu_failed(self.error)

    def initializeGL(self):
        try:
            self._functions = self.context().functions()
            self._functions.initializeOpenGLFunctions()
            native = ctypes.WinDLL("opengl32")
            native.wglGetCurrentContext.argtypes = []
            native.wglGetCurrentContext.restype = ctypes.c_void_p
            native.wglGetCurrentDC.argtypes = []
            native.wglGetCurrentDC.restype = ctypes.c_void_p
            windows = ctypes.WinDLL("user32")
            windows.WindowFromDC.argtypes = [ctypes.c_void_p]
            windows.WindowFromDC.restype = ctypes.c_void_p
            self._native_context = _capsule(native.wglGetCurrentContext())
            # A QOpenGLWidget child renders through Qt's top-level drawable.
            # Its own HWND may have no pixel format; use the current GL DC.
            self._native_window = _capsule(windows.WindowFromDC(native.wglGetCurrentDC()))
            self._display = Aspect_DisplayConnection()
            self._driver = OpenGl_GraphicDriver(self._display, False)
            caps = self._driver.ChangeOptions()
            caps.buffersNoSwap = True
            caps.buffersOpaqueAlpha = True
            caps.useSystemBuffer = False
            # Qt's default RGBA8 framebuffer has no sRGB attachment.
            caps.sRGBDisable = True
            self._viewer = V3d_Viewer(self._driver)
            from .cad_presentation import configure_lighting
            self._lights = configure_lighting(self._viewer)
            self._view = self._viewer.CreateView()
            self._view.SetImmediateUpdate(False)
            self._window = Aspect_NeutralWindow()
            self._window.SetNativeHandle(self._native_window)
            self._window.SetVirtual(True)
            ratio = self.devicePixelRatioF()
            self._window.SetSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
            self._view.SetWindow(self._window, self._native_context)
            self._gl_context = self._driver.GetSharedContext()
            self.makeCurrent()
            self._fbo = OpenGl_FrameBuffer()
            params = self._view.ChangeRenderingParams()
            maximum = self._gl_context.MaxMsaaSamples()
            self._samples = 4 if maximum >= 4 else 2 if maximum >= 2 else 0
            self._gl_major = self.context().format().majorVersion()
            params.NbMsaaSamples = self._samples
            params.TransparencyMethod = Graphic3d_RTM_BLEND_OIT
            self._view.SetShadingModel(Graphic3d_TOSM_FRAGMENT)
            self._view.SetBgGradientColors(Quantity_Color(.082, .122, .18, Quantity_TOC_sRGB),
                                           Quantity_Color(.035, .058, .095, Quantity_TOC_sRGB), Aspect_GFM_VER, False)
            self._context = AIS_InteractiveContext(self._viewer)
            self._context.SetAutoActivateSelection(False)
            self.context().aboutToBeDestroyed.connect(self._cleanup)
            self.backend_info = {
                "backend": "Open CASCADE AIS", "shading": "smooth Phong",
                "antialiasing_samples": params.NbMsaaSamples,
                "transparency": "order-independent", "vendor": self._functions.glGetString(0x1F00),
                "renderer": self._functions.glGetString(0x1F01), "version": self._functions.glGetString(0x1F02),
                "frame_timing": "CPU paint submission including overlays; no forced GPU synchronization",
                "uploads": 0,
            }
            self.ready = True
            self._scene_key = self._grid_key = None
        except Exception as exc:
            self._fail(exc)

    def resizeGL(self, width, height):
        if self._view is not None:
            ratio = self.devicePixelRatioF()
            self._window.SetSize(max(1, round(width * ratio)), max(1, round(height * ratio)))
            self._view.MustBeResized()

    def _update_scene(self):
        from .cad_presentation import build_presentation
        c = self.controller
        # OCCT 7.9's multisampled OIT shaders require GLSL 4.0. The
        # non-multisampled path supports older GL 3.3 drivers correctly.
        samples = 0 if c.render_mode == "X-ray" and self._gl_major < 4 else self._samples
        self._view.ChangeRenderingParams().NbMsaaSamples = samples
        self.backend_info["antialiasing_samples"] = samples
        minimum, maximum = c._stock_bounds()
        key = (id(c.result), tuple(minimum), tuple(maximum), c.cap_plane, c.render_mode, c.show_edges)
        if key != self._scene_key:
            self._context.RemoveAll(False)
            self._presentation = None
            if c.result is not None:
                self._presentation = build_presentation(c.result.shape, minimum, maximum, c.cap_plane,
                                                        c.render_mode, c.show_edges)
                self._context.Display(self._presentation, 1, -1, False)
                self._presentation_count += 1
            self._scene_key = key
            self.backend_info.update(uploads=self._presentation_count,
                                     triangles=0 if c.result is None else len(c.result.triangles))
        grid_key = (c.show_grid, tuple(minimum), tuple(maximum))
        if grid_key != self._grid_key:
            if c.show_grid:
                extent = max(float(np.max(np.asarray(maximum) - minimum)), 10.)
                step = 10. if extent <= 300 else 25. if extent <= 800 else 50.
                self._viewer.SetRectangularGridValues(0., 0., step, step, 0.)
                self._viewer.SetRectangularGridGraphicValues(3 * extent, 3 * extent, .02)
                self._viewer.ActivateGrid(Aspect_GT_Rectangular, Aspect_GDM_Lines)
                self._viewer.Grid().SetColors(Quantity_Color(.10, .15, .21, Quantity_TOC_sRGB),
                                              Quantity_Color(.16, .23, .30, Quantity_TOC_sRGB))
                self._viewer.SetGridEcho(False)
            else:
                self._viewer.DeactivateGrid()
            self._grid_key = grid_key

    def paintGL(self):
        if not self.ready:
            return
        started = time.perf_counter()
        painter = None
        try:
            f = self._functions
            f.glBindFramebuffer(0x8D40, self.defaultFramebufferObject())
            f.glUseProgram(0)
            f.glBindTexture(0x0DE1, 0)
            f.glDisable(0x0BE2)
            self._gl_context.FetchState()
            if not self._fbo.InitWrapper(self._gl_context):
                raise RuntimeError("The native CAD renderer could not wrap Qt's framebuffer.")
            self._gl_context.SetDefaultFrameBuffer(self._fbo)
            self._view.View().SetFBO(None)
            self._update_scene()
            configure_camera(self._view.Camera(), self.controller, self.width(), self.height())
            self._view.Redraw()
            f.glBindFramebuffer(0x8D40, self.defaultFramebufferObject())
            f.glPixelStorei(0x0D05, 4)
            f.glPixelStorei(0x0CF5, 4)
            f.glActiveTexture(0x84C0)
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.controller._paint_overlays(painter)
            painter.end()
            painter = None
            self.frame_count += 1
            self.last_frame_ms = (time.perf_counter() - started) * 1000.
            self.controller.last_frame_ms = self.last_frame_ms
            self.controller.view_changed.emit()
        except Exception as exc:
            if painter is not None:
                painter.end()
            self._fail(exc)

    def _cleanup(self):
        self.ready = False
        if self._view is None and self._driver is None:
            return
        try:
            self._startup_timer.stop()
            self._fallback_timer.stop()
            self.makeCurrent()
            if self._view is not None:
                self._view.View().SetFBO(None)
            if self._fbo is not None and self._gl_context is not None:
                self._gl_context.SetDefaultFrameBuffer(None)
                self._fbo.Release(self._gl_context)
            if self._context is not None:
                self._context.RemoveAll(False)
            self._presentation = self._context = None
            if self._view is not None:
                self._view.Remove()
            self._view = self._fbo = None
            if self._viewer is not None:
                self._viewer.Remove()
            self._viewer = self._window = None
            if self._gl_context is not None:
                self._gl_context.ReleaseDelayed()
            if self._driver is not None:
                self._driver.ReleaseContext()
            self._gl_context = self._driver = self._display = self._lights = None
            self.doneCurrent()
        except (RuntimeError, AttributeError):
            pass
