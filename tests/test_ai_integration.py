"""Reviewed AI circuit edits share normal validation and one Undo step."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from manifold_studio import geometry, model
from manifold_studio.gui import MainWindow


@pytest.fixture
def ai_window(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[2])))
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    assert window.set_project(model.Project(name="AI integration fixture", block=model.Block(80, 60, 50), bores=[
        model.Bore("Original bore", "TOP", 20, 20, [model.Step(8, 10)])]))
    app.processEvents()
    yield window, app
    window.project_name.setText(window.project.name)
    window.dirty = False
    window.close()
    window.deleteLater()
    app.processEvents()


def draft(window):
    from manifold_studio.ai_design import Proposal, prepare_proposal
    return prepare_proposal(window.project, window.circuit_widget.library, Proposal(
        summary="Add a pump and pressure gauge connected by PRESSURE.",
        operations=[
            {"op": "add_component", "symbol_id": "basic:pump-fixed", "tag": "P1",
             "x": -30, "y": 0, "rotation": 0},
            {"op": "add_component", "symbol_id": "basic:pressure-gauge", "tag": "PG1",
             "x": 30, "y": 25, "rotation": 0},
            {"op": "connect", "from_tag": "P1", "from_port": "P",
             "to_tag": "PG1", "to_port": "P", "line_name": "PRESSURE"},
        ]))


def test_preview_is_inert_and_apply_is_one_undoable_circuit_only_edit(ai_window, monkeypatch):
    window, app = ai_window
    original = copy.deepcopy(window.project)
    result = window.result
    camera = window.viewport.sdk_camera_matrix()
    prepared = draft(window)
    assert window.project == original and not window.dirty
    assert window._history.state_count == 1
    monkeypatch.setattr(geometry, "build_model", lambda *_: pytest.fail("AI circuit edits rebuilt CAD"))
    assert window._apply_ai_proposal(prepared)
    app.processEvents()
    applied = copy.deepcopy(window.project)
    assert len(applied.circuit.components) == 2 and len(applied.circuit.wires) == 1
    assert window.circuit_widget.document == applied.circuit
    assert window._history.state_count == 2 and "AI circuit" in window._history.undo_text
    assert window.result is result and window.viewport.sdk_camera_matrix() == camera
    assert applied.bores == original.bores and applied.block == original.block
    assert window.workspace_tabs.currentIndex() == 1
    assert window.undo_project() and window.project == original and not window.dirty
    assert window.redo_project() and window.project == applied
    assert window.result is result


def test_stale_project_rejects_draft_without_losing_intervening_edit(ai_window):
    window, _ = ai_window
    prepared = draft(window)
    changed = copy.deepcopy(window.project)
    changed.name = "Renamed while AI was working"
    assert window._commit_project(changed)
    before = copy.deepcopy(window.project)
    count = window._history.state_count
    assert not window._apply_ai_proposal(prepared)
    assert window.project == before and window._history.state_count == count
    assert "changed" in window.status_message.text().lower()


def test_repeated_apply_cannot_duplicate_a_reviewed_draft(ai_window):
    window, _ = ai_window
    prepared = draft(window)
    assert window._apply_ai_proposal(prepared)
    before = copy.deepcopy(window.project)
    count = window._history.state_count
    assert not window._apply_ai_proposal(prepared)
    assert window.project == before and window._history.state_count == count


def test_invalid_candidate_fails_normal_project_validation_atomically(ai_window):
    window, _ = ai_window
    prepared = draft(window)
    prepared.document.components[0].manifold_feature_id = "unknown-feature"
    before = copy.deepcopy(window.project)
    assert not window._apply_ai_proposal(prepared)
    assert window.project == before and window._history.state_count == 1
    assert window.circuit_widget.document.is_empty


def test_main_window_closing_cancels_assistant_only_after_discard_accepted(ai_window, monkeypatch):
    window, _ = ai_window
    events = []

    class Assistant:
        def shutdown(self): events.append("shutdown")
        def close(self): events.append("close")

    window._ai_dialog = Assistant()
    monkeypatch.setattr(window, "_confirm_discard", lambda: False)
    assert not window.close() and not events
    monkeypatch.setattr(window, "_confirm_discard", lambda: True)
    assert window.close() and events == ["shutdown", "close"]
    window._ai_dialog = None
