"""Native CAD display styles and isolation from editable/export geometry."""
import numpy as np
import pytest

from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_C0
from OCP.Quantity import Quantity_TOC_RGB, Quantity_TOC_sRGB
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from manifold_studio import cad_presentation as display
from manifold_studio import geometry, model
from manifold_studio.section_view import section_model


def faces(shape):
    ex = TopExp_Explorer(shape, TopAbs_FACE)
    while ex.More():
        yield TopoDS.Face_s(ex.Current())
        ex.Next()


def mesh_counts(shape):
    result = []
    for face in faces(shape):
        mesh = BRep_Tool.Triangulation_s(face, TopLoc_Location())
        result.append(None if mesh is None else (mesh.NbNodes(), mesh.NbTriangles(), mesh.Deflection()))
    return result


@pytest.fixture(scope="module")
def original():
    project = model.Project(block=model.Block(60, 50, 40), bores=[
        model.Bore("Blind stepped port", "TOP", 20, 20, [model.Step(16, 8), model.Step(8, 12)]),
        model.Bore("Through passage", "LEFT", 35, 30, [model.Step(8, 60)], through=True),
    ])
    return project, geometry.build_model(project)


def test_native_presentation_uses_fine_private_mesh_and_preserves_original(original):
    project, source = original
    before_meshes = mesh_counts(source.shape)
    before_triangles = source.triangles.copy()
    before_volume = geometry.shape_volume(source.shape)
    before_project = model.to_dict(project)
    obj = display.build_presentation(source.shape, (0, 0, 0), (60, 50, 40))
    assert not obj.Shape().IsSame(source.shape)
    assert BRepCheck_Analyzer(obj.Shape()).IsValid()
    assert geometry.shape_volume(obj.Shape()) == pytest.approx(before_volume, rel=1e-12)
    assert all(mesh is not None for mesh in mesh_counts(obj.Shape()))
    assert sum(mesh[1] for mesh in mesh_counts(obj.Shape())) > sum(mesh[1] for mesh in before_meshes)
    assert mesh_counts(source.shape) == before_meshes
    np.testing.assert_array_equal(source.triangles, before_triangles)
    assert model.to_dict(project) == before_project


def test_exact_faces_keep_blind_floor_and_shoulder_out_of_outer_stock(original):
    _, result = original
    assert display.face_style_counts(result.shape, (0, 0, 0), (60, 50, 40)) == {
        "stock": 6, "internal": 5, "cap": 0,
    }


@pytest.mark.parametrize("axis,position", [("X", 30), ("Y", 25), ("Z", 25)])
def test_exact_section_caps_are_identified_without_changing_full_manifold(original, axis, position):
    project, source = original
    before_volume = geometry.shape_volume(source.shape)
    cut = section_model(source, project.block, axis, position, False)
    counts = display.face_style_counts(cut.shape, (0, 0, 0), (60, 50, 40), (axis, position))
    assert counts["cap"] >= 1 and counts["stock"] >= 4
    obj = display.build_presentation(cut.shape, (0, 0, 0), (60, 50, 40), (axis, position))
    cap_faces = [f for f in faces(obj.Shape())
                 if display._face_kind(f, (0, 0, 0), (60, 50, 40), ("XYZ".index(axis), position)) == "cap"]
    for face in cap_faces:
        aspect = obj.CustomAspects(face).ShadingAspect().Aspect()
        np.testing.assert_allclose(aspect.InteriorColor().Values(Quantity_TOC_sRGB), display.CAP_COLOR, atol=1e-6)
        assert aspect.FrontMaterial().Transparency() == 0
    assert geometry.shape_volume(source.shape) == pytest.approx(before_volume, rel=1e-12)


def test_xray_separates_outer_stock_from_internal_passage_faces(original):
    _, result = original
    obj = display.build_presentation(result.shape, (0, 0, 0), (60, 50, 40), mode="X-ray")
    kinds = set()
    for face in faces(obj.Shape()):
        kind = display._face_kind(face, (0, 0, 0), (60, 50, 40), None)
        aspect = obj.CustomAspects(face).ShadingAspect().Aspect()
        assert aspect.FrontMaterial().Transparency() == pytest.approx(display.XRAY_TRANSPARENCY[kind])
        if kind == "internal":
            np.testing.assert_allclose(aspect.InteriorColor().Values(Quantity_TOC_sRGB), display.INTERNAL_COLOR, atol=1e-6)
        kinds.add(kind)
    assert kinds == {"stock", "internal"}


