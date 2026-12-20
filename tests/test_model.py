import copy
import json
import math

import pytest

from manifold_studio.model import (
    Block, Bore, Project, ProjectError, Step, demo_project, effective_steps,
    from_dict, load_project, new_project, save_project, to_dict, validate_project,
)


def test_original_demo_and_new_project_are_valid_and_independent():
    first, second = new_project(), new_project()
    first.bores.append(Bore("Port", "TOP", 30, 30, [Step(10, 20)]))
    assert second.bores == []
    assert validate_project(first) == []
    assert validate_project(demo_project()) == []
    assert len({b.id for b in demo_project().bores}) == 5


def test_json_roundtrip_preserves_ids_units_steps_and_flags(tmp_path):
    project = demo_project()
    project.name = "Manifold – metric"
    project.bores[-1].enabled = False
    path = tmp_path / "manifold.json"
    save_project(project, path)
    assert load_project(path) == project
    assert from_dict(to_dict(project)) == project
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 1
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), -float("inf"), True, "120", 2000.01, 10**1000])
def test_invalid_dimensions_are_errors_not_kernel_input(value):
    project = Project(block=Block(width=value))
    assert validate_project(project)
    with pytest.raises(ProjectError):
        to_dict(project)


@pytest.mark.parametrize("mutation", [
    lambda d: d.update(schema_version=2),
    lambda d: d.update(schema_version=True),
    lambda d: d.update(bores="oops"),
    lambda d: d.update(unknown_field=1),
    lambda d: d["block"].pop("height"),
    lambda d: d["bores"][0].update(steps=[]),
    lambda d: d["bores"][0].update(face="SIDE"),
    lambda d: d["bores"][0].update(enabled="false"),
    lambda d: d["bores"][0]["steps"][0].update(diameter=float("nan")),
    lambda d: d["bores"][0].update(u=None),
    lambda d: d["bores"][1].update(id=d["bores"][0]["id"]),
])
def test_bad_schema_and_geometry_are_rejected(mutation):
    data = to_dict(demo_project())
    mutation(data)
    with pytest.raises(ProjectError):
        from_dict(data)


@pytest.mark.parametrize("content", ["{broken", "[]", '{"schema_version": NaN}', '{"schema_version": Infinity}', "\udcff"])
def test_corrupt_project_files_have_clear_errors(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_bytes(content.encode("utf-8", errors="surrogatepass"))
    with pytest.raises(ProjectError):
        load_project(path)


def test_through_final_depth_uses_stock_and_does_not_mutate_data():
    bore = Bore("Through", "TOP", 30, 30, [Step(16, 8), Step(10, 2)], through=True)
    steps = effective_steps(Block(), bore)
    assert [s.length for s in steps] == [8, 42]
    assert bore.steps[-1].length == 2
    steps[0].diameter = 1
    assert bore.steps[0].diameter == 16
    bore.steps[0].length = 50
    assert validate_project(Project(bores=[bore]))


def test_edge_clearance_blind_depth_and_count_limits():
    bore = Bore("Port", "TOP", 5, 30, [Step(10, 20)])
    assert validate_project(Project(bores=[bore]))  # tangent to an outer face
    bore.u = 30
    bore.steps[0].length = 51
    assert validate_project(Project(bores=[bore]))
    bore.steps[0].length = 20
    assert validate_project(Project(bores=[copy.deepcopy(bore) for _ in range(201)]))
    bore.steps = [Step(1, 0.1) for _ in range(51)]
    assert validate_project(Project(bores=[bore]))


def test_blind_depth_at_opposite_face_requires_explicit_through():
    bore = Bore("Breakthrough", "TOP", 25, 20, [Step(6, 30)])
    project = Project(block=Block(50, 40, 30), bores=[bore])
    assert any("enable Through" in error for error in validate_project(project))
    with pytest.raises(ProjectError, match="enable Through"):
        to_dict(project)
    bore.steps[0].length = 29.999
    assert validate_project(project) == []
    bore.steps[0].length = 30
    bore.through = True
    assert validate_project(project) == []


def test_save_invalid_edit_preserves_existing_file(tmp_path):
    path = tmp_path / "keep.json"
    project = demo_project()
    save_project(project, path)
    original = path.read_bytes()
    project.block.width = -1
    with pytest.raises(ProjectError):
        save_project(project, path)
    assert path.read_bytes() == original


def test_old_schema_one_cylinder_projects_still_load_without_optional_fields():
    data = to_dict(demo_project())
    for bore in data["bores"]:
        bore.pop("library_source")
        for step in bore["steps"]:
            step.pop("end_diameter")
    restored = from_dict(data)
    assert all(b.library_source is None for b in restored.bores)
    assert all(s.end_diameter is None for b in restored.bores for s in b.steps)
    assert to_dict(restored)["schema_version"] == 1


def test_taper_and_provenance_roundtrip_is_an_independent_snapshot(tmp_path):
    source = {"id": "example:profile", "manufacturer": "Example", "units": "mm",
              "definition_sha256": "a" * 64, "definition": {"description": "Original taper", "notes": [None, True, 1.5]}}
    project = Project(bores=[Bore("Library cavity", "TOP", 30, 30,
                                [Step(20, 8, 12), Step(12, 4, 0)], library_source=source)])
    data = to_dict(project)
    restored = from_dict(data)
    data["bores"][0]["library_source"]["definition"]["description"] = "changed"
    assert restored.bores[0].library_source["definition"]["description"] == "Original taper"
    path = tmp_path / "conical.manifold.json"
    save_project(restored, path)
    assert load_project(path) == restored
    steps = effective_steps(restored.block, restored.bores[0])
    assert [s.end_diameter for s in steps] == [12, 0]
    steps[0].end_diameter = 1
    assert restored.bores[0].steps[0].end_diameter == 12


@pytest.mark.parametrize("end_diameter", [-1, float("nan"), float("inf"), True, "12", 2001])
def test_invalid_cone_end_diameters_never_reach_kernel(end_diameter):
    project = Project(bores=[Bore("Taper", "TOP", 30, 30, [Step(10, 8, end_diameter)])])
    assert validate_project(project)
    with pytest.raises(ProjectError):
        to_dict(project)


def test_cone_end_radius_controls_bounds_and_through_extension_is_explicit():
    project = Project(bores=[Bore("Expanding", "TOP", 8, 30, [Step(4, 8, 20)])])
    assert any("inside its face" in error for error in validate_project(project))
    project.bores[0].u = 30
    assert validate_project(project) == []
    project.bores[0].through = True
    assert any("tapered profiles" in error for error in validate_project(project))
    project.bores[0].steps[0].end_diameter = 4
    assert validate_project(project) == []  # an explicit equal-radius cylinder


@pytest.mark.parametrize("source", [[], "catalog", {"bad": float("nan")}, {"bad": object()},
                                         {1: "non-string key"}, {"oversize": "x" * 256_001}])
def test_non_json_or_oversized_provenance_is_rejected(source):
    project = Project(bores=[Bore("Port", "TOP", 30, 30, [Step(10, 8)], library_source=source)])
    assert any("library source" in error for error in validate_project(project))


def test_recursive_or_too_deep_provenance_is_rejected():
    source = {}
    source["recursive"] = source
    project = Project(bores=[Bore("Port", "TOP", 30, 30, [Step(10, 8)], library_source=source)])
    assert any("library source" in error for error in validate_project(project))
