"""Local STEP review and mixed-feature GUI regressions using original test solids."""
import math
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from manifold_studio import imported_models, model
from manifold_studio.gui import BoreDialog, MainWindow
from manifold_studio.imported_model_dialog import ImportedModelDialog


@pytest.fixture(scope="session")
def import_qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture(scope="module")
def synthetic_models(tmp_path_factory):
    directory = tmp_path_factory.mktemp("original-step-fixtures")
    cylinder = BRepPrimAPI_MakeCylinder(4.0, 20.0).Shape()
    stock = BRepPrimAPI_MakeBox(30.0, 30.0, 40.0).Shape()
    void = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(15, 15, 40), gp_Dir(0, 0, -1)), 4.0, 20.0).Shape()
    cavity_block = BRepAlgoAPI_Cut(stock, void).Shape()
    paths = {}
    for name, shape in (("cutter", cylinder), ("cavity_block", cavity_block)):
        path = directory / (name + ".step")
        Interface_Static.SetCVal_s("write.step.unit", "MM")
        writer = STEPControl_Writer()
        assert writer.Transfer(shape, STEPControl_AsIs) == IFSelect_RetDone
        assert writer.Write(str(path)) == IFSelect_RetDone
        paths[name] = path
    return paths


@pytest.fixture
def imported_feature(synthetic_models):
    info = imported_models.inspect_step(synthetic_models["cutter"])
    return imported_models.make_cavity(info, "TOP", 50, 40, "Local cutter", source_origin=(0, 0, 0), source_axis=(0, 0, 1), source_u=(1, 0, 0), frame_confirmed=True)


@pytest.fixture
def mixed_window(import_qt_app, imported_feature, monkeypatch):
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *args: messages.append(str(text)))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(model.Project(name="Mixed original fixtures", block=model.Block(100, 80, 40), bores=[model.Bore("Manual bore", "TOP", 15, 15, [model.Step(6, 8)])], imported_cavities=[imported_feature]))
    yield window, messages
    window.dirty = False
    window.close()
    window.deleteLater()
    import_qt_app.processEvents()


def test_import_requires_explicit_frame_review_and_resets_it_on_datum_edit(import_qt_app, synthetic_models):
    dialog = ImportedModelDialog(model.Block(100, 80, 40), source_path=synthetic_models["cutter"])
    assert dialog.preview_result is not None
    assert not dialog.confirm_input.isChecked()
    assert not dialog.place_button.isEnabled()
    dialog.accept()
    assert dialog.feature is None
    assert "review" in dialog.error_label.text().lower()
    dialog.confirm_input.setChecked(True)
    assert dialog.place_button.isEnabled()
    dialog.origin_inputs[0].setValue(1)
    assert not dialog.confirm_input.isChecked()
    assert not dialog.place_button.isEnabled()
    dialog.confirm_input.setChecked(True)
    dialog.origin_inputs[0].lineEdit().setText("1.25")
    assert not dialog.confirm_input.isChecked()
    assert not dialog.place_button.isEnabled()
    dialog.reject()


def test_stock_void_preview_and_accept_preserve_the_actual_source_mode(import_qt_app, synthetic_models):
    dialog = ImportedModelDialog(model.Block(100, 80, 40), source_path=synthetic_models["cavity_block"])
    dialog.kind_input.setCurrentIndex(dialog.kind_input.findData("cavity_block"))
    dialog.axis_input.setCurrentIndex(5)  # -Z inward, from the upper source bound.
    assert dialog.preview_result.volume == pytest.approx(math.pi * 4 ** 2 * 20, rel=1e-6)
    assert dialog._values(dialog.origin_inputs) == pytest.approx((15, 15, 40))
    dialog.confirm_input.setChecked(True)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.feature.source_kind == "cavity_block"
    assert dialog.feature.reference_box == pytest.approx((0, 0, 0, 30, 30, 40))
    assert dialog.feature.source_axis == (0, 0, -1)
    assert dialog.feature.frame_confirmed


def test_too_thin_stock_retains_placement_until_opposite_breakthrough_is_explicit(import_qt_app, synthetic_models):
    dialog = ImportedModelDialog(model.Block(100, 80, 10), source_path=synthetic_models["cutter"])
    dialog.confirm_input.setChecked(True)
    dialog.accept()
    assert dialog.feature is None
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.error_label.text()
    assert "20.000" in dialog.depth_label.text()
    assert "opposite face" in dialog.breakthrough_input.text().lower()
    dialog.breakthrough_input.setChecked(True)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.feature.allow_breakthrough


