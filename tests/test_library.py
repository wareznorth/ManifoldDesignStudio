"""Independent cavity format, user authoring, and geometric interpretation."""
import copy
import hashlib
import json
import math
from pathlib import Path

import pytest

from manifold_studio import geometry, model
from manifold_studio.library import (
    CavityLibrary, LibraryError, LIBRARY_FORMAT, save_library,
    validate_library_document,
)


def document():
    return {"format": LIBRARY_FORMAT, "version": 1, "name": "Authoring test", "entries": [{
        "id": "author:example", "name": "Original example", "units": "mm",
        "category": "Custom Cavity", "manufacturer": "Author", "description": "Two explicit segments",
        "geometry": {"kind": "parametric", "segments": [
            {"diameter": 12, "length": 5}, {"diameter": 8, "end_diameter": 0, "length": 6}]},
        "datum": {"origin": "mouth", "inward_axis": "+Z", "u_axis": "+X", "status": "defined"},
        "ports": [], "sources": [{"id": "author:user", "title": "User-authored definition",
            "publisher": "User", "redistribution": "original"}], "metadata": {"note": "Independent fixture"}}]}


def test_independent_geometry_uses_explicit_lengths_and_matches_analytic_volume():
    library = CavityLibrary.from_document(document())
    profile = library.profile("author:example")
    assert profile.supported
    assert profile.total_depth_mm == 11
    assert profile.max_diameter_mm == 12
    assert [(x.diameter, x.length, x.end_diameter) for x in profile.steps_mm] == [(12, 5, None), (8, 6, 0)]
    bore = library.make_bore("author:example", "TOP", 30, 25)
    result = geometry.build_model(model.Project(block=model.Block(60, 50, 40), bores=[bore]))
    assert result.removed_volume == pytest.approx(math.pi * (6**2 * 5 + 4**2 * 6 / 3), rel=1e-10)


