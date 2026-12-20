"""Precision and fallback regressions independent of a graphics driver."""
from types import SimpleNamespace
import numpy as np
import pytest

from manifold_studio import gl_viewport as gl


def test_large_coordinate_cap_is_classified_before_float32_storage():
    plane=1000.123
    triangles=np.array([[[plane,0,0],[plane,20,0],[plane,0,10]],
                        [[plane+.00002,0,0],[plane+.00002,20,0],[plane+.00002,0,10]]])
    original=triangles.copy()
    received=[]
    def caps(source):
        received.append(source.dtype)
        return np.all(np.abs(source[:,:,0]-plane)<=1e-5,axis=1)
    controller=SimpleNamespace(_stock_triangle_mask=lambda source:np.zeros(len(source),bool),
                               _cap_triangle_mask=caps)
    data,outer,cap=gl._mesh_payload(controller,triangles)
    assert received==[np.dtype('float64')]
    assert abs(float(np.float32(plane))-plane)>1e-5
    assert cap.tolist()==[1,0]
    assert np.all(data[0,:,7]==1) and np.all(data[1,:,7]==0)
    assert data.dtype==np.float32
    assert np.array_equal(triangles,original)


def test_stock_edge_flags_require_two_shared_stock_planes_in_source_precision():
    x=1000.123
    lines=np.array([[[x,0,0],[x,20,0]],[[x,5,2],[x,10,3]],
                    [[x,0,0],[x+10,20,0]]])
    assert gl.stock_line_mask(lines,(x,0,0),(x+100,20,10)).tolist()==[True,False,False]


@pytest.mark.parametrize('platform',['offscreen','minimal'])
def test_unsupported_platform_never_attempts_native_context(monkeypatch,platform):
    monkeypatch.setattr(gl,'QGuiApplication',SimpleNamespace(instance=lambda:SimpleNamespace(platformName=lambda:platform)))
    monkeypatch.setattr(gl,'QOpenGLContext',lambda:pytest.fail('Native context must not be requested'))
    assert not gl.supports_opengl()


def test_explicit_software_setting_never_attempts_native_context(monkeypatch):
    monkeypatch.setenv('MANIFOLD_STUDIO_RENDERER','software')
    monkeypatch.delenv('QT_QPA_PLATFORM',raising=False)
    monkeypatch.setattr(gl,'QGuiApplication',SimpleNamespace(instance=lambda:SimpleNamespace(platformName=lambda:'windows')))
    monkeypatch.setattr(gl,'QOpenGLContext',lambda:pytest.fail('Native context must not be requested'))
    assert not gl.supports_opengl()
