"""Visible mouth selection follows source entry geometry, without per-click CAD."""
import copy
import math

import numpy as np
import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

from manifold_studio import imported_models, model
from manifold_studio.feature_picking import ImportedMouthCache, MouthFootprint, pick_feature
from manifold_studio.geometry import bore_axis


def camera_for_face(block, face):
    dimensions = np.array((block.width, block.depth, block.height))
    feature = model.Bore("Camera", face, 0, 0, [])
    _, inward = bore_axis(model.Project(block=block), feature)
    eye = -np.array(inward)
    right = np.array((0., 1., 0.) if face in ("LEFT", "RIGHT") else (1., 0., 0.))
    return np.array((right, np.cross(eye, right), eye)), dimensions / 2, 3., np.array((300., 250.))


def screen(camera, point):
    basis, center, scale, offset = camera
    projected = (np.asarray(point) - center) @ basis.T
    return offset + scale * projected[:2] * (1, -1)


def face_point(project, face, u, v):
    return bore_axis(project, model.Bore("Pointer", face, u, v, []))[0]


@pytest.mark.parametrize("face", model.FACES)
def test_six_face_parametric_selection_uses_mouth_not_deeper_maximum(face):
    bore = model.Bore("Original stepped cutter", face, 40, 35, [model.Step(6, 8), model.Step(18, 10)])
    project = model.Project(block=model.Block(100, 80, 70), bores=[bore])
    camera = camera_for_face(project.block, face)
    hit = pick_feature(project, camera, screen(camera, face_point(project, face, 42, 35)))
    assert hit.feature_id == bore.id and hit.hit.face == face
    assert pick_feature(project, camera, screen(camera, face_point(project, face, 45, 35))) is None
    bore.enabled = False
    assert pick_feature(project, camera, screen(camera, face_point(project, face, 40, 35))) is None


def test_wall_blank_space_hidden_and_opposite_mouths_do_not_select():
    project = model.Project(bores=[model.Bore("Back cavity", "BOTTOM", 40, 35, [model.Step(10, 15)])])
    camera = camera_for_face(project.block, "TOP")
    pointer = screen(camera, face_point(project, "TOP", 40, 35))
    assert pick_feature(project, camera, pointer) is None
    project.bores[0].face = "TOP"
    assert pick_feature(project, camera, screen(camera, face_point(project, "TOP", 60, 35))) is None
    assert pick_feature(project, camera, (-1000, -1000)) is None


def test_overlap_prefers_current_selection_then_nearest_center_then_project_order():
    first = model.Bore("First", "TOP", 40, 35, [model.Step(12, 15)])
    second = model.Bore("Second", "TOP", 43, 35, [model.Step(12, 15)])
    project = model.Project(bores=[first, second])
    camera = camera_for_face(project.block, "TOP")
    pointer = screen(camera, face_point(project, "TOP", 42, 35))
    assert pick_feature(project, camera, pointer).feature_id == second.id
    assert pick_feature(project, camera, pointer, selected_id=first.id).feature_id == first.id
    first.u = second.u
    assert pick_feature(project, camera, pointer).feature_id == first.id


def write_original_shape(shape, path):
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    return imported_models.make_cavity(info, "TOP", 40, 35, source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)


@pytest.fixture
def original_rectangular_cutter(tmp_path):
    solid = BRepPrimAPI_MakeBox(gp_Pnt(-4, -2, 0), 8, 4, 20).Shape()
    post = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(2, 0, 0), gp_Dir(0, 0, 1)), .6, 20).Shape()
    return write_original_shape(BRepAlgoAPI_Cut(solid, post).Shape(), tmp_path / "original-mouth.step")


