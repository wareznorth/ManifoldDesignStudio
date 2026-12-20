"""Qt-only OpenGL fast path for an existing viewport's display mesh.

This widget never builds or alters CAD geometry. Mesh data is uploaded when the
controller changes its display result; camera motion updates uniforms only.
"""
from __future__ import annotations

import os
import time

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QGuiApplication, QMatrix4x4, QOffscreenSurface, QOpenGLContext,
    QPainter, QSurfaceFormat,
)
from PySide6.QtOpenGL import (
    QOpenGLBuffer, QOpenGLShader, QOpenGLShaderProgram,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget


_FLOAT = 0x1406
_TRIANGLES, _LINES = 0x0004, 0x0001
_DEPTH_TEST, _BLEND, _SCISSOR_TEST = 0x0B71, 0x0BE2, 0x0C11
_POLYGON_OFFSET_FILL, _LEQUAL, _GREATER = 0x8037, 0x0203, 0x0204
_SRC_ALPHA, _ONE_MINUS_SRC_ALPHA = 0x0302, 0x0303
_COLOR_BUFFER_BIT, _DEPTH_BUFFER_BIT = 0x4000, 0x0100


def requested_format() -> QSurfaceFormat:
    result = QSurfaceFormat()
    result.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    result.setVersion(3, 3)
    result.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    result.setDepthBufferSize(24)
    result.setSamples(0)
    result.setSwapInterval(0)
    return result


def supports_opengl() -> bool:
    """Probe native Qt OpenGL without constructing a potentially black widget."""
    application = QGuiApplication.instance()
    if application is None:
        return False
    platform = application.platformName().casefold()
    requested_platform = os.environ.get("QT_QPA_PLATFORM", "").split(":", 1)[0].casefold()
    if platform in ("offscreen", "minimal", "vnc", "linuxfb") or requested_platform in ("offscreen", "minimal"):
        return False
    if os.environ.get("MANIFOLD_STUDIO_SOFTWARE", "").casefold() in ("1", "true", "yes"):
        return False
    if os.environ.get("MANIFOLD_STUDIO_RENDERER", "").casefold() == "software":
        return False
    context, surface = QOpenGLContext(), QOffscreenSurface()
    try:
        context.setFormat(requested_format())
        if not context.create():
            return False
        actual = context.format()
        if context.isOpenGLES() or (actual.majorVersion(), actual.minorVersion()) < (3, 3):
            return False
        surface.setFormat(actual)
        surface.create()
        return bool(surface.isValid() and context.makeCurrent(surface))
    except Exception:
        return False
    finally:
        context.doneCurrent()
        surface.destroy()


_VERTEX = """#version 330 core
layout(location=0) in vec3 a_position;
layout(location=1) in vec3 a_normal;
layout(location=2) in float a_outer;
layout(location=3) in float a_cap;
uniform mat4 u_mvp;
uniform mat4 u_rotation;
out vec3 v_normal;
flat out float v_outer;
flat out float v_cap;
void main() {
    gl_Position = u_mvp * vec4(a_position, 1.0);
    v_normal = mat3(u_rotation) * a_normal;
    v_outer = a_outer;
    v_cap = a_cap;
}
"""

_FRAGMENT = """#version 330 core
in vec3 v_normal;
flat in float v_outer;
flat in float v_cap;
uniform int u_mode;
uniform int u_pass;
out vec4 frag_color;
void main() {
    vec3 light = normalize(vec3(-0.35, 0.45, 0.82));
    float shade = 0.43 + 0.57 * abs(dot(normalize(v_normal), light));
    vec3 color = vec3(167.0, 186.0, 207.0) / 255.0 * shade;
    if (v_cap > 0.5) color = vec3(228.0, 171.0, 108.0) / 255.0 * (0.8 + 0.2 * shade);
    if (u_mode == 0) {
        frag_color = vec4(color, 1.0);
    } else {
        if (u_pass == 0 && v_outer < 0.5) discard;
        if (u_pass == 1 && v_outer > 0.5) discard;
        if (v_outer > 0.5) frag_color = vec4(vec3(125.0,151.0,181.0)/255.0, 0.035);
        else if (v_cap > 0.5) frag_color = vec4(color, 0.45);
        else frag_color = vec4(vec3(65.0,183.0,224.0)/255.0*(0.62+0.38*shade),0.30);
    }
}
"""

_LINE_VERTEX = """#version 330 core
layout(location=0) in vec3 a_position;
layout(location=1) in float a_stock;
uniform mat4 u_mvp;
flat out float v_stock;
void main() { gl_Position = u_mvp * vec4(a_position, 1.0); v_stock=a_stock; }
"""
_LINE_FRAGMENT = """#version 330 core
flat in float v_stock;
uniform int u_xray;
uniform int u_hidden;
out vec4 frag_color;
void main() {
    if(u_hidden==1 && mod(gl_FragCoord.x+gl_FragCoord.y,10.0)>5.0) discard;
    if(u_xray==0) frag_color=vec4(0.08,0.13,0.20,1.0);
    else if(v_stock>0.5) frag_color=vec4(139.0,166.0,194.0,95.0)/255.0;
    else frag_color=vec4(118.0/255.0,227.0/255.0,250.0/255.0,u_hidden==1 ? 0.63 : 0.90);
}
"""


def stock_line_mask(segments, minimum, maximum):
    """Classify source-coordinate stock edges before float32 upload."""
    segments=np.asarray(segments,dtype=np.float64).reshape(-1,2,3)
    planes=np.zeros(len(segments),dtype=np.int8)
    for axis in range(3):
        on_plane=np.zeros(len(segments),dtype=bool)
        for position in (minimum[axis],maximum[axis]):
            on_plane|=np.all(np.abs(segments[:,:,axis]-position)<=1e-5,axis=1)
        planes+=on_plane
    return planes>=2


def _mesh_payload(controller, triangles):
    """Classify exact display coordinates before narrowing GPU storage."""
    source=np.asarray(triangles,dtype=np.float64).reshape(-1,3,3)
    if not np.isfinite(source).all():
        raise ValueError("Display mesh contains nonfinite coordinates.")
    outer=np.asarray(controller._stock_triangle_mask(source),dtype=np.float32)
    caps=np.asarray(controller._cap_triangle_mask(source),dtype=np.float32)
    normals=np.cross(source[:,1]-source[:,0],source[:,2]-source[:,0])
    normals/=np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-20)
    payload=np.empty((len(source),3,8),dtype=np.float32)
    payload[:,:,:3]=source
    payload[:,:,3:6]=normals[:,None,:]
    payload[:,:,6]=outer[:,None]
    payload[:,:,7]=caps[:,None]
    return payload,outer,caps


