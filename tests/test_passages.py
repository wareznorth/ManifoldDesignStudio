"""Passage reports describe actual cutter overlap, not inferred hydraulic ports."""
import copy
import math

import pytest
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from manifold_studio import geometry, imported_models, model
from manifold_studio.passages import PassageError, analyze_passage, passage_contacts


def classify(shape, point):
    return BRepClass3d_SolidClassifier(shape, gp_Pnt(*point), 1e-7).State()


@pytest.mark.parametrize("face", model.FACES)
@pytest.mark.parametrize("through", (False, True))
def test_six_faces_have_exact_nominal_depth_and_valid_candidate_without_input_changes(face, through):
    block = model.Block(50, 40, 30)
    project = model.Project(block=block)
    u, v, thickness = model.face_dimensions(block, face)
    bore = model.Bore("Passage", face, u / 2, v / 2, [model.Step(6, 8)], through=through)
    original_project, original_bore = copy.deepcopy(project), copy.deepcopy(bore)
    report = analyze_passage(project, bore)
    depth = thickness if through else 8
    assert report.removed_volume_mm3 == pytest.approx(math.pi * 9 * depth, rel=1e-9)
    assert report.build_result.removed_volume == pytest.approx(report.removed_volume_mm3, rel=1e-9)
    assert BRepCheck_Analyzer(report.build_result.shape).IsValid()
    entrance, inward = geometry.bore_axis(report.project, report.bore)
    void_point = tuple(entrance[index] + inward[index] * 4 for index in range(3))
    floor_point = tuple(entrance[index] + inward[index] * (thickness - 1) for index in range(3))
    assert classify(report.build_result.shape, void_point) == TopAbs_OUT
    assert classify(report.build_result.shape, floor_point) == (TopAbs_OUT if through else TopAbs_IN)
    assert report.contacts == report.intersections == report.touches == ()
    assert report.project.bores == [bore] and report.bore.id == bore.id
    assert report.project is not project and report.bore is not bore
    assert project == original_project and bore == original_bore


def test_cross_passage_contact_and_incremental_removal_match_independent_steinmetz_volume():
    radius = 3
    target = model.Bore("Across X", "LEFT", 20, 15, [model.Step(6, 1)], through=True)
    project = model.Project(block=model.Block(40, 40, 30), bores=[target])
    drill = model.Bore("Across Y", "FRONT", 20, 15, [model.Step(6, 1)], through=True)
    original = copy.deepcopy(project)
    report = analyze_passage(project, drill)
    overlap = 16 * radius ** 3 / 3
    assert len(report.intersections) == 1 and report.touches == ()
    contact = report.intersections[0]
    assert contact.feature_id == target.id and contact.feature_name == target.name
    assert contact.kind == "bore" and contact.status == "intersects" and contact.distance_mm == 0
    assert contact.common_volume_mm3 == pytest.approx(overlap, rel=1e-7)
    assert report.removed_volume_mm3 == pytest.approx(math.pi * radius ** 2 * 40 - overlap, rel=1e-7)
    assert report.build_result.volume == pytest.approx(geometry.build_model(report.project).volume, rel=1e-12)
    assert project == original and len(report.project.bores) == 2


@pytest.mark.parametrize("gap,status", ((0., "touches"), (.1, "separate")))
def test_parallel_mouth_tangency_is_not_reported_as_open_volume(gap, status):
    target = model.Bore("Target", "TOP", 20, 20, [model.Step(10, 10)])
    project = model.Project(block=model.Block(60, 50, 40), bores=[target])
    drill = model.Bore("New passage", "TOP", 30 + gap, 20, [model.Step(10, 10)])
    contacts = passage_contacts(project, drill)
    assert len(contacts) == 1 and contacts[0].status == status
    assert contacts[0].common_volume_mm3 == pytest.approx(0, abs=1e-7)
    assert contacts[0].distance_mm == pytest.approx(gap, abs=1e-7)


def test_flat_drill_tip_touch_is_distinguished_from_positive_break_in():
    target = model.Bore("Target through Y", "FRONT", 20, 15, [model.Step(6, 1)], through=True)
    project = model.Project(block=model.Block(40, 40, 30), bores=[target])
    touch = model.Bore("Stops at side", "LEFT", 20, 15, [model.Step(4, 17)])
    contact = passage_contacts(project, touch)[0]
    assert contact.status == "touches" and contact.common_volume_mm3 <= 1e-7
    touch.steps[0].length = 17.2
    report = analyze_passage(project, touch)
    assert report.contacts[0].status == "intersects"
    assert report.contacts[0].common_volume_mm3 > 0


def test_conical_target_and_larger_internal_steps_use_the_actual_envelope():
    target = model.Bore("Cone", "TOP", 25, 25, [model.Step(12, 10, 0)])
    project = model.Project(block=model.Block(50, 50, 40), bores=[target])
    near_top = model.Bore("Upper cross drill", "LEFT", 25, 37, [model.Step(2, 35)])
    lower = model.Bore("Lower miss", "LEFT", 29, 31, [model.Step(2, 35)])
    assert analyze_passage(project, near_top).intersections[0].feature_id == target.id
    assert analyze_passage(project, lower).contacts[0].status == "separate"


def test_crossing_a_stepped_shoulder_has_no_compound_double_count():
    target = model.Bore("Two-stage target", "TOP", 25, 25, [model.Step(20, 5), model.Step(12, 15)])
    project = model.Project(block=model.Block(50, 50, 40), bores=[target])
    # The drill straddles the common plane between both adjacent steps.
    drill = model.Bore("Shoulder cross drill", "LEFT", 25, 35, [model.Step(4, 40)])
    report = analyze_passage(project, drill)
    assert len(report.intersections) == 1
    drill_volume = math.pi * 2 ** 2 * 40
    assert (report.intersections[0].common_volume_mm3 + report.removed_volume_mm3
            == pytest.approx(drill_volume, abs=1e-5))
    before_volume = geometry.build_model(project).volume
    assert report.removed_volume_mm3 == pytest.approx(before_volume - report.build_result.volume, abs=1e-5)