def test_user_library_roundtrip_and_project_provenance_are_detached(tmp_path):
    raw = document()
    library = CavityLibrary.from_document(raw)
    raw["entries"][0]["name"] = "External mutation"
    path = tmp_path / "my-cavities.json"
    library.write(path)
    loaded = CavityLibrary(path)
    assert loaded.get("author:example").name == "Original example"
    snapshot = loaded.document
    snapshot["entries"][0]["geometry"]["segments"][0]["diameter"] = 99
    assert loaded.profile("author:example").steps_mm[0].diameter == 12
    returned = loaded.get("author:example")
    returned.geometry["segments"][0]["diameter"] = 100
    assert loaded.get("author:example").geometry["segments"][0]["diameter"] == 12
    bore = loaded.make_bore("author:example", "TOP", 30, 25)
    definition = loaded.document["entries"][0]
    digest = hashlib.sha256(json.dumps(definition, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    assert bore.library_source["definition_sha256"] == digest
    assert bore.library_source["definition"] == definition
    project_path = tmp_path / "project.json"
    model.save_project(model.Project(bores=[bore]), project_path)
    restored = model.load_project(project_path)
    assert restored.bores[0].library_source == bore.library_source


def test_inch_segments_convert_to_project_millimetres_once():
    raw = document()
    raw["entries"][0]["units"] = "inch"
    raw["entries"][0]["geometry"]["segments"] = [{"diameter": 0.5, "length": 1.25, "end_diameter": 0.25}]
    library = CavityLibrary.from_document(raw)
    profile = library.profile("author:example")
    assert profile.steps_mm[0].diameter == pytest.approx(12.7)
    assert profile.steps_mm[0].length == pytest.approx(31.75)
    assert profile.steps_mm[0].end_diameter == pytest.approx(6.35)
    assert library.document == raw


def test_bundled_sun_records_are_public_references_with_reviewed_download_workflow():
    library = CavityLibrary()
    assert library.statistics["entries"] == 4
    assert library.statistics["parametric"] == 2
    assert library.statistics["step_references"] == 2
    for code, ports in (("T-10A", 2), ("T-11A", 3)):
        entry = library.get("sun:" + code)
        assert entry.manufacturer == "Sun Hydraulics"
        assert entry.ports == []
        assert entry.metadata["published_port_count"] == ports
        assert entry.geometry["download_url"] == f"https://cmsimages.sunhydraulics.com/CavityDownloads/CavityFiles/{code}.stp"
        assert entry.geometry["storage"] == "user-local"
        assert entry.datum["status"] == "review-required"
        assert all(source["redistribution"] == "reference-only" for source in entry.sources)
        profile = library.profile(entry.id)
        assert not profile.supported and not profile.steps_mm
        with pytest.raises(LibraryError, match="model review"):
            library.make_bore(entry.id, "TOP", 50, 50)


def test_search_combines_literal_words_and_filters_without_executable_syntax():
    library = CavityLibrary()
    assert [entry.id for entry in library.search("sun 11A", manufacturer="Sun Hydraulics")] == ["sun:T-11A"]
    assert not library.search("T-11A", units="inch")
    assert not library.search("%")
    assert not library.search("' OR 1=1")
    assert library.search("drill", category="Drill Hole")[0].id == "original:drill-6mm"
    assert len(library.search(limit=1)) == 1
    assert "Sun Hydraulics" in library.manufacturers()
    with pytest.raises(LibraryError):
        library.search(limit=True)
    with pytest.raises(LibraryError):
        library.get("missing")


@pytest.mark.parametrize("change", [
    lambda d: d.update(version=2),
    lambda d: d.update(version=True),
    lambda d: d.update(format="other-format"),
    lambda d: d.update(unexpected="payload"),
    lambda d: d["entries"].append(copy.deepcopy(d["entries"][0])),
    lambda d: d["entries"][0].update(units="metres"),
    lambda d: d["entries"][0].update(id="bad id"),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(length=-1),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(length=0),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(diameter=True),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(diameter="12/2"),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(end_diameter=-1),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(length=2001),
    lambda d: d["entries"][0]["geometry"]["segments"][0].update(length=float("inf")),
    lambda d: d["entries"][0]["metadata"].update(bad=float("nan")),
    lambda d: d["entries"][0]["metadata"].update(bad=object()),
    lambda d: d["entries"][0]["datum"].update(origin="unknown"),
    lambda d: d["entries"][0]["sources"][0].update(url="file:///secret"),
    lambda d: d["entries"][0]["sources"][0].update(url="https://user:pass@example.com/"),
])
def test_malformed_and_ambiguous_definitions_are_rejected(change):
    raw = document()
    change(raw)
    with pytest.raises(LibraryError):
        validate_library_document(raw)


def test_port_metadata_requires_explicit_reference_valid_bounds_and_source_identity():
    raw = document()
    raw["entries"][0]["ports"] = [{"number": 7, "kind": "side", "start": 3, "end": 4,
        "reference": "mouth", "verified": True, "source_id": "author:user"}]
    library = CavityLibrary.from_document(raw)
    assert library.get("author:example").ports[0]["number"] == 7
    assert library.profile("author:example").warnings
    for change in ({"end": 2}, {"source_id": "missing"}, {"verified": 1}, {"reference": "unspecified"}):
        changed = copy.deepcopy(raw)
        changed["entries"][0]["ports"][0].update(change)
        with pytest.raises(LibraryError):
            CavityLibrary.from_document(changed)


def test_download_reference_cannot_redirect_the_fixed_sun_workflow():
    raw = CavityLibrary().document
    sun = next(entry for entry in raw["entries"] if entry["id"] == "sun:T-10A")
    sun["geometry"]["download_url"] = "https://example.com/T-10A.stp"
    with pytest.raises(LibraryError, match="official Sun"):
        CavityLibrary.from_document(raw)


def test_save_failure_preserves_previous_library_and_cleans_temporary_file(tmp_path, monkeypatch):
    destination = tmp_path / "library.json"
    save_library(destination, document())
    original = destination.read_bytes()
    invalid = document()
    invalid["entries"][0]["geometry"]["segments"][0]["diameter"] = -3
    with pytest.raises(LibraryError):
        save_library(destination, invalid)
    assert destination.read_bytes() == original
    def fail_replace(*args):
        raise OSError("Simulated replace failure")
    monkeypatch.setattr("manifold_studio.library.os.replace", fail_replace)
    with pytest.raises(LibraryError, match="save library"):
        save_library(destination, document())
    assert destination.read_bytes() == original
    assert list(tmp_path.iterdir()) == [destination]


def test_empty_library_is_valid_and_bounded_loader_rejects_invalid_json(tmp_path):
    raw = document()
    raw["entries"] = []
    assert CavityLibrary.from_document(raw).search() == []
    path = tmp_path / "invalid.json"
    path.write_text('{"format": NaN}', encoding="utf-8")
    with pytest.raises(LibraryError):
        CavityLibrary(path)
    with pytest.raises(LibraryError):
        CavityLibrary(tmp_path / "missing.json")
