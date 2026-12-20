import copy
import math

import numpy as np
import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from manifold_studio import geometry, model
from manifold_studio.imported_models import shape_bounds
from manifold_studio.section_view import section_model


@pytest.mark.parametrize("axis,position", [("X", 12), ("Y", 7), ("Z", 6)])
@pytest.mark.parametrize("keep_positive", [False, True])
def test_plain_block_section_has_exact_capped_volume_and_bounds(axis, position, keep_positive):
    block = model.Block(40, 30, 20)
    original = geometry.build_model(model.Project(block=block))
    section = section_model(original, block, axis, position, keep_positive)
    dimensions = (40, 30, 20)
    index = ("X", "Y", "Z").index(axis)
    length = dimensions[index] - position if keep_positive else position
    expected = 40 * 30 * 20 * length / dimensions[index]
    assert section.volume == pytest.approx(expected, rel=1e-10)
    assert BRepCheck_Analyzer(section.shape).IsValid()
    assert section.triangles.shape == (12, 3, 3)
    bounds = shape_bounds(section.shape)
    assert bounds[index if keep_positive else index + 3] == pytest.approx(position, abs=1e-7)
    assert np.isfinite(section.triangles).all()


def test_section_through_bore_keeps_cavity_open_and_caps_only_remaining_material():
    block = model.Block(40, 30, 20)
    project = model.Project(block=block, bores=[
        model.Bore("Through port", "TOP", 20, 15, [model.Step(8, 1)], through=True)
    ])
    original = geometry.build_model(project)
    section = section_model(original, block, "x", 20)
    assert section.volume == pytest.approx(20 * 30 * 20 - math.pi * 4**2 * 20 / 2, rel=1e-9)
    assert BRepClass3d_SolidClassifier(section.shape, gp_Pnt(19.999, 15, 10), 1e-7).State() == TopAbs_OUT
    assert BRepClass3d_SolidClassifier(section.shape, gp_Pnt(19.999, 22, 10), 1e-7).State() == TopAbs_IN
    cap_triangles = section.triangles[np.all(np.isclose(section.triangles[:, :, 0], 20, atol=1e-7), axis=1)]
    cap_area = np.linalg.norm(np.cross(cap_triangles[:, 1] - cap_triangles[:, 0], cap_triangles[:, 2] - cap_triangles[:, 0]), axis=1).sum() / 2
    assert cap_area == pytest.approx(30 * 20 - 8 * 20, abs=1e-6)
    kinds = []
    explorer = TopExp_Explorer(section.shape, TopAbs_FACE)
    while explorer.More():
        kinds.append(BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())).GetType())
        explorer.Next()
    assert GeomAbs_Cylinder in kinds  # Sectioning does not replace curves with a mesh.
    complement = section_model(original, block, "X", 20, True)
    assert section.volume + complement.volume == pytest.approx(original.volume, rel=1e-9)


def test_disconnected_capped_pieces_are_valid_for_display():
    # A U-shaped solid has its only bridge on the side being removed.
    left = BRepPrimAPI_MakeBox(10, 20, 20).Shape()
    right = BRepPrimAPI_MakeBox(gp_Pnt(20, 0, 0), 10, 20, 20).Shape()
    bridge = BRepPrimAPI_MakeBox(gp_Pnt(10, 0, 0), 10, 5, 20).Shape()
    shape = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(left, bridge).Shape(), right).Shape()
    original = geometry.BuildResult(shape, geometry._mesh(shape), geometry._display_edges(shape), 9000, 3000)
    section = section_model(original, model.Block(30, 20, 20), "Y", 10, True)
    explorer = TopExp_Explorer(section.shape, TopAbs_SOLID)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    assert count == 2
    assert BRepCheck_Analyzer(section.shape).IsValid()
    assert section.volume == pytest.approx(4000, abs=1e-7)


def test_section_never_mutates_project_original_result_or_export(tmp_path):
    project = model.demo_project()
    original = geometry.build_model(project)
    saved_project = copy.deepcopy(project)
    triangles = original.triangles.copy()
    edges = [edge.copy() for edge in original.edges]
    bounds = shape_bounds(original.shape)
    volume = original.volume
    section = section_model(original, project.block, "Z", 24)
    assert section.volume < volume
    assert project == saved_project
    assert geometry.shape_volume(original.shape) == pytest.approx(volume, rel=1e-10)
    assert shape_bounds(original.shape) == pytest.approx(bounds, abs=1e-8)
    assert np.array_equal(original.triangles, triangles)
    assert all(np.array_equal(edge, old) for edge, old in zip(original.edges, edges))
    assert not np.shares_memory(section.triangles, original.triangles)
    export = tmp_path / "full-manifold.step"
    geometry.export_step(project, export)
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(export)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    assert geometry.shape_volume(reader.OneShape()) == pytest.approx(volume, rel=1e-8)


@pytest.mark.parametrize("position,positive", [(0, False), (20, True)])
def test_empty_endpoint_has_clear_error(position, positive):
    block = model.Block(40, 30, 20)
    original = geometry.build_model(model.Project(block=block))
    with pytest.raises(geometry.GeometryError, match="no visible solid material"):
        section_model(original, block, "Z", position, positive)


@pytest.mark.parametrize("position,positive", [(0, True), (20, False)])
def test_full_endpoint_is_an_independent_exact_copy(position, positive):
    block = model.Block(40, 30, 20)
    original = geometry.build_model(model.Project(block=block))
    section = section_model(original, block, "Z", position, positive)
    assert not section.shape.IsSame(original.shape)
    assert section.volume == pytest.approx(original.volume, rel=1e-10)
    assert not np.shares_memory(original.triangles, section.triangles)


@pytest.mark.parametrize("axis,position,positive", [
    ("A", 5, False), (None, 5, False), ("X", -1, False), ("X", 41, False),
    ("X", float("nan"), False), ("X", float("inf"), False), ("X", True, False),
    ("X", "5", False), ("X", 5, 1),
])
def test_invalid_section_settings_are_rejected_without_affecting_original(axis, position, positive):
    block = model.Block(40, 30, 20)
    original = geometry.build_model(model.Project(block=block))
    volume_before = original.volume
    with pytest.raises(geometry.GeometryError):
        section_model(original, block, axis, position, positive)
    assert original.volume == volume_before
