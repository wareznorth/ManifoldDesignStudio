"""The Sun workflow suggests geometry-derived frames but still requires review."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import pytest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from manifold_studio import model
from manifold_studio.gui import MainWindow
from manifold_studio.imported_model_dialog import ImportedModelDialog
import manifold_studio.sun_library_dialog as library_ui


@pytest.fixture(scope="session")
def workflow_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def workflow_window(workflow_app, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    assert window.set_project(model.Project(block=model.Block(120, 100, 100)))
    yield window
    window.dirty = False
    window.close()
    window.deleteLater()
    workflow_app.processEvents()


def original_model(path, through=False):
    stock = BRepPrimAPI_MakeBox(30, 30, 40).Shape()
    tool = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(11, 17, 40), gp_Dir(0, 0, -1)), 4, 40 if through else 20).Shape()
    writer = STEPControl_Writer()
    assert writer.Transfer(BRepAlgoAPI_Cut(stock, tool).Shape(), STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone
    return path


def test_sun_open_suggests_blind_void_frame_without_auto_confirming(workflow_window, tmp_path):
    path = original_model(tmp_path / "T-999A.stp")
    dialog = ImportedModelDialog(workflow_window.project.block, workflow_window, source_path=path, suggest_stock_void=True)
    assert dialog.kind_input.currentData() == "cavity_block"
    assert dialog._values(dialog.origin_inputs) == pytest.approx((11, 17, 40))
    assert dialog._values(dialog.axis_components) == pytest.approx((0, 0, -1))
    assert dialog._values(dialog.u_components) == pytest.approx((1, 0, 0))
    assert not dialog.confirm_input.isChecked() and not dialog.place_button.isEnabled()
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.confirm_input.setChecked(True)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.feature.frame_confirmed and dialog.feature.source_kind == "cavity_block"


def test_sun_entry_button_routes_local_model_through_review(workflow_window, tmp_path, monkeypatch):
    window = workflow_window
    path = original_model(tmp_path / "T-999B.stp")
    monkeypatch.setattr(library_ui, "SunLibraryDialog", lambda *args, **kwargs: SimpleNamespace(
        selected_path=path, exec=lambda: QDialog.DialogCode.Accepted, deleteLater=lambda: None))
    reviewed = []
    def review(dialog):
        assert not dialog.confirm_input.isChecked()
        assert dialog.kind_input.currentData() == "cavity_block"
        reviewed.append(True)
        dialog.confirm_input.setChecked(True)
        dialog.accept()
        return dialog.result()
    monkeypatch.setattr(ImportedModelDialog, "exec", review)
    window.add_sun_cavity()
    assert reviewed == [True]
    assert len(window.project.imported_cavities) == 1
    feature = window.project.imported_cavities[0]
    assert feature.source_path == str(path.resolve()) and feature.frame_confirmed
    assert window.dirty


def test_ambiguous_model_requires_manual_source_type_and_datum(workflow_window, tmp_path):
    path = original_model(tmp_path / "T-999C.stp", through=True)
    dialog = ImportedModelDialog(workflow_window.project.block, workflow_window, source_path=path, suggest_stock_void=True)
    assert not dialog.confirm_input.isChecked()
    assert "manually" in dialog.warnings_label.text()
    assert not dialog.place_button.isEnabled()
