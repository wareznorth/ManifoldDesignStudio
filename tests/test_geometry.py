import csv
import json
import math
import struct

import numpy as np
import pytest
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from manifold_studio.geometry import (
    GeometryError, bore_axis, build_model, export_schedule, export_step,
    export_stl, shape_volume,
)
from manifold_studio.model import Block, Bore, FACES, Project, Step, demo_project, face_dimensions


def classify(shape, point):
    return BRepClass3d_SolidClassifier(shape, gp_Pnt(*point), 1e-7).State()


def test_plain_block_exact_mass_mesh_and_bounds():
    result = build_model(Project(block=Block(30, 20, 10)))
    assert result.volume == pytest.approx(6000, abs=1e-8)
    assert result.removed_volume == pytest.approx(0, abs=1e-8)
    assert result.triangles.shape == (12, 3, 3)
    assert np.all(np.isfinite(result.triangles))
    assert np.allclose(result.triangles.min(axis=(0, 1)), [0, 0, 0])
    assert np.allclose(result.triangles.max(axis=(0, 1)), [30, 20, 10])
    assert len(result.edges) == 12


@pytest.mark.parametrize("face", FACES)
@pytest.mark.parametrize("through", [False, True])
def test_six_face_orientation_and_exact_blind_through_volume(face, through):
    block = Block(50, 40, 30)
    u, v, thickness = face_dimensions(block, face)
    bore = Bore("Port", face, u / 2, v / 2, [Step(6, 8)], through=through)
    project = Project(block=block, bores=[bore])
    result = build_model(project)
    cut_length = thickness if through else 8
    assert result.removed_volume == pytest.approx(math.pi * 3**2 * cut_length, rel=1e-9)
    entrance, direction = bore_axis(project, bore)
    inside_cut = [entrance[i] + direction[i] * 4 for i in range(3)]
    far_point = [entrance[i] + direction[i] * (thickness - 2) for i in range(3)]
    assert classify(result.shape, inside_cut) == TopAbs_OUT
    assert classify(result.shape, far_point) == (TopAbs_OUT if through else TopAbs_IN)


@pytest.mark.parametrize("through", [False, True])
def test_stepped_cavity_exact_shoulders_and_volume(through):
    project = Project(block=Block(60, 50, 40), bores=[
        Bore("Cavity", "TOP", 30, 25, [Step(20, 5), Step(14, 10), Step(8, 7)], through=through)
    ])
    result = build_model(project)
    final_length = 25 if through else 7
    expected = math.pi * (10**2 * 5 + 7**2 * 10 + 4**2 * final_length)
    assert result.removed_volume == pytest.approx(expected, rel=1e-9)
    assert classify(result.shape, (38, 25, 38)) == TopAbs_OUT
    assert classify(result.shape, (38, 25, 32)) == TopAbs_IN
    assert classify(result.shape, (35, 25, 28)) == TopAbs_OUT
    assert classify(result.shape, (35, 25, 22)) == TopAbs_IN


def test_crossed_holes_remove_union_not_sum_of_cylinder_volumes():
    radius = 3
    project = Project(block=Block(40, 40, 30), bores=[
        Bore("X", "LEFT", 20, 15, [Step(2 * radius, 1)], through=True),
        Bore("Y", "FRONT", 20, 15, [Step(2 * radius, 1)], through=True),
    ])
    result = build_model(project)
    expected_union = 2 * math.pi * radius**2 * 40 - 16 * radius**3 / 3
    assert result.removed_volume == pytest.approx(expected_union, rel=1e-7)
    assert BRepCheck_Analyzer(result.shape).IsValid()


def test_disabled_bore_does_not_cut_and_invalid_edits_never_export(tmp_path):
    project = Project(bores=[Bore("Disabled", "TOP", 30, 30, [Step(10, 15)], enabled=False)])
    assert build_model(project).removed_volume == pytest.approx(0, abs=1e-6)
    project.block.width = float("nan")
    for exporter, suffix in ((export_step, ".step"), (export_stl, ".stl"), (export_schedule, ".csv")):
        destination = tmp_path / ("keep" + suffix)
        destination.write_text("existing", encoding="utf-8")
        with pytest.raises(GeometryError):
            exporter(project, destination)
        assert destination.read_text(encoding="utf-8") == "existing"


def test_blind_breakthrough_rejected_before_kernel_and_through_removes_exact_stock_depth():
    project = Project(block=Block(50, 40, 30), bores=[Bore("Port", "TOP", 25, 20, [Step(6, 30)])])
    with pytest.raises(GeometryError, match="enable Through"):
        build_model(project)
    project.bores[0].through = True
    assert build_model(project).removed_volume == pytest.approx(math.pi * 3**2 * 30, rel=1e-9)


def test_step_roundtrip_is_one_valid_exact_solid_in_mm(tmp_path):
    project = demo_project()
    expected = build_model(project)
    destination = tmp_path / "manifold.step"
    export_step(project, destination)
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(destination)) == IFSelect_RetDone
    assert reader.TransferRoots() >= 1
    shape = reader.OneShape()
    assert BRepCheck_Analyzer(shape).IsValid()
    assert shape_volume(shape) == pytest.approx(expected.volume, rel=1e-8)
    assert "SI_UNIT(.MILLI.,.METRE.)" in destination.read_text(encoding="ascii")


