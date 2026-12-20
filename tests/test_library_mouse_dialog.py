"""Independent library selection, authoring, and Sun model review handoff."""
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from manifold_studio import model
from manifold_studio.library import CavityLibrary
from manifold_studio.library_dialog import CavityLibraryDialog, NewCavityDefinitionDialog


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    yield application
    application.processEvents()


def document(name="Test library", entry_name="Original test cavity"):
    return {
        "format": "manifold-studio.cavity-library", "version": 1, "name": name,
        "entries": [{
            "id": "test:original", "name": entry_name, "units": "mm",
            "category": "Custom Cavity", "manufacturer": "Test author",
            "geometry": {"kind": "parametric", "segments": [{"diameter": 12, "length": 30}]},
            "datum": {"origin": "mouth", "inward_axis": "+Z", "u_axis": "+X", "status": "defined"},
            "sources": [{"id": "test:source", "title": "Original test definition", "publisher": "Test author", "redistribution": "original"}],
        }],
    }


def select_id(dialog, entry_id):
    dialog.search_input.clear()
    dialog.units_filter.setCurrentIndex(0)
    dialog.refresh_search()
    row = next(index for index, entry in enumerate(dialog.entries) if entry.id == entry_id)
    dialog.catalog_table.selectRow(row)
    dialog.select_entry()


def test_mouse_selection_defers_face_fit_and_keeps_original_profile(app):
    catalog = CavityLibrary.from_document(document())
    dialog = CavityLibraryDialog(model.Block(100, 80, 10), catalog=catalog)
    assert dialog.profile.supported
    dialog.u_input.setValue(0)
    dialog.accept()
    assert dialog.bore is None
    assert dialog.error_label.text()
    dialog.mouse_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.mouse_placement
    assert dialog.selected_sun_code is None
    assert dialog.bore.library_source
    assert dialog.bore.steps == dialog.profile.steps_mm
    dialog.deleteLater()


@pytest.mark.parametrize("code", ["T-10A", "T-11A"])
def test_sun_entry_accepts_download_review_without_fabricating_bore(app, code):
    dialog = CavityLibraryDialog(model.Block())
    select_id(dialog, "sun:" + code)
    assert not dialog.profile.supported
    assert not dialog.place_button.isEnabled()
    assert not dialog.mouse_button.isEnabled()
    assert dialog.sun_button.isEnabled()
    assert "local" in dialog.source_label.text().lower()
    assert "review" in dialog.preview.message.lower()
    assert "STEP units checked on import" in dialog.entry_subtitle.text()
    assert dialog.catalog_table.item(dialog.catalog_table.currentRow(), 3).text() == "From model"
    dialog.accept_with_mouse()
    assert dialog.bore is None
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.sun_button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_sun_code == code
    assert dialog.bore is None
    assert not dialog.mouse_placement
    dialog.deleteLater()


def test_empty_search_clears_selection_and_every_placement_action(app):
    dialog = CavityLibraryDialog(model.Block())
    select_id(dialog, "sun:T-11A")
    dialog.search_input.setText("no-cavity-with-this-name-6f4e")
    dialog.refresh_search()
    assert dialog.entry is None
    assert dialog.profile is None
    assert not dialog.place_button.isEnabled()
    assert not dialog.mouse_button.isEnabled()
    assert not dialog.sun_button.isEnabled()
    dialog.accept_sun_model()
    assert dialog.selected_sun_code is None
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_new_definition_creates_independent_segments_and_source(app):
    dialog = NewCavityDefinitionDialog()
    dialog.name_input.setText("Workshop cavity")
    dialog.manufacturer_input.setText("Workshop")
    dialog.add_segment(8.0, 0.0, 4.0)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    definition = dialog.definition
    assert definition["name"] == "Workshop cavity"
    assert definition["id"].startswith("user:")
    assert definition["geometry"]["segments"] == [{"diameter": 12.0, "length": 10.0}, {"diameter": 8.0, "length": 4.0, "end_diameter": 0.0}]
    assert definition["sources"][0]["redistribution"] == "original"
    assert definition["datum"]["origin"] == "mouth"
    assert definition["ports"] == []
    dialog.deleteLater()


def test_new_definition_rejects_empty_name_or_profile(app):
    dialog = NewCavityDefinitionDialog()
    dialog.name_input.clear()
    dialog.accept()
    assert dialog.definition is None
    assert dialog.error_label.text()
    dialog.name_input.setText("Needs a profile")
    dialog.segments_table.selectRow(0)
    dialog.remove_segment()
    dialog.accept()
    assert dialog.definition is None
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_authored_definition_can_save_and_reopen_without_modifying_original(app, tmp_path):
    initial = document()
    catalog = CavityLibrary.from_document(initial)
    before = catalog.document
    dialog = CavityLibraryDialog(model.Block(), catalog=catalog)
    definition = document(entry_name="Second cavity")["entries"][0]
    definition["id"] = "test:second"
    assert dialog.add_definition(definition)
    assert dialog.entry.id == "test:second"
    assert dialog.library_modified
    assert "Unsaved changes" in dialog.library_name_label.text()
    assert catalog.document == before
    destination = tmp_path / "my-library"
    assert dialog.save_library_path(destination)
    written = destination.with_suffix(".json")
    assert json.loads(written.read_text(encoding="utf-8"))["format"] == "manifold-studio.cavity-library"
    assert not dialog.library_modified
    assert dialog.load_library_path(written)
    assert len(dialog.entries) == 2
    assert dialog.catalog.get("test:second").name == "Second cavity"
    dialog.deleteLater()


def test_invalid_library_load_preserves_current_library_and_reports_error(app, tmp_path):
    dialog = CavityLibraryDialog(model.Block(), catalog=CavityLibrary.from_document(document()))
    before = dialog.catalog.document
    path = tmp_path / "invalid.json"
    path.write_text('{"format":"unknown","entries":[]}', encoding="utf-8")
    assert not dialog.load_library_path(path)
    assert dialog.catalog.document == before
    assert dialog.entry.id == "test:original"
    assert dialog.error_label.text()
    dialog.deleteLater()


def test_entry_names_and_source_text_use_plain_text(app):
    catalog = CavityLibrary.from_document(document(entry_name="<b>Literal cavity name</b>"))
    dialog = CavityLibraryDialog(model.Block(), catalog=catalog)
    assert dialog.entry_title.textFormat() == Qt.TextFormat.PlainText
    assert dialog.entry_title.text() == "<b>Literal cavity name</b>"
    assert dialog.source_label.textFormat() == Qt.TextFormat.PlainText
    dialog.deleteLater()
