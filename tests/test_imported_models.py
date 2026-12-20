import copy
import csv
import json
import math
from pathlib import Path
import shutil

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.GeomAbs import GeomAbs_Sphere
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_OUT
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound

from manifold_studio import geometry, model
from manifold_studio.imported_models import (
    CAD_LOCK, ImportedModelError, inspect_step, make_cavity, placed_shape,
    prepare_cutter, prepare_reviewed_cutter, preview_cavity, shape_bounds,
)


def write_step(shape, path, units="MM"):
    with CAD_LOCK:
        writer = STEPControl_Writer()
        Interface_Static.SetCVal_s("write.step.unit", units)
        try:
            assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
            assert writer.Write(str(path)) == IFSelect_RetDone
        finally:
            Interface_Static.SetCVal_s("write.step.unit", "MM")


@pytest.fixture(scope="module")
def round_cutter(tmp_path_factory):
    directory = tmp_path_factory.mktemp("exact-step-assets")
    cylinder = BRepPrimAPI_MakeCylinder(3, 6).Shape()
    sphere = BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 6), 3).Shape()
    shape = BRepAlgoAPI_Fuse(cylinder, sphere).Shape()
    path = directory / "rounded-cavity.step"
    write_step(shape, path)
    return path, math.pi * (3**2 * 6 + 2 * 3**3 / 3)


def cavity_for(path, face="TOP", u=30, v=25, **kwargs):
    info = inspect_step(path)
    return make_cavity(info, face, u, v, source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0), **kwargs)


def surface_kinds(shape):
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    kinds = []
    while explorer.More():
        kinds.append(BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())).GetType())
        explorer.Next()
    return kinds


@pytest.mark.parametrize("face", model.FACES)
def test_exact_curved_cutter_preserved_and_cut_on_all_six_faces(round_cutter, face):
    path, expected_volume = round_cutter
    block = model.Block(60, 50, 40)
    face_u, face_v, _ = model.face_dimensions(block, face)
    cavity = cavity_for(path, face, face_u / 2, face_v / 2)
    project = model.Project(block=block, imported_cavities=[cavity])
    positioned = placed_shape(project, cavity)
    assert GeomAbs_Sphere in surface_kinds(positioned)
    assert geometry.shape_volume(positioned) == pytest.approx(expected_volume, rel=1e-9)
    result = geometry.build_model(project)
    assert result.removed_volume == pytest.approx(expected_volume, rel=1e-9)
    entrance, direction = geometry.bore_axis(project, cavity)
    inside_cut = gp_Pnt(*(entrance[i] + direction[i] * 2 for i in range(3)))
    beyond_tip = gp_Pnt(*(entrance[i] + direction[i] * 12 for i in range(3)))
    assert BRepClass3d_SolidClassifier(result.shape, inside_cut, 1e-7).State() == TopAbs_OUT
    assert BRepClass3d_SolidClassifier(result.shape, beyond_tip, 1e-7).State() == TopAbs_IN


def test_step_inch_units_normalized_once_to_mm(tmp_path):
    source = tmp_path / "inch.step"
    write_step(BRepPrimAPI_MakeCylinder(12.7, 25.4).Shape(), source, "INCH")
    info = inspect_step(source)
    assert "INCH" in info.source_units
    assert info.bounds_mm == pytest.approx((-12.7, -12.7, 0, 12.7, 12.7, 25.4), abs=1e-7)
    assert info.volume_mm3 == pytest.approx(math.pi * 12.7**2 * 25.4, rel=1e-9)


def test_reviewed_cutter_normalizes_non_z_source_independently_of_target(tmp_path):
    path = tmp_path / "asymmetric-x-cutter.step"
    write_step(BRepPrimAPI_MakeBox(gp_Pnt(0, -2, -4), 20, 5, 9).Shape(), path)
    info = inspect_step(path)
    cavity = make_cavity(info, "TOP", 0, 0, source_origin=(0, 0, 0),
                         source_axis=(1, 0, 0), source_u=(0, 1, 0),
                         rotation_degrees=90)
    canonical = prepare_reviewed_cutter(cavity)
    # Source +Y becomes canonical +X; source +Z becomes canonical +Y.
    # Target coordinates and target rotation are intentionally deferred.
    assert shape_bounds(canonical) == pytest.approx((-2, -4, 0, 3, 5, 20), abs=1e-7)
    assert geometry.shape_volume(canonical) == pytest.approx(20 * 5 * 9, rel=1e-9)
    cavity.u, cavity.v = 30, 25
    project = model.Project(block=model.Block(60, 50, 40), imported_cavities=[cavity])
    positioned = placed_shape(project, cavity)
    # On TOP, inward is -Z: a +90-degree turn sends U to -Y and V to -X.
    assert shape_bounds(positioned) == pytest.approx((25, 22, 20, 34, 27, 40), abs=1e-7)
    assert geometry.shape_volume(positioned) == pytest.approx(20 * 5 * 9, rel=1e-9)