@pytest.mark.parametrize("face", model.FACES)
def test_rotated_asymmetric_imported_mouth_preserves_cap_holes_on_six_faces(original_rectangular_cutter, face):
    feature = original_rectangular_cutter
    feature.face, feature.rotation_degrees = face, 37
    project = model.Project(block=model.Block(100, 80, 70), imported_cavities=[feature])
    footprints = ImportedMouthCache().prepare(project)
    assert feature.id in footprints
    footprint = footprints[feature.id]
    assert footprint.contains(-3, 1)
    assert not footprint.contains(2, 0)  # Actual solid post, not cavity opening.
    assert not footprint.contains(0, 3)
    camera = camera_for_face(project.block, face)
    angle = math.radians(37)
    for x, y, expected in ((-3, 1, True), (2, 0, False), (0, 3, False)):
        rx, ry = x * math.cos(angle) - y * math.sin(angle), x * math.sin(angle) + y * math.cos(angle)
        world_v = ry * (-1 if face in ("TOP", "FRONT", "RIGHT") else 1)
        pointer = screen(camera, face_point(project, face, feature.u + rx, feature.v + world_v))
        hit = pick_feature(project, camera, pointer, footprints)
        assert (hit is not None) is expected
        if expected:
            assert hit.feature_id == feature.id


def test_source_cap_ignores_larger_deeper_cutter_step(tmp_path):
    entrance = BRepPrimAPI_MakeCylinder(3, 20).Shape()
    lower = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 10), gp_Dir(0, 0, 1)), 8, 10).Shape()
    feature = write_original_shape(BRepAlgoAPI_Fuse(entrance, lower).Shape(), tmp_path / "original-stepped.step")
    project = model.Project(imported_cavities=[feature])
    footprints = ImportedMouthCache().prepare(project)
    assert footprints[feature.id].contains(2, 0)
    assert not footprints[feature.id].contains(5, 0)


def test_cache_reuses_source_for_moves_rotation_and_duplicates_without_kernel_or_io(original_rectangular_cutter, monkeypatch):
    import manifold_studio.feature_picking as picking
    feature = original_rectangular_cutter
    project = model.Project(imported_cavities=[feature])
    cache = ImportedMouthCache()
    original = cache.prepare(project)[feature.id]
    monkeypatch.setattr(picking, "_entry_footprint", lambda *_: pytest.fail("Moving an existing source should reuse its mouth polygons"))
    monkeypatch.setattr(imported_models, "inspect_step", lambda *_: pytest.fail("Picking cannot reread source geometry"))
    duplicate = copy.deepcopy(feature)
    duplicate.id = "another-original-fixture"
    duplicate.u, duplicate.rotation_degrees = 75, 90
    feature.u, feature.v = 50, 40
    project.imported_cavities.append(duplicate)
    footprints = cache.prepare(project)
    assert footprints[feature.id] is footprints[duplicate.id] is original
    camera = camera_for_face(project.block, "TOP")
    pointer = screen(camera, face_point(project, "TOP", 50, 40))
    assert pick_feature(project, camera, pointer, footprints).feature_id == feature.id
    duplicate.enabled = False
    assert duplicate.id not in cache.prepare(project)


def test_missing_or_disabled_imports_have_no_guess_based_mouth(tmp_path):
    feature = model.ImportedCavity("Missing", str(tmp_path / "missing.step"), "a" * 64, "TOP", 40, 35, frame_confirmed=True)
    project = model.Project(imported_cavities=[feature])
    cache = ImportedMouthCache()
    assert cache.prepare(project) == {}
    assert feature.id in cache.errors
    feature.enabled = False
    assert cache.prepare(project) == {} and cache.errors == {}


def test_polygon_union_supports_disjoint_cap_faces():
    left = np.array(((-4, -1), (-2, -1), (-2, 1), (-4, 1)))
    right = np.array(((2, -1), (4, -1), (4, 1), (2, 1)))
    footprint = MouthFootprint(((left,), (right,)))
    assert footprint.contains(-3, 0) and footprint.contains(3, 0)
    assert not footprint.contains(0, 0) and not footprint.contains(float("nan"), 0)
