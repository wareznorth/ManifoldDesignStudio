"""Library choices reach the existing Sun review flow without placing fake bores."""
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox

from manifold_studio import model
from manifold_studio.gui import MainWindow


@pytest.fixture
def library_window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    window = MainWindow()
    yield window, errors
    window.dirty = False
    window.close()
    window.deleteLater()
    app.processEvents()


def test_library_sun_choice_hands_off_designation_without_adding_bore(library_window, monkeypatch):
    from manifold_studio import library_dialog
    window, errors = library_window
    before = model.to_dict(window.project)
    dialog = SimpleNamespace(selected_sun_code="T-11A", bore=None,
                             exec=lambda: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(library_dialog, "CavityLibraryDialog", lambda *args: dialog)
    codes = []
    monkeypatch.setattr(window, "add_sun_cavity", lambda *, code: codes.append(code))
    window.add_library_cavity()
    assert codes == ["T-11A"]
    assert model.to_dict(window.project) == before
    assert not errors


def test_sun_choice_prefills_and_reviews_matching_local_model(library_window, monkeypatch, tmp_path):
    from manifold_studio import imported_model_dialog, sun_library_dialog
    window, errors = library_window
    source = tmp_path / "T-11A.stp"
    source.write_text("local model fixture", encoding="utf-8")
    observed = {}
    feature = model.ImportedCavity("T-11A", str(source), "a" * 64, "TOP", 30, 30)

    class SunDialog:
        def __init__(self, *args, **kwargs):
            self.directory = tmp_path
            self.selected_path = source
            self.code_input = QLineEdit()

        def refresh_files(self, selected=None):
            observed["selected"] = selected

        def exec(self):
            observed["code"] = self.code_input.text()
            return QDialog.DialogCode.Accepted

        def deleteLater(self):
            pass

    def import_dialog(*args, **kwargs):
        observed["import"] = kwargs
        return SimpleNamespace(feature=feature, mouse_placement=True,
                               exec=lambda: QDialog.DialogCode.Accepted, deleteLater=lambda: None)

    monkeypatch.setattr(sun_library_dialog, "SunLibraryDialog", SunDialog)
    monkeypatch.setattr(imported_model_dialog, "ImportedModelDialog", import_dialog)
    monkeypatch.setattr(window, "_accept_new_cavity", lambda item, mouse: observed.update(feature=item, mouse=mouse))
    window.add_sun_cavity(code="T-11A")
    assert observed["code"] == "T-11A"
    assert Path(observed["selected"]) == source
    assert observed["import"]["source_path"] == source
    assert observed["import"]["suggest_stock_void"] is True
    assert observed["feature"] is feature and observed["mouse"] is True
    assert not errors