def test_positive_stock_block_explicitly_extracts_exact_curved_void(round_cutter, tmp_path):
    source, expected_volume = round_cutter
    info = inspect_step(source)
    # Translate the cutter inside a known reference stock using an exact copy.
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec
    transform = gp_Trsf()
    transform.SetTranslation(gp_Vec(10, 10, 0))
    cutter = BRepBuilderAPI_Transform(info.shape, transform, True).Shape()
    stock = BRepPrimAPI_MakeBox(20, 20, 20).Shape()
    body = BRepAlgoAPI_Cut(stock, cutter).Shape()
    path = tmp_path / "block-with-cavity.step"
    write_step(body, path)
    imported = inspect_step(path)
    extracted = prepare_cutter(imported, "cavity_block", (0, 0, 0, 20, 20, 20))
    assert geometry.shape_volume(extracted) == pytest.approx(expected_volume, rel=1e-9)
    assert GeomAbs_Sphere in surface_kinds(extracted)
    preview = preview_cavity(imported, "cavity_block", (0, 0, 0, 20, 20, 20))
    assert preview.volume == pytest.approx(expected_volume, rel=1e-9)
    assert preview.triangles.shape[0] > 20
    with pytest.raises(ImportedModelError, match="outer bounds"):
        prepare_cutter(imported, "cavity_block", (0, 0, 0, 21, 20, 20))
    with pytest.raises(ImportedModelError, match="complete source solid"):
        prepare_cutter(imported, "cavity_block", (0, 0, 0, 19, 20, 20))


@pytest.mark.parametrize("origin,axis,u_direction", [
    ((0, 0, 3), (0, 0, 1), (1, 0, 0)),  # Embedded origin would lose half the cutter.
    ((0, 0, 3), (1, 0, 0), (0, 1, 0)),  # Embedded transverse origin clips its other half.
    ((0, 0, -2), (0, 0, 1), (1, 0, 0)),  # Gap above the mouth is also not an entry plane.
])
def test_embedded_or_offset_source_datum_never_silently_truncates_geometry(round_cutter, origin, axis, u_direction):
    path, _ = round_cutter
    info = inspect_step(path)
    cavity = make_cavity(info, "TOP", 30, 25, source_origin=origin, source_axis=axis, source_u=u_direction)
    project = model.Project(block=model.Block(60, 50, 40), imported_cavities=[cavity])
    with pytest.raises(ImportedModelError, match="entry plane|halfspace"):
        geometry.build_model(project)


def test_unreviewed_parallel_or_wrong_source_frame_is_rejected(round_cutter):
    path, _ = round_cutter
    cavity = cavity_for(path)
    project = model.Project(imported_cavities=[cavity])
    cavity.frame_confirmed = False
    assert any("reviewed" in error for error in model.validate_project(project))
    cavity.frame_confirmed = True
    cavity.source_u = (0, 0, 1)
    assert any("perpendicular" in error for error in model.validate_project(project))
    cavity.source_u = (1, 0, 0)
    cavity.source_origin = (30, 30, 0)
    with pytest.raises(ImportedModelError, match="do not enter"):
        geometry.build_model(project)


def test_invalid_mesh_open_shell_and_multiple_solids_are_rejected(tmp_path):
    mesh = tmp_path / "mesh.stl"
    mesh.write_text("solid mesh\nendsolid mesh", encoding="ascii")
    with pytest.raises(ImportedModelError, match="mesh formats"):
        inspect_step(mesh)
    invalid = tmp_path / "invalid.step"
    invalid.write_text("Not STEP", encoding="ascii")
    with pytest.raises(ImportedModelError, match="could not read"):
        inspect_step(invalid)
    box = BRepPrimAPI_MakeBox(10, 10, 10).Shape()
    faces = TopExp_Explorer(box, TopAbs_FACE)
    shell_only = tmp_path / "open-face.step"
    write_step(faces.Current(), shell_only)
    with pytest.raises(ImportedModelError, match="exactly one solid"):
        inspect_step(shell_only)
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    builder.Add(compound, box)
    builder.Add(compound, BRepPrimAPI_MakeBox(gp_Pnt(20, 0, 0), 10, 10, 10).Shape())
    multi = tmp_path / "two-solids.step"
    write_step(compound, multi)
    with pytest.raises(ImportedModelError, match="exactly one solid; found 2"):
        inspect_step(multi)


def test_disabled_missing_asset_is_preserved_but_active_missing_or_changed_file_errors(round_cutter, tmp_path):
    source, _ = round_cutter
    local = tmp_path / "local.step"
    shutil.copy2(source, local)
    cavity = cavity_for(local)
    project = model.Project(imported_cavities=[cavity])
    destination = tmp_path / "design.manifold.json"
    model.save_project(project, destination)
    local.write_bytes(local.read_bytes() + b"\n")
    for operation in (lambda: geometry.build_model(project), lambda: model.save_project(project, destination), lambda: model.load_project(destination)):
        with pytest.raises(model.ProjectError, match="SHA256 mismatch"):
            operation()
    local.unlink()
    with pytest.raises(model.ProjectError, match="missing"):
        geometry.build_model(project)
    cavity.enabled = False
    assert geometry.build_model(project).removed_volume == pytest.approx(0, abs=1e-6)
    model.save_project(project, destination)
    restored = model.load_project(destination)
    assert not restored.imported_cavities[0].enabled
    assert restored.imported_cavities[0].source_sha256 == cavity.source_sha256


