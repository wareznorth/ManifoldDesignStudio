"""Project history preserves editing intent without caching CAD or file bytes."""
from dataclasses import replace
import copy

import pytest

from manifold_studio import geometry, imported_models, model
from manifold_studio.history import ProjectHistory


def design():
    return model.Project(name="Original history fixture", block=model.Block(100, 80, 60), bores=[
        model.Bore("Original cavity", "TOP", 30, 35, [model.Step(12, 20)],
                   library_source={"record": {"manufacturer": "Original fixture", "steps": [12, 20]}}),
        model.Bore("Original cross drill", "FRONT", 30, 30, [model.Step(6, 25)]),
    ])


def navigation(history, direction):
    target = history.peek_undo() if direction == "undo" else history.peek_redo()
    assert target is not None
    assert history.accept(target)
    return target


def test_mixed_edits_restore_complete_project_identity_and_selection():
    original = design()
    original_id, other_id = (feature.id for feature in original.bores)
    history = ProjectHistory()
    history.reset(original, selected_id=original_id)
    moved = copy.deepcopy(original)
    moved.bores[0].u = 55.125
    assert history.record(moved, original_id, "Move cavity")
    resized = copy.deepcopy(moved)
    resized.block.width = 125
    assert history.record(resized, original_id, "Resize stock")
    removed = copy.deepcopy(resized)
    removed.bores.pop(0)
    assert history.record(removed, other_id, "Delete cavity")

    assert history.undo_text == "Undo Delete cavity"
    restored = navigation(history, "undo")
    assert restored.project == resized and restored.selected_id == original_id
    assert restored.project.bores[0].id == original_id
    assert restored.project.bores[0].library_source == original.bores[0].library_source
    assert navigation(history, "undo").project == moved
    assert navigation(history, "undo").project == original
    assert not history.can_undo and not history.dirty
    assert history.redo_text == "Redo Move cavity"
    assert navigation(history, "redo").project == moved
    assert navigation(history, "redo").project == resized
    assert navigation(history, "redo").project == removed
    assert not history.can_redo


def test_save_point_follows_successful_undo_redo_and_new_branch():
    original = design()
    history = ProjectHistory()
    history.reset(original)
    edited = copy.deepcopy(original)
    edited.name = "Saved revision"
    history.record(edited, description="Rename project")
    assert history.dirty
    history.mark_clean()
    assert not history.dirty
    navigation(history, "undo")
    assert history.dirty
    navigation(history, "redo")
    assert not history.dirty
    navigation(history, "undo")
    replacement = copy.deepcopy(original)
    replacement.block.depth = 95
    history.record(replacement, description="Resize stock")
    assert not history.can_redo and history.dirty
    navigation(history, "undo")
    assert history.dirty  # The saved branch is no longer in this history.
    history.mark_clean()
    assert not history.dirty


def test_click_selection_and_noop_commit_do_not_destroy_redo_or_dirty_save():
    original = design()
    history = ProjectHistory()
    history.reset(original, original.bores[0].id)
    moved = copy.deepcopy(original)
    moved.bores[0].v += 5
    history.record(moved, moved.bores[0].id, "Move cavity")
    navigation(history, "undo")
    history.update_selection(original.bores[1].id)
    assert history.current_selected_id == original.bores[1].id
    assert not history.record(copy.deepcopy(original), original.bores[1].id, "No change")
    assert history.state_count == 2 and history.can_redo and not history.dirty
    assert navigation(history, "redo").project == moved


def test_retained_projects_and_navigation_candidates_are_detached():
    original = design()
    baseline = copy.deepcopy(original)
    history = ProjectHistory()
    history.reset(original)
    original.bores[0].library_source["record"]["steps"].append(999)
    assert history.current_project == baseline
    changed = copy.deepcopy(baseline)
    changed.name = "Changed"
    history.record(changed)
    changed.block.height = 888
    assert history.current_project.block.height == 60
    target = history.peek_undo()
    target.project.name = "Tampered candidate"
    assert not history.accept(target)
    assert history.current_project.name == "Changed" and history.can_undo
    exposed = history.current_project
    exposed.name = "Mutated exposed copy"
    assert history.current_project.name == "Changed"