def test_mouse_placement_reviews_source_but_defers_target_fit(import_qt_app, synthetic_models, monkeypatch):
    from manifold_studio import geometry

    dialog = ImportedModelDialog(model.Block(100, 80, 10), source_path=synthetic_models["cutter"])
    dialog.u_input.setValue(0)  # Will not fit here; the viewport chooses the target.
    assert not dialog.mouse_button.isEnabled()
    dialog.accept_with_mouse()
    assert dialog.feature is None
    dialog.confirm_input.setChecked(True)
    assert dialog.mouse_button.isEnabled()
    monkeypatch.setattr(geometry, "build_model", lambda *_: pytest.fail("Mouse source review must not build an arbitrary target cut"))
    dialog.mouse_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.mouse_placement
    assert dialog.feature.u == 0
    assert dialog.feature.frame_confirmed
    assert not dialog.feature.allow_breakthrough


def test_mouse_placement_rejects_embedded_source_datum(import_qt_app, synthetic_models):
    dialog = ImportedModelDialog(model.Block(100, 80, 40), source_path=synthetic_models["cutter"])
    dialog.origin_inputs[2].setValue(1)
    dialog.confirm_input.setChecked(True)
    dialog.accept_with_mouse()
    assert dialog.feature is None
    assert not dialog.mouse_placement
    assert "entry plane" in dialog.error_label.text().lower()
    dialog.reject()


def test_editing_existing_step_preserves_numeric_apply(import_qt_app, imported_feature):
    dialog = ImportedModelDialog(model.Block(100, 80, 40), feature=imported_feature)
    assert dialog.mouse_button is None
    dialog.accept_with_mouse()
    assert dialog.feature is None
    assert not dialog.mouse_placement
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.feature.id == imported_feature.id
    assert not dialog.mouse_placement


def test_mixed_rows_toggle_duplicate_delete_the_selected_cad_feature_only(mixed_window):
    window, messages = mixed_window
    assert window.feature_table.rowCount() == 2
    window.feature_table.selectRow(1)
    original_id = window.project.imported_cavities[0].id
    assert window.selected_bore() is None
    assert window.selected_feature().id == original_id
    assert window.feature_table.item(1, 3).text() == "STEP"
    assert "local step" in window.selection_detail.text().lower()
    volume = window.result.volume
    window.feature_table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
    assert not window.project.imported_cavities[0].enabled
    assert window.project.bores[0].enabled
    assert window.result.volume > volume
    window.feature_table.item(1, 0).setCheckState(Qt.CheckState.Checked)
    assert window.project.imported_cavities[0].enabled
    window.duplicate_selected_bore()
    assert len(window.project.imported_cavities) == 2
    assert len(window.project.bores) == 1
    assert window.project.imported_cavities[1].id != original_id
    assert window.project.imported_cavities[1].u != window.project.imported_cavities[0].u
    window.delete_selected_bore()
    assert len(window.project.imported_cavities) == 1
    assert window.project.imported_cavities[0].id == original_id
    assert len(window.project.bores) == 1
    assert not messages


def test_imported_row_edit_opens_placement_editor_and_preserves_source(mixed_window, monkeypatch):
    window, messages = mixed_window
    window.feature_table.selectRow(1)
    original = window.project.imported_cavities[0]

    def edit_placement(dialog):
        assert dialog.confirm_input.isChecked()
        dialog.u_input.setValue(60)
        dialog.rotation_input.setValue(25)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(ImportedModelDialog, "exec", edit_placement)
    monkeypatch.setattr(BoreDialog, "exec", lambda *_: pytest.fail("Imported CAD must not be converted into bore steps"))
    window.edit_selected_bore()
    changed = window.project.imported_cavities[0]
    assert changed.id == original.id
    assert changed.source_path == original.source_path
    assert changed.source_sha256 == original.source_sha256
    assert changed.source_axis == original.source_axis
    assert changed.u == 60
    assert changed.rotation_degrees == 25
    assert len(window.project.bores) == 1
    assert not messages


def test_source_preview_fits_nonzero_coordinates_with_review_markers(import_qt_app, synthetic_models):
    dialog = ImportedModelDialog(model.Block(100, 80, 40), source_path=synthetic_models["cavity_block"])
    dialog.kind_input.setCurrentIndex(dialog.kind_input.findData("cavity_block"))
    dialog.axis_input.setCurrentIndex(5)
    dialog.show()
    import_qt_app.processEvents()
    for view in ("Isometric", "Top", "Front", "Right", "Back", "Left", "Bottom"):
        dialog.viewport.set_view(view)
        dialog.viewport._render()
        assert not dialog.viewport._last_error
        assert dialog.viewport._image is not None
        assert np.isfinite(dialog.viewport._project(dialog.preview_result.triangles)).all()
    assert dialog.viewport.source_bounds[0] > 0
    assert dialog.viewport.frame_marker is not None
    dialog.reject()
