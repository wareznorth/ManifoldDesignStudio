"""Circuit persistence, shared history, and isolation from manifold geometry."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from manifold_studio import model
from manifold_studio.circuit import CircuitDocument, CircuitComponent


def drawing():
    return {"name": "Original two-port fixture", "primitives": [
        {"type": "line", "x1": -5., "y1": 0., "x2": 5., "y2": 0.}],
        "ports": [{"id": "P", "name": "P", "x": -5., "y": 0.},
                  {"id": "A", "name": "A", "x": 5., "y": 0.}]}


def document(feature_id=None):
    return CircuitDocument(components=[CircuitComponent("original:test", "V1", symbol_snapshot=drawing(),
                                                       manifold_feature_id=feature_id)])


def test_old_projects_keep_their_original_json_shape_and_load_without_a_circuit():
    project = model.demo_project()
    data = model.to_dict(project)
    assert "circuit" not in data and data["schema_version"] == 1
    assert model.from_dict(data) == project
    assert model.from_dict(data).circuit is None


def test_project_roundtrip_preserves_circuit_snapshots_ports_nets_and_manifold_links(tmp_path):
    project = model.demo_project()
    project.circuit = document(project.bores[0].id)
    component = project.circuit.components[0]
    project.circuit.assign_port_net(component.id, "P", "PRESSURE")
    before = copy.deepcopy(project)
    path = tmp_path / "linked.manifold.json"
    model.save_project(project, path)
    loaded = model.load_project(path)
    assert loaded == before
    assert loaded.circuit.components[0].manifold_feature_id == loaded.bores[0].id
    assert loaded.circuit.components[0].port_nets == {"P": "PRESSURE"}
    loaded.circuit.components[0].symbol_snapshot["ports"][0]["name"] = "Changed local copy"
    assert project == before


def test_invalid_circuit_or_unknown_link_cannot_replace_an_existing_project(tmp_path):
    project = model.demo_project()
    path = tmp_path / "preserved.manifold.json"
    model.save_project(project, path)
    before = path.read_bytes()
    project.circuit = document("missing-feature")
    assert model.validate_project(project)
    with pytest.raises(model.ProjectError):
        model.save_project(project, path)
    assert path.read_bytes() == before


@pytest.fixture
def circuit_window(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(str(args[2])))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    app = QApplication.instance() or QApplication([])
    from manifold_studio.gui import MainWindow
    window = MainWindow()
    window.show()
    app.processEvents()
    yield window, warnings
    window.project_name.setText(window.project.name)
    window.dirty = False
    window.close()
    window.deleteLater()
    app.processEvents()


def test_circuit_edits_and_undo_do_not_rebuild_or_change_cad(circuit_window, monkeypatch):
    window, warnings = circuit_window
    from manifold_studio import geometry
    before = copy.deepcopy(window.project)
    result, camera = window.result, window.viewport.sdk_camera_matrix()
    monkeypatch.setattr(geometry, "build_model", lambda *_: pytest.fail("A circuit-only edit rebuilt CAD"))
    assert window._commit_circuit(document(window.project.bores[0].id))
    assert window.result is result and window.project.block == before.block
    assert window.project.bores == before.bores and window.dirty
    assert window.viewport.sdk_camera_matrix() == camera
    assert window.undo_project() and window.project == before and not window.dirty
    assert window.redo_project() and window.project.circuit is not None
    assert window.result is result and not warnings


def test_circuit_edits_preserve_unapplied_block_dimensions(circuit_window):
    window, _ = circuit_window
    from manifold_studio.gui import set_number, numeric_value
    old_width = window.project.block.width
    set_number(window.width_input, old_width + 10.)
    assert window._commit_circuit(document())
    assert window.project.block.width == old_width
    assert numeric_value(window.width_input) == old_width + 10.


def test_segment_routing_is_one_saved_undoable_circuit_edit_without_cad_rebuild(
        circuit_window, monkeypatch, tmp_path):
    from manifold_studio import circuit, geometry
    window, warnings = circuit_window
    doc = circuit.CircuitDocument(name='Original segment history fixture')
    snapshot = {'name': 'Original side-ported box', 'primitives': [
        dict(type='polyline', points=[[-5,-5], [5,-5], [5,5], [-5,5]], closed=True)],
        'ports': [dict(id='L',name='Left',x=-5.,y=0.), dict(id='R',name='Right',x=5.,y=0.)]}
    left = doc.add_component('original:side-box', 'LEFT', snapshot, -35, 0)
    right = doc.add_component('original:side-box', 'RIGHT', snapshot, 35, 0)
    wire = doc.connect((left.id,'R'), (right.id,'L'), 'SUPPLY')
    assert window._commit_circuit(doc)
    window.circuit_widget.set_document(doc)
    QApplication.instance().processEvents()
    before = copy.deepcopy(window.project)
    original_result = window.result
    count = window._history.state_count
    monkeypatch.setattr(geometry, 'build_model', lambda *_: pytest.fail('Routing rebuilt the CAD solid'))
    widget = window.circuit_widget
    assert widget.select_wire_segment(wire.id, 0)
    assert widget.move_selected_segment(0, 1)
    QApplication.instance().processEvents()
    assert window._history.state_count == count + 1
    assert window.project.circuit.wire(wire.id).bends
    routed = copy.deepcopy(window.project)
    assert routed.circuit.netlist() == before.circuit.netlist()
    assert window.result is original_result
    path = tmp_path / 'segment-routing.manifold.json'
    model.save_project(routed, path)
    assert model.load_project(path) == routed
    assert window.undo_project() and window.project == before
    assert window.redo_project() and window.project == routed
    assert window.result is original_result and not warnings


def test_deleting_linked_cavity_unlinks_symbol_and_undo_restores_both(circuit_window):
    window, warnings = circuit_window
    feature_id = window.project.bores[0].id
    assert window._commit_circuit(document(feature_id))
    linked = copy.deepcopy(window.project)
    proposed = copy.deepcopy(window.project)
    proposed.bores.pop(0)
    assert window._commit_project(proposed)
    assert window.project.circuit.components[0].manifold_feature_id is None
    assert all(feature.id != feature_id for feature in window.project.bores)
    assert window.undo_project() and window.project == linked
    assert not warnings


def test_tab_switch_cancels_preview_and_disables_3d_input_without_editing(circuit_window):
    window, warnings = circuit_window
    before = copy.deepcopy(window.project)
    history = window._history.state_count
    assert window.begin_mouse_placement(copy.deepcopy(window.project.bores[0]))
    window.workspace_tabs.setCurrentIndex(1)
    assert window._pending_placement is None and not window.viewport.placement_active
    assert not window._spacemouse_is_active()
    assert window.project == before and window._history.state_count == history and not window.dirty
    window.workspace_tabs.setCurrentIndex(0)
    assert window.project == before and not warnings