def test_stl_binary_facets_are_closed_and_approximate_exact_volume(tmp_path):
    project = Project(block=Block(40, 30, 20), bores=[Bore("Port", "TOP", 20, 15, [Step(8, 10)])])
    destination = tmp_path / "manifold.stl"
    export_stl(project, destination)
    data = destination.read_bytes()
    count, = struct.unpack_from("<I", data, 80)
    assert len(data) == 84 + 50 * count
    triangles = np.array([struct.unpack_from("<12fH", data, 84 + i * 50)[3:12] for i in range(count)]).reshape((-1, 3, 3))
    assert np.isfinite(triangles).all()
    # Oriented mesh volume independently checks STL geometry and winding.
    mesh_volume = np.einsum("ij,ij->i", triangles[:, 0], np.cross(triangles[:, 1], triangles[:, 2])).sum() / 6
    assert mesh_volume == pytest.approx(build_model(project).volume, rel=0.002)
    edge_counts = {}
    for tri in triangles:
        points = [tuple(np.round(v, 5)) for v in tri]
        for i, j in ((0, 1), (1, 2), (2, 0)):
            key = tuple(sorted((points[i], points[j])))
            edge_counts[key] = edge_counts.get(key, 0) + 1
    assert set(edge_counts.values()) == {2}


def test_schedule_has_resolved_depths_and_disabled_status(tmp_path):
    project = Project(bores=[Bore("Stepped, through", "TOP", 30, 30, [Step(16, 8), Step(8, 1)], through=True, enabled=False)])
    destination = tmp_path / "schedule.csv"
    export_schedule(project, destination)
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2
    assert rows[0]["name"] == "Stepped, through"
    assert rows[-1]["start_depth_mm"] == "8"
    assert rows[-1]["end_depth_mm"] == "50"
    assert rows[-1]["length_mm"] == "42"
    assert rows[-1]["enabled"] == "False"


@pytest.mark.parametrize("face", FACES)
@pytest.mark.parametrize("diameters", [(16, 8), (8, 16), (12, 0)])
def test_cones_have_analytic_volume_and_correct_six_face_orientation(face, diameters):
    block = Block(60, 50, 40)
    u, v, thickness = face_dimensions(block, face)
    start_diameter, end_diameter = diameters
    length = 12
    bore = Bore("Conical profile", face, u / 2, v / 2, [Step(start_diameter, length, end_diameter)])
    project = Project(block=block, bores=[bore])
    result = build_model(project)
    r0, r1 = start_diameter / 2, end_diameter / 2
    expected = math.pi * length * (r0*r0 + r0*r1 + r1*r1) / 3
    assert result.removed_volume == pytest.approx(expected, rel=1e-8, abs=1e-6)
    entrance, direction = bore_axis(project, bore)
    radial = (1, 0, 0) if face in ("TOP", "BOTTOM", "FRONT", "BACK") else (0, 1, 0)
    for fraction in (0.2, 0.8):
        radius = r0 + (r1-r0) * fraction
        inside = [entrance[i] + direction[i]*length*fraction + radial[i]*radius*0.7 for i in range(3)]
        outside = [entrance[i] + direction[i]*length*fraction + radial[i]*radius*1.3 for i in range(3)]
        assert classify(result.shape, inside) == TopAbs_OUT
        assert classify(result.shape, outside) == TopAbs_IN
    beyond = [entrance[i] + direction[i]*(length+1) for i in range(3)]
    assert classify(result.shape, beyond) == TopAbs_IN


def test_cone_between_cylinders_preserves_exact_shoulder_locations():
    project = Project(block=Block(60, 50, 40), bores=[
        Bore("Form profile", "TOP", 30, 25, [Step(20, 5), Step(20, 4, 10), Step(10, 8), Step(10, 3, 0)])
    ])
    result = build_model(project)
    expected = math.pi * (100*5 + 4*(100+50+25)/3 + 25*8 + 3*25/3)
    assert result.removed_volume == pytest.approx(expected, rel=1e-8)
    assert classify(result.shape, (37.5, 25, 34)) == TopAbs_OUT
    assert classify(result.shape, (37.5, 25, 32)) == TopAbs_IN
    assert classify(result.shape, (34, 25, 24)) == TopAbs_OUT
    assert classify(result.shape, (34, 25, 21)) == TopAbs_IN


def test_cone_step_stl_roundtrip_and_schedule_provenance(tmp_path):
    source = {"id": "example:1", "vendor": "Example", "name": "Form cavity", "units": "mm",
              "profile": {"angle": 59, "original_diameter": "10.0"}}
    project = Project(block=Block(40, 30, 30), bores=[
        Bore("Tipped bore", "TOP", 20, 15, [Step(10, 8), Step(10, 4, 0)], library_source=source)
    ])
    expected = build_model(project)
    step_path, stl_path, csv_path = [tmp_path / name for name in ("cone.step", "cone.stl", "cone.csv")]
    export_step(project, step_path)
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(step_path)) == IFSelect_RetDone
    assert reader.TransferRoots() >= 1
    assert shape_volume(reader.OneShape()) == pytest.approx(expected.volume, rel=1e-8)
    export_stl(project, stl_path)
    raw = stl_path.read_bytes()
    count, = struct.unpack_from("<I", raw, 80)
    facets = np.array([struct.unpack_from("<12fH", raw, 84+i*50)[3:12] for i in range(count)]).reshape((-1,3,3))
    mesh_volume = np.einsum("ij,ij->i", facets[:,0], np.cross(facets[:,1], facets[:,2])).sum()/6
    assert mesh_volume == pytest.approx(expected.volume, rel=0.002)
    export_schedule(project, csv_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[-1]["diameter_mm"] == "10"
    assert rows[-1]["end_diameter_mm"] == "0"
    assert rows[-1]["end_depth_mm"] == "12"
    assert rows[-1]["library_source_id"] == "example:1"
    assert rows[-1]["library_vendor"] == "Example"
    assert json.loads(rows[-1]["library_source_json"]) == source