class GLCanvas(QOpenGLWidget):
    """GPU child; its parent/controller retains all interaction and CAD state."""

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = self.viewport = controller
        self.setFormat(requested_format())
        self.setUpdateBehavior(QOpenGLWidget.UpdateBehavior.NoPartialUpdate)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ready = False
        self.error = ""
        self.backend_info = {}
        self.last_frame_ms = 0.0
        self.frame_count = 0
        self._model_dirty = True
        self._upload_count = 0
        self._triangle_vertices = self._edge_vertices = 0
        self._program = self._line_program = None
        self._uniforms, self._line_uniforms = {}, {}
        self._vao = self._edge_vao = self._buffer = self._edge_buffer = None
        self._failure_reported = False
        self._functions = None
        self._initialization_timer=QTimer(self)
        self._initialization_timer.setSingleShot(True)
        self._initialization_timer.timeout.connect(self._check_initialization)
        self._initialization_timer.start(2000)
        self._fallback_timer=QTimer(self)
        self._fallback_timer.setSingleShot(True)
        self._fallback_timer.timeout.connect(self._report_failure)

    def invalidate_model(self):
        self._model_dirty = True
        self.update()

    def request_frame(self):
        self.update()

    def _check_initialization(self):
        if not self.ready and not self.error and self.isVisible():
            self._fail("The OpenGL widget did not create a usable rendering context.")

    def _fail(self, error):
        self.ready = False
        self.error = str(error)
        if not self._failure_reported:
            self._failure_reported = True
            # Never delete/hide a widget from inside its active paint callback.
            self._fallback_timer.start(0)

    def _report_failure(self):
        self.controller._gpu_failed(self.error)

    def _shader_program(self, vertex, fragment):
        program = QOpenGLShaderProgram(self)
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, vertex):
            raise RuntimeError("OpenGL vertex shader: " + program.log())
        if not program.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, fragment):
            raise RuntimeError("OpenGL fragment shader: " + program.log())
        if not program.link():
            raise RuntimeError("OpenGL shader linking: " + program.log())
        return program

    def initializeGL(self):
        try:
            context = self.context()
            actual = context.format()
            if context.isOpenGLES() or (actual.majorVersion(), actual.minorVersion()) < (3, 3):
                raise RuntimeError("OpenGL 3.3 desktop shaders are unavailable.")
            self._functions = context.functions()
            self._functions.initializeOpenGLFunctions()
            self._program = self._shader_program(_VERTEX, _FRAGMENT)
            self._line_program = self._shader_program(_LINE_VERTEX, _LINE_FRAGMENT)
            # Passing a string name and Python int selects a wrong overload in
            # some PySide builds. Cached numeric locations remove ambiguity.
            self._uniforms={name:self._program.uniformLocation(name) for name in ('u_mvp','u_rotation','u_mode','u_pass')}
            self._line_uniforms={name:self._line_program.uniformLocation(name) for name in ('u_mvp','u_xray','u_hidden')}
            self._vao, self._edge_vao = QOpenGLVertexArrayObject(self), QOpenGLVertexArrayObject(self)
            self._buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            self._edge_buffer = QOpenGLBuffer(QOpenGLBuffer.Type.VertexBuffer)
            for resource in (self._vao, self._edge_vao, self._buffer, self._edge_buffer):
                if not resource.create():
                    raise RuntimeError("OpenGL could not allocate a vertex buffer/array.")
            self._buffer.setUsagePattern(QOpenGLBuffer.UsagePattern.StaticDraw)
            self._edge_buffer.setUsagePattern(QOpenGLBuffer.UsagePattern.StaticDraw)
            self.backend_info = {
                "backend": "OpenGL", "vendor": self._functions.glGetString(0x1F00),
                "renderer": self._functions.glGetString(0x1F01),
                "version": self._functions.glGetString(0x1F02),
                "profile": str(actual.profile()),
                "frame_timing": "CPU paint submission including overlays; no forced GPU synchronization",
            }
            context.aboutToBeDestroyed.connect(self._cleanup)
            self.ready, self.error = True, ""
            self._model_dirty = True
        except Exception as exc:
            self._fail(exc)

    def _upload_mesh(self):
        result = self.controller.result
        source_triangles = np.empty((0, 3, 3), dtype=np.float64) if result is None else np.asarray(result.triangles, dtype=np.float64).reshape(-1, 3, 3)
        payload,outer,caps=_mesh_payload(self.controller,source_triangles)
        self._vao.bind()
        self._buffer.bind()
        data = payload.tobytes()
        self._buffer.allocate(data, len(data))
        self._program.bind()
        for location, offset, size in ((0,0,3),(1,12,3),(2,24,1),(3,28,1)):
            self._program.enableAttributeArray(location)
            self._program.setAttributeBuffer(location, _FLOAT, offset, size, 32)
        self._vao.release()
        self._buffer.release()
        self._program.release()
        segments = []
        for edge in (() if result is None else result.edges):
            points = np.asarray(edge, dtype=np.float64).reshape(-1, 3)
            if not np.isfinite(points).all():
                raise ValueError("Display edge contains nonfinite coordinates.")
            if len(points) > 1:
                segments.append(np.stack((points[:-1],points[1:]),axis=1).reshape(-1,3))
        lines = np.concatenate(segments) if segments else np.empty((0,3),dtype=np.float64)
        minimum,maximum=self.controller._stock_bounds()
        stock=stock_line_mask(lines.reshape(-1,2,3),minimum,maximum)
        line_payload=np.empty((len(lines),4),dtype=np.float32)
        line_payload[:,:3]=lines
        line_payload[:,3]=np.repeat(stock,2)
        self._edge_vao.bind()
        self._edge_buffer.bind()
        data = line_payload.tobytes()
        self._edge_buffer.allocate(data,len(data))
        self._line_program.bind()
        self._line_program.enableAttributeArray(0)
        self._line_program.setAttributeBuffer(0,_FLOAT,0,3,16)
        self._line_program.enableAttributeArray(1)
        self._line_program.setAttributeBuffer(1,_FLOAT,12,1,16)
        self._edge_vao.release()
        self._edge_buffer.release()
        self._line_program.release()
        self._triangle_vertices, self._edge_vertices = len(source_triangles)*3,len(lines)
        self._model_dirty = False
        self._upload_count += 1
        self.backend_info.update(triangles=len(source_triangles),line_segments=len(lines)//2,
                                 cap_triangles=int(caps.sum()),outer_triangles=int(outer.sum()),
                                 stock_line_segments=int(stock.sum()),uploads=self._upload_count)

    def _matrices(self):
        width,height=max(1,self.width()),max(1,self.height())
        basis,center,scale,offset=self.controller._camera(width,height)
        basis,center=np.asarray(basis,dtype=float),np.asarray(center,dtype=float)
        minimum,maximum=self.controller._stock_bounds()
        depth_range=max(float(np.linalg.norm(np.asarray(maximum)-minimum))*2,1.0)
        rows=np.zeros((4,4));rows[3,3]=1
        rows[0,:3]=basis[0]*(2*scale/width)
        rows[0,3]=2*offset[0]/width-1-np.dot(rows[0,:3],center)
        rows[1,:3]=basis[1]*(2*scale/height)
        rows[1,3]=1-2*offset[1]/height-np.dot(rows[1,:3],center)
        rows[2,:3]=-basis[2]/depth_range
        rows[2,3]=-np.dot(rows[2,:3],center)
        rotation=np.eye(4);rotation[:3,:3]=basis
        return QMatrix4x4(*map(float,rows.ravel())),QMatrix4x4(*map(float,rotation.ravel()))

    def paintGL(self):
        started=time.perf_counter()
        if not self.ready:
            return
        painter=None
        try:
            f=self._functions
            ratio=self.devicePixelRatioF()
            f.glViewport(0,0,max(1,round(self.width()*ratio)),max(1,round(self.height()*ratio)))
            f.glDisable(_SCISSOR_TEST)
            f.glDisable(0x0B44)  # CULL_FACE: cavity walls are two-sided.
            f.glDisable(0x0B90)  # STENCIL_TEST: reset QPainter clipping state.
            f.glColorMask(True,True,True,True)
            f.glDepthMask(True)
            f.glClearColor(0.05,0.09,0.15,1.0)
            f.glClear(_COLOR_BUFFER_BIT|_DEPTH_BUFFER_BIT)
            painter=QPainter(self)
            self.controller._paint_background(painter)
            painter.end();painter=None
            f.glBindFramebuffer(0x8D40,self.defaultFramebufferObject())
            f.glViewport(0,0,max(1,round(self.width()*ratio)),max(1,round(self.height()*ratio)))
            f.glDisable(_SCISSOR_TEST)
            f.glDisable(0x0B44)
            f.glDisable(0x0B90)
            if self._model_dirty:
                self._upload_mesh()
            mvp,rotation=self._matrices()
            xray=self.controller.render_mode=='X-ray'
            self._program.bind()
            self._program.setUniformValue(self._uniforms['u_mvp'],mvp)
            self._program.setUniformValue(self._uniforms['u_rotation'],rotation)
            self._program.setUniformValue(self._uniforms['u_mode'],1 if xray else 0)
            self._vao.bind()
            if xray:
                # Establish the opaque solid depth without painting its skin.
                # Edge visibility is then decided by GPU depth tests, never by
                # a Python loop over projected edge samples.
                f.glEnable(_DEPTH_TEST);f.glDepthMask(True);f.glDepthFunc(_LEQUAL)
                f.glDisable(_BLEND);f.glColorMask(False,False,False,False)
                f.glEnable(_POLYGON_OFFSET_FILL);f.glPolygonOffset(1.0,1.0)
                self._program.setUniformValue(self._uniforms['u_mode'],0)
                self._program.setUniformValue(self._uniforms['u_pass'],2)
                f.glDrawArrays(_TRIANGLES,0,self._triangle_vertices)
                f.glDisable(_POLYGON_OFFSET_FILL);f.glColorMask(True,True,True,True)
                f.glDisable(_DEPTH_TEST);f.glDepthMask(False)
                f.glEnable(_BLEND);f.glBlendFunc(_SRC_ALPHA,_ONE_MINUS_SRC_ALPHA)
                self._program.setUniformValue(self._uniforms['u_mode'],1)
                for draw_pass in (0,1):
                    self._program.setUniformValue(self._uniforms['u_pass'],draw_pass)
                    f.glDrawArrays(_TRIANGLES,0,self._triangle_vertices)
            else:
                f.glEnable(_DEPTH_TEST);f.glDepthMask(True);f.glDepthFunc(_LEQUAL)
                f.glDisable(_BLEND);f.glEnable(_POLYGON_OFFSET_FILL);f.glPolygonOffset(1.0,1.0)
                self._program.setUniformValue(self._uniforms['u_pass'],2)
                f.glDrawArrays(_TRIANGLES,0,self._triangle_vertices)
                f.glDisable(_POLYGON_OFFSET_FILL)
            self._vao.release();self._program.release()
            if self.controller.show_edges and self._edge_vertices:
                self._line_program.bind();self._line_program.setUniformValue(self._line_uniforms['u_mvp'],mvp)
                self._line_program.setUniformValue(self._line_uniforms['u_xray'],1 if xray else 0)
                self._edge_vao.bind()
                if xray:
                    f.glEnable(_DEPTH_TEST);f.glDepthMask(False)
                    f.glEnable(_BLEND);f.glBlendFunc(_SRC_ALPHA,_ONE_MINUS_SRC_ALPHA)
                    f.glDepthFunc(_GREATER)
                    self._line_program.setUniformValue(self._line_uniforms['u_hidden'],1)
                    f.glDrawArrays(_LINES,0,self._edge_vertices)
                    f.glDepthFunc(_LEQUAL)
                    self._line_program.setUniformValue(self._line_uniforms['u_hidden'],0)
                    f.glDrawArrays(_LINES,0,self._edge_vertices)
                else:
                    f.glEnable(_DEPTH_TEST);f.glDepthFunc(_LEQUAL);f.glDisable(_BLEND)
                    self._line_program.setUniformValue(self._line_uniforms['u_hidden'],0)
                    f.glDrawArrays(_LINES,0,self._edge_vertices)
                self._edge_vao.release();self._line_program.release()
            f.glDisable(_DEPTH_TEST);f.glDepthMask(True);f.glDisable(_BLEND);f.glColorMask(True,True,True,True)
            painter=QPainter(self)
            self.controller._paint_overlays(painter)
            painter.end();painter=None
            self.frame_count+=1
            self.last_frame_ms=(time.perf_counter()-started)*1000
        except Exception as exc:
            if painter is not None:
                painter.end()
            try:
                self._functions.glColorMask(True,True,True,True)
                self._functions.glDepthMask(True)
            except Exception:
                pass
            self._fail(exc)

    def _cleanup(self):
        try:
            self.makeCurrent()
            for resource in (self._buffer,self._edge_buffer,self._vao,self._edge_vao):
                if resource is not None:
                    resource.destroy()
            self.doneCurrent()
        except RuntimeError:
            pass
        self.ready=False


# A convenient compatibility alias for diagnostic callers.
is_supported = supports_opengl