def test_relative_asset_path_remains_correct_when_saved_elsewhere_and_project_tree_relocated(round_cutter, tmp_path, monkeypatch):
    source, expected_volume = round_cutter
    root = tmp_path / "original-tree"
    (root / "assets").mkdir(parents=True)
    (root / "projects").mkdir()
    shutil.copy2(source, root / "assets/cutter.step")
    monkeypatch.chdir(root)
    cavity = cavity_for("assets/cutter.step")
    cavity.source_path = "assets/cutter.step"  # Supported in-memory reference relative to cwd.
    project = model.Project(imported_cavities=[cavity])
    model.save_project(project, root / "projects/design.manifold.json")
    serialized = json.loads((root / "projects/design.manifold.json").read_text(encoding="utf-8"))
    assert not Path(serialized["imported_cavities"][0]["source_path"]).is_absolute()
    restored = model.load_project(root / "projects/design.manifold.json")
    assert Path(restored.imported_cavities[0].source_path) == root / "assets/cutter.step"
    relocated = tmp_path / "relocated-tree"
    shutil.copytree(root, relocated)
    (root / "assets/cutter.step").unlink()
    moved = model.load_project(relocated / "projects/design.manifold.json")
    assert Path(moved.imported_cavities[0].source_path) == relocated / "assets/cutter.step"
    assert geometry.build_model(moved).removed_volume == pytest.approx(expected_volume, rel=1e-9)


def test_stock_side_and_far_containment_require_explicit_breakthrough(round_cutter):
    path, _ = round_cutter
    cavity = cavity_for(path, u=2)
    project = model.Project(block=model.Block(60, 50, 40), imported_cavities=[cavity])
    with pytest.raises(ImportedModelError, match="side face"):
        geometry.build_model(project)
    cavity.u = 30
    project.block.height = 5
    with pytest.raises(ImportedModelError, match="allow breakthrough"):
        geometry.build_model(project)
    cavity.allow_breakthrough = True
    result = geometry.build_model(project)
    assert result.removed_volume == pytest.approx(math.pi * 3**2 * 5, rel=1e-9)


def test_imported_project_export_is_fresh_preserves_curve_and_schedule_provenance(round_cutter, tmp_path):
    path, expected_volume = round_cutter
    cavity = cavity_for(path)
    project = model.Project(block=model.Block(60, 50, 40), imported_cavities=[cavity])
    step = tmp_path / "imported.step"
    geometry.export_step(project, step)
    reader = STEPControl_Reader()
    assert reader.ReadFile(str(step)) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    assert GeomAbs_Sphere in surface_kinds(reader.OneShape())
    assert geometry.shape_volume(reader.OneShape()) == pytest.approx(60 * 50 * 40 - expected_volume, rel=1e-9)
    stl = tmp_path / "imported.stl"
    geometry.export_stl(project, stl)
    assert stl.stat().st_size > 84
    schedule = tmp_path / "schedule.csv"
    geometry.export_schedule(project, schedule)
    with schedule.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 1
    assert rows[0]["feature_kind"] == "imported_step"
    assert rows[0]["asset_sha256"] == cavity.source_sha256
    assert json.loads(rows[0]["asset_frame_json"])["origin_mm"] == [0, 0, 0]
    assert rows[0]["diameter_mm"] == ""  # No invented machining diameter for a CAD asset.
    stale = copy.deepcopy(project)
    stale.imported_cavities[0].source_sha256 = "0" * 64
    for exporter, suffix in ((geometry.export_step, ".step"), (geometry.export_stl, ".stl"), (geometry.export_schedule, ".csv")):
        destination = tmp_path / ("preserved" + suffix)
        destination.write_bytes(b"existing deliverable")
        with pytest.raises(model.ProjectError, match="SHA256 mismatch"):
            exporter(stale, destination)
        assert destination.read_bytes() == b"existing deliverable"


def test_old_schema_projects_still_load_and_imported_ids_are_unique(round_cutter):
    old = model.to_dict(model.demo_project())
    old.pop("imported_cavities")
    assert model.from_dict(old).imported_cavities == []
    cavity = cavity_for(round_cutter[0])
    project = model.Project(bores=[model.Bore("Port", "TOP", 30, 30, [model.Step(6, 10)])], imported_cavities=[cavity])
    cavity.id = project.bores[0].id
    assert any("duplicate" in error for error in model.validate_project(project))
    with pytest.raises(model.ProjectError):
        model.to_dict(project)