@pytest.mark.parametrize("show_edges", [True, False])
def test_cad_boundary_setting_suppresses_isolines_and_smooth_seams(show_edges):
    shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
    obj = display.build_presentation(shape, (0, 0, 0), (10, 20, 30), show_edges=show_edges)
    drawer = obj.Attributes()
    assert drawer.FaceBoundaryDraw() is show_edges
    assert drawer.FaceBoundaryUpperContinuity() == GeomAbs_C0
    assert drawer.UIsoAspect().Number() == drawer.VIsoAspect().Number() == 0
    assert not drawer.IsoOnPlane() and not drawer.IsoOnTriangulation()


def test_stock_face_classification_uses_source_coordinate_precision():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec
    shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
    move = gp_Trsf()
    move.SetTranslation(gp_Vec(1000.123, 0, 0))
    shifted = BRepBuilderAPI_Transform(shape, move, True).Shape()
    assert display.face_style_counts(shifted, (1000.123, 0, 0), (1010.123, 20, 30)) == {
        "stock": 6, "internal": 0, "cap": 0,
    }


def test_display_palette_is_converted_from_srgb_instead_of_brightening_linear_values():
    color = display._color(display.BODY_COLOR)
    np.testing.assert_allclose(color.Values(Quantity_TOC_sRGB), display.BODY_COLOR, atol=1e-6)
    # A middle sRGB gray carries much less linear energy than the same number
    # interpreted directly as linear RGB; this prevents washed-out surfaces.
    assert all(linear < srgb for linear, srgb in zip(color.Values(Quantity_TOC_RGB), display.BODY_COLOR))
    assert max(display.BODY_COLOR) - min(display.BODY_COLOR) < 0.06


def test_studio_lighting_replaces_defaults_and_follows_camera_without_accumulating_lights():
    from OCP.Aspect import Aspect_DisplayConnection
    from OCP.OpenGl import OpenGl_GraphicDriver
    from OCP.V3d import V3d_Viewer
    viewer = V3d_Viewer(OpenGl_GraphicDriver(Aspect_DisplayConnection(), False))
    viewer.SetDefaultLights()
    viewer.SetLightOn()
    first = display.configure_lighting(viewer)
    assert len(tuple(viewer.DefinedLights())) == len(tuple(viewer.ActiveLights())) == 3
    assert [light.Intensity() for light in first] == pytest.approx([0.18, 0.60, 0.22])
    assert [light.IsHeadlight() for light in first] == [False, True, True]
    for light in first:
        rgb = light.Color().Values(Quantity_TOC_sRGB)
        assert max(rgb) - min(rgb) < 0.05
    for light in first[1:]:
        assert light.Direction().Z() < 0
        assert abs(light.Direction().X()) > 0.2
    second = display.configure_lighting(viewer)
    assert len(tuple(viewer.DefinedLights())) == len(tuple(viewer.ActiveLights())) == 3
    assert {light.GetId() for light in first}.isdisjoint(light.GetId() for light in second)


@pytest.mark.parametrize("low,high,cap,mode", [
    ((0, 0), (10, 20, 30), None, "Solid"),
    ((0, 0, 0), (10, float("nan"), 30), None, "Solid"),
    ((0, 0, 0), (0, 20, 30), None, "Solid"),
    ((0, 0, 0), (10, 20, 30), ("Q", 5), "Solid"),
    ((0, 0, 0), (10, 20, 30), ("Z", float("inf")), "Solid"),
    ((0, 0, 0), (10, 20, 30), None, "Unknown"),
])
def test_invalid_display_settings_do_not_touch_the_source_shape(low, high, cap, mode):
    shape = BRepPrimAPI_MakeBox(10, 20, 30).Shape()
    with pytest.raises(ValueError):
        display.build_presentation(shape, low, high, cap, mode)
    assert all(mesh is None for mesh in mesh_counts(shape))
