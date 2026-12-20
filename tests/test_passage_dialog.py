"""A drill outline is not a project edit until an exact checked Apply."""
import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from manifold_studio import geometry, imported_models, model, passages
from manifold_studio.passage_dialog import PassageDialog


@pytest.fixture(scope="session")
def passage_qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def passage_dialog(passage_qt_app):
    project = model.Project(name="Original passage test", block=model.Block(80, 60, 50),
        bores=[model.Bore("Target cavity", "TOP", 30, 30, [model.Step(12, 25)])])
    result = geometry.build_model(project)
    dialog = PassageDialog(project, result=result)
    yield dialog, project, result
    dialog.reject()
    dialog.deleteLater()
    passage_qt_app.processEvents()


def configure_cross_drill(dialog):
    dialog.face_input.setCurrentIndex(dialog.face_input.findData("LEFT"))
    dialog.u_input.setValue(30)
    dialog.v_input.setValue(35)
    dialog.diameter_input.setValue(6)
    dialog.depth_input.setValue(35)


def screen(viewport, point):
    pixel = viewport._project([point])[0]
    return QPoint(round(float(pixel[0])), round(float(pixel[1])))


def move(viewport, point):
    position = QPointF(point)
    event = QMouseEvent(QEvent.Type.MouseMove, position, position, Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(viewport, event)


def test_initial_preview_keeps_full_result_without_project_change(passage_dialog):
    dialog, project, result = passage_dialog
    original = copy.deepcopy(project)
    assert dialog.viewport.result is result
    assert dialog.viewport.render_mode == "X-ray"
    assert dialog.viewport._tool_preview is not None
    assert dialog.project is dialog.feature is dialog.build_result is None
    assert dialog.analysis is None and not dialog.apply_button.isEnabled()
    assert project == original


def test_apply_requires_check_and_does_not_implicitly_cut(passage_dialog, monkeypatch):
    dialog, project, _ = passage_dialog
    monkeypatch.setattr(passages, "analyze_passage", lambda *args: pytest.fail("Unchecked Apply analyzed a cut"))
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert "check intersections" in dialog.error_label.text().lower()
    assert len(project.bores) == 1


def test_numeric_preview_changes_never_build_or_analyze(passage_dialog, monkeypatch):
    dialog, project, result = passage_dialog
    original = copy.deepcopy(project)
    monkeypatch.setattr(geometry, "build_model", lambda *args: pytest.fail("Numeric preview rebuilt CAD"))
    monkeypatch.setattr(passages, "analyze_passage", lambda *args: pytest.fail("Numeric preview ran analysis"))
    feature_id = dialog.draft_feature().id
    configure_cross_drill(dialog)
    for depth in (15, 25, 35):
        dialog.depth_input.setValue(depth)
        assert dialog.draft_feature().id == feature_id
    assert dialog.viewport.result is result and project == original
    assert dialog.viewport._tool_preview[0].feature.face == "LEFT"
    assert not dialog.apply_button.isEnabled()


def test_check_lists_geometric_intersection_and_apply_rechecks(passage_dialog, monkeypatch):
    dialog, project, _ = passage_dialog
    original = copy.deepcopy(project)
    configure_cross_drill(dialog)
    analyze = passages.analyze_passage
    checks = []
    def counted(*args):
        checks.append(True)
        return analyze(*args)
    monkeypatch.setattr(passages, "analyze_passage", counted)
    assert dialog.check_intersections()
    assert len(checks) == 1 and dialog.apply_button.isEnabled()
    assert dialog.analysis.intersections[0].feature_name == "Target cavity"
    assert dialog.contacts_table.rowCount() == 1
    assert dialog.contacts_table.item(0, 1).text() == "Overlaps"
    assert dialog.project is None and project == original
    identifier = dialog.draft_feature().id
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert len(checks) == 2
    assert len(dialog.project.bores) == 2
    assert dialog.feature.id == identifier
    assert dialog.build_result.volume < geometry.build_model(project).volume
    assert project == original


@pytest.mark.parametrize("field", ("diameter_input", "depth_input", "u_input", "v_input"))
def test_raw_number_edits_invalidate_review_before_editing_finished(passage_dialog, field):
    dialog, _, _ = passage_dialog
    configure_cross_drill(dialog)
    assert dialog.check_intersections()
    widget = getattr(dialog, field)
    widget.lineEdit().setText(str(widget.value() + 1))
    assert dialog.analysis is None and not dialog.apply_button.isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted


def test_through_depth_resolves_to_face_thickness(passage_dialog):
    dialog, _, _ = passage_dialog
    configure_cross_drill(dialog)
    dialog.through_input.setChecked(True)
    assert not dialog.depth_input.isEnabled()
    assert "80 mm" in dialog.depth_hint.text()
    preview = dialog.viewport._tool_preview[0]
    assert max(edge[:, 2].max() for edge in preview.local_edges(dialog.original_project.block, "LEFT")) == 80
    assert dialog.check_intersections()
    dialog.accept()
    assert dialog.feature.through
    assert model.effective_steps(dialog.project.block, dialog.feature)[0].length == 80


@pytest.mark.parametrize("change", (
    lambda dialog: dialog.name_input.setText("Renamed passage"),
    lambda dialog: dialog.face_input.setCurrentIndex(dialog.face_input.findData("RIGHT")),
    lambda dialog: dialog.through_input.setChecked(True),
))
def test_name_face_and_through_changes_invalidate_a_checked_cut(passage_dialog, change):
    dialog, _, _ = passage_dialog
    configure_cross_drill(dialog)
    assert dialog.check_intersections()
    change(dialog)
    assert dialog.analysis is None and not dialog.apply_button.isEnabled()


def test_failed_cut_keeps_touch_diagnostics_without_enabling_apply(passage_dialog, monkeypatch):
    dialog, _, _ = passage_dialog
    configure_cross_drill(dialog)
    contact = passages.PassageContact("target", "Touching target", "bore", "touches", 0, 0)
    def fail(*args):
        raise passages.PassageError("The proposed tangent cut is invalid.", [contact])
    monkeypatch.setattr(passages, "analyze_passage", fail)
    assert not dialog.check_intersections()
    assert dialog.contacts_table.rowCount() == 1
    assert dialog.contacts_table.item(0, 1).text() == "Touch / tolerance"
    assert not dialog.apply_button.isEnabled() and dialog.project is None
    assert "tangent" in dialog.error_label.text().lower()


def test_invalid_target_retains_values_and_disables_check(passage_dialog):
    dialog, _, _ = passage_dialog
    configure_cross_drill(dialog)
    dialog.u_input.setValue(1)
    assert not dialog.check_button.isEnabled()
    assert "fit strictly" in dialog.error_label.text().lower()
    assert dialog.u_input.value() == 1
    assert not dialog.check_intersections()
    assert dialog.project is None
    dialog.u_input.setValue(30)
    assert dialog.check_intersections()


def test_cancel_keeps_the_original_project_unchanged(passage_dialog):
    dialog, project, _ = passage_dialog
    original = copy.deepcopy(project)
    configure_cross_drill(dialog)
    assert dialog.check_intersections()
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert project == original and dialog.project is None


def test_mouse_pick_updates_dialog_coordinates_only_and_escape_restores(passage_dialog, passage_qt_app, monkeypatch):
    dialog, project, _ = passage_dialog
    original = copy.deepcopy(project)
    dialog.show()
    passage_qt_app.processEvents()
    dialog.viewport.set_view("Top")
    monkeypatch.setattr(passages, "analyze_passage", lambda *args: pytest.fail("Picking analyzed CAD"))
    monkeypatch.setattr(geometry, "build_model", lambda *args: pytest.fail("Picking rebuilt CAD"))
    before = dialog.draft_feature()
    dialog.start_pick()
    QTest.mouseClick(dialog.viewport, Qt.MouseButton.LeftButton, pos=screen(dialog.viewport, (40, 30, 50)))
    assert dialog.viewport.placement_face == "TOP"
    move(dialog.viewport, screen(dialog.viewport, (55, 35, 50)))
    QTest.mouseClick(dialog.viewport, Qt.MouseButton.LeftButton, pos=screen(dialog.viewport, (55, 35, 50)))
    assert not dialog._picking and not dialog.viewport.placement_active
    assert dialog.u_input.value() == pytest.approx(55, abs=.3)
    assert dialog.v_input.value() == pytest.approx(35, abs=.3)
    assert dialog.draft_feature().id == before.id
    accepted_location = (dialog.face_input.currentData(), dialog.u_input.value(), dialog.v_input.value())
    dialog.start_pick()
    QTest.mouseClick(dialog.viewport, Qt.MouseButton.LeftButton, pos=screen(dialog.viewport, (40, 30, 50)))
    move(dialog.viewport, screen(dialog.viewport, (60, 40, 50)))
    QTest.keyClick(dialog.viewport, Qt.Key.Key_Escape)
    assert not dialog._picking and dialog.result() != QDialog.DialogCode.Accepted
    assert (dialog.face_input.currentData(), dialog.u_input.value(), dialog.v_input.value()) == accepted_location
    assert project == original


def test_cancel_button_rejects_whole_dialog_even_while_picking(passage_dialog):
    dialog, _, _ = passage_dialog
    dialog.start_pick()
    dialog.reject()
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert not dialog.viewport.placement_active


def test_apply_rejects_external_source_changed_after_check(passage_qt_app, tmp_path):
    path = tmp_path / "independent-cutter.step"
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepPrimAPI_MakeCylinder(6, 25).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    info = imported_models.inspect_step(path)
    feature = imported_models.make_cavity(info, "TOP", 30, 30, source_origin=(0, 0, 0),
        source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)
    project = model.Project(block=model.Block(80, 60, 50), imported_cavities=[feature])
    dialog = PassageDialog(project, result=geometry.build_model(project))
    configure_cross_drill(dialog)
    assert dialog.check_intersections()
    path.write_bytes(path.read_bytes() + b"\n/* changed during review */\n")
    dialog.accept()
    assert dialog.project is None and not dialog.apply_button.isEnabled()
    assert "changed" in dialog.error_label.text().lower() or "mismatch" in dialog.error_label.text().lower()
    dialog.reject()