def test_preexisting_overlapping_targets_do_not_double_count_new_material():
    first = model.Bore("First target", "TOP", 18, 20, [model.Step(10, 20)])
    second = model.Bore("Second target", "TOP", 22, 20, [model.Step(10, 20)])
    project = model.Project(block=model.Block(50, 50, 40), bores=[first, second])
    drill = model.Bore("Cross drill", "LEFT", 20, 30, [model.Step(4, 35)])
    before_volume = geometry.build_model(project).volume
    report = analyze_passage(project, drill)
    assert {contact.feature_id for contact in report.intersections} == {first.id, second.id}
    assert report.removed_volume_mm3 == pytest.approx(before_volume - report.build_result.volume, abs=1e-5)
    naive_removal = math.pi * 2 ** 2 * 35 - sum(contact.common_volume_mm3 for contact in report.intersections)
    assert report.removed_volume_mm3 > naive_removal + 1


def test_separated_targets_report_distance_and_suppressed_features_are_ignored():
    active = model.Bore("Active", "TOP", 15, 20, [model.Step(6, 8)])
    suppressed = model.Bore("Suppressed", "TOP", 35, 20, [model.Step(6, 8)], enabled=False)
    project = model.Project(block=model.Block(50, 50, 40), bores=[active, suppressed])
    drill = model.Bore("Drill", "TOP", 35, 20, [model.Step(6, 8)])
    report = analyze_passage(project, drill)
    assert len(report.contacts) == 1 and report.contacts[0].feature_id == active.id
    assert report.contacts[0].status == "separate"
    assert report.contacts[0].distance_mm == pytest.approx(14, abs=1e-7)
    assert report.removed_volume_mm3 == pytest.approx(math.pi * 9 * 8, rel=1e-8)


def test_redundant_passage_is_rejected_without_changing_project_or_candidate():
    target = model.Bore("Existing opening", "TOP", 25, 25, [model.Step(12, 20)])
    project = model.Project(block=model.Block(50, 50, 40), bores=[target])
    drill = model.Bore("Redundant", "TOP", 25, 25, [model.Step(6, 10)])
    before, drill_before = copy.deepcopy(project), copy.deepcopy(drill)
    with pytest.raises(PassageError, match="no new material") as error:
        analyze_passage(project, drill)
    assert error.value.contacts[0].status == "intersects"
    assert project == before and drill == drill_before


@pytest.mark.parametrize("change,match", [
    (lambda drill: setattr(drill, "enabled", False), "enabled"),
    (lambda drill: drill.steps.append(model.Step(4, 2)), "one cylindrical"),
    (lambda drill: setattr(drill.steps[0], "end_diameter", 0), "one cylindrical"),
    (lambda drill: setattr(drill, "u", 0), "strictly inside"),
    (lambda drill: setattr(drill.steps[0], "length", 40), "Through"),
])
def test_invalid_input_does_not_construct_a_candidate(change, match):
    project = model.Project(block=model.Block(50, 50, 40))
    drill = model.Bore("Drill", "TOP", 25, 25, [model.Step(6, 10)])
    change(drill)
    before = copy.deepcopy(project)
    with pytest.raises(PassageError, match=match):
        analyze_passage(project, drill)
    assert project == before


def test_duplicate_identity_is_rejected_and_malformed_project_is_reported():
    target = model.Bore("Existing", "TOP", 15, 15, [model.Step(6, 10)])
    drill = model.Bore("Drill", "TOP", 35, 35, [model.Step(6, 10)], id=target.id)
    project = model.Project(block=model.Block(50, 50, 40), bores=[target])
    with pytest.raises(PassageError, match="duplicate ID"):
        analyze_passage(project, drill)
    with pytest.raises(PassageError, match="Expected a Project"):
        analyze_passage(None, drill)


@pytest.fixture
def imported_target(tmp_path):
    path = tmp_path / "independent-cylindrical-cutter.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(4, 20).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    feature = imported_models.make_cavity(info, "TOP", 25, 25, "Imported target", source_origin=(0, 0, 0),
        source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)
    return path, feature


def test_exact_imported_source_is_reported_and_changed_source_cannot_be_applied(imported_target):
    path, target = imported_target
    project = model.Project(block=model.Block(50, 50, 40), imported_cavities=[target])
    drill = model.Bore("Cross passage", "LEFT", 25, 30, [model.Step(4, 35)])
    source = path.read_bytes()
    before = copy.deepcopy(project)
    report = analyze_passage(project, drill)
    assert len(report.intersections) == 1 and report.intersections[0].kind == "imported"
    assert report.intersections[0].feature_id == target.id
    assert report.removed_volume_mm3 > 0 and report.build_result.volume > 0
    assert project == before and path.read_bytes() == source
    path.write_bytes(source + b"\n/* Changed source */\n")
    with pytest.raises(imported_models.ImportedModelError, match="changed"):
        analyze_passage(project, drill)
    assert project == before


def test_disabled_missing_import_is_not_read():
    target = model.ImportedCavity("Missing suppressed", "missing.step", "a" * 64, "TOP", 25, 25, enabled=False)
    project = model.Project(block=model.Block(50, 50, 40), imported_cavities=[target])
    drill = model.Bore("Drill", "TOP", 25, 25, [model.Step(6, 10)])
    report = analyze_passage(project, drill)
    assert report.contacts == () and report.removed_volume_mm3 > 0