def test_stale_candidate_is_rejected_after_document_reset_or_other_edit():
    original = design()
    history = ProjectHistory()
    history.reset(original)
    moved = copy.deepcopy(original)
    moved.bores[0].u += 10
    history.record(moved)
    stale = history.peek_undo()
    newer = copy.deepcopy(moved)
    newer.name = "Newer"
    history.record(newer)
    assert not history.accept(stale)
    target = history.peek_undo()
    history.reset(original)
    assert not history.accept(target)
    assert not history.can_undo and not history.can_redo and not history.dirty


def test_history_is_bounded_and_clean_marker_survives_navigation_of_retained_states():
    history = ProjectHistory(max_states=3)
    original = design()
    history.reset(original)
    for number in range(1, 12):
        edited = copy.deepcopy(original)
        edited.name = f"Revision {number}"
        history.record(edited, description="Rename project")
        assert history.state_count <= 3
    assert history.current_project.name == "Revision 11"
    history.mark_clean()
    assert navigation(history, "undo").project.name == "Revision 10"
    assert history.dirty
    assert navigation(history, "undo").project.name == "Revision 9"
    assert not history.can_undo
    navigation(history, "redo")
    navigation(history, "redo")
    assert not history.dirty


def test_reset_dirty_project_and_single_state_limit():
    original = design()
    history = ProjectHistory(max_states=1)
    history.reset(original, clean=False)
    assert history.dirty
    edited = copy.deepcopy(original)
    edited.name = "Edited"
    history.record(edited)
    assert history.state_count == 1 and not history.can_undo
    history.mark_clean()
    assert not history.dirty
    history.reset(original)
    assert not history.dirty


@pytest.mark.parametrize("size", (0, -1, 51, 3.5, True))
def test_invalid_retention_limit_is_rejected(size):
    with pytest.raises(ValueError):
        ProjectHistory(size)


def test_empty_history_has_no_navigation_and_first_record_is_dirty():
    history = ProjectHistory()
    assert not history.can_undo and not history.can_redo and not history.dirty
    assert history.current_project is None and history.peek_undo() is None and history.peek_redo() is None
    history.mark_clean()
    history.update_selection("selection-without-document")
    assert not history.accept(None)
    assert history.record(design(), description="Initial edit")
    assert history.dirty and history.state_count == 1


def test_changed_external_source_prevents_rebuild_without_advancing_history(tmp_path):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer

    path = tmp_path / "original-history-cutter.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(4, 20).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    original_bytes = path.read_bytes()
    info = imported_models.inspect_step(path)
    cavity = imported_models.make_cavity(info, "TOP", 45, 40, "Original history cutter",
        source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)
    original = model.Project(block=model.Block(100, 80, 60), imported_cavities=[cavity])
    history = ProjectHistory()
    history.reset(original, cavity.id)
    deleted = copy.deepcopy(original)
    deleted.imported_cavities.clear()
    history.record(deleted, description="Delete cavity")
    target = history.peek_undo()
    path.write_bytes(original_bytes + b"\n/* changed external source */\n")
    with pytest.raises(model.ProjectError, match="changed|mismatch"):
        geometry.build_model(target.project)
    assert history.current_project == deleted
    assert history.can_undo and not history.can_redo and history.dirty
    assert history.undo_text == "Undo Delete cavity"
    path.write_bytes(original_bytes)
    geometry.build_model(target.project)  # Revalidate the fingerprint and exact cutter.
    assert history.accept(target)
    assert history.current_project == original and not history.dirty


def test_wrong_direction_or_modified_token_cannot_advance_history():
    history = ProjectHistory()
    original = design()
    history.reset(original)
    edited = copy.deepcopy(original)
    edited.name = "Edited"
    history.record(edited)
    target = history.peek_undo()
    assert not history.accept(replace(target, direction="sideways"))
    assert not history.accept(replace(target, token=target.token + 100))
    assert history.current_project == edited and history.can_undo
