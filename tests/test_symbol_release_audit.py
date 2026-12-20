"""Original symbol packaging cannot leak drawings or omit portable DXF data."""
import copy
import importlib.util
import json
from pathlib import Path
import stat
import zipfile

import ezdxf
import pytest

from manifold_studio.symbol_library import SymbolLibrary, write_dxf


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("audit_symbol_release", ROOT / "tools/audit_symbol_release.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "source"
    folder = root / "manifold_studio/symbols"
    folder.mkdir(parents=True)
    library = SymbolLibrary()
    entry = library.get("basic:pump-fixed")
    document = {"format": "manifold-studio.hydraulic-symbol-library", "version": 1,
                "name": "Original symbol release fixture", "entries": [entry]}
    (folder / "symbols.json").write_text(json.dumps(document), encoding="utf-8")
    (folder / entry["dxf"]).write_bytes((library.directory / entry["dxf"]).read_bytes())
    (folder / "README.md").write_text("Original synthetic fixture symbol assets.", encoding="utf-8")
    return root, folder, document


def save_manifest(folder, document):
    (folder / "symbols.json").write_text(json.dumps(document), encoding="utf-8")


def pack(root, destination):
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in root.rglob("*"):
            if file.is_file():
                archive.write(file, Path("ManifoldDesignStudio-source") / file.relative_to(root))
    return destination


def rejects_directory_and_zip(tree, tmp_path, match=None):
    root, _, _ = tree
    with pytest.raises(guard.AuditError, match=match):
        guard.audit_directory(root)
    with pytest.raises(guard.AuditError, match=match):
        guard.audit_archive(pack(root, tmp_path / "bad.zip"))


def test_original_directory_and_archive_have_matching_drawing_hashes(tree, tmp_path):
    root, _, _ = tree
    first = guard.audit_directory(root)
    packed = guard.audit_archive(pack(root, tmp_path / "symbols.zip"))
    assert first["passed"] and packed["passed"]
    assert first["count"] == first["symbol_count"] == packed["symbol_count"] == 1
    assert first["dxf_count"] == packed["dxf_count"] == 1
    assert first["filled_symbol_count"] == 1
    assert {row["sha256"] for row in first["assets"]} == {row["sha256"] for row in packed["assets"]}
    assert set(first["reference_domains"]) <= guard.MANUFACTURER_DOMAINS


def test_actual_bundled_starter_symbol_library_passes_release_gate():
    report = guard.audit_directory(ROOT)
    assert report["passed"] and report["symbol_count"] == report["dxf_count"] == 16
    assert report["filled_symbol_count"] >= 2


def test_portable_internal_layout_is_detected(tree, tmp_path):
    root, folder, document = tree
    target = tmp_path / "portable/_internal/manifold_studio/symbols"
    target.mkdir(parents=True)
    for source in folder.iterdir():
        (target / source.name).write_bytes(source.read_bytes())
    report = guard.audit_directory(target.parents[2])
    assert report["symbol_count"] == len(document["entries"])


@pytest.mark.parametrize("field,value", [("format", "other"), ("version", True), ("version", 99),
                                         ("entries", []), ("entries", "not-a-list")])
def test_invalid_symbol_manifest_is_rejected(tree, tmp_path, field, value):
    _, folder, document = tree
    document[field] = value
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path)


def test_duplicate_symbol_ids_are_rejected(tree, tmp_path):
    _, folder, document = tree
    document["entries"].append(copy.deepcopy(document["entries"][0]))
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path, "unique")


@pytest.mark.parametrize("authorship", [None, "vendor", "user", "copied", "Original"])
def test_nonoriginal_or_missing_authorship_cannot_ship(tree, tmp_path, authorship):
    _, folder, document = tree
    if authorship is None:
        document["entries"][0].pop("authorship")
    else:
        document["entries"][0]["authorship"] = authorship
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path, "original")


@pytest.mark.parametrize("url", ["http://www.parker.com/reference.pdf", "https://example.com/reference.pdf",
                                 "https://parker.com.evil.example/reference.pdf", "https://parker.com@evil.example/file",
                                 "https://www.parker.com:444/reference.pdf", "https://www.parker.com/file#fragment"])
def test_references_must_be_https_approved_manufacturer_sources(tree, tmp_path, url):
    _, folder, document = tree
    document["entries"][0]["sources"] = [{"title": "Untrusted fixture", "url": url}]
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path)


def test_missing_reference_provenance_is_rejected(tree, tmp_path):
    _, folder, document = tree
    document["entries"][0]["sources"] = []
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path, "provenance")


@pytest.mark.parametrize("drawing", ["../outside.dxf", "/absolute.dxf", "C:/outside.dxf",
                                     "folder/../../outside.dxf", "folder\\outside.dxf", "file.dwg"])
def test_dxf_references_cannot_escape_or_use_nonportable_paths(tree, tmp_path, drawing):
    _, folder, document = tree
    outside = tmp_path / "outside.dxf"
    outside.write_bytes(b"private original outside file")
    document["entries"][0]["dxf"] = drawing
    save_manifest(folder, document)
    rejects_directory_and_zip(tree, tmp_path)
    assert outside.read_bytes() == b"private original outside file"


def test_missing_drawing_is_rejected(tree, tmp_path):
    _, folder, document = tree
    (folder / document["entries"][0]["dxf"]).unlink()
    rejects_directory_and_zip(tree, tmp_path, "missing")


def test_extra_unreferenced_drawing_is_rejected(tree, tmp_path):
    _, folder, _ = tree
    (folder / "private-vendor.dxf").write_bytes(b"unreferenced DXF")
    rejects_directory_and_zip(tree, tmp_path, "Unreferenced")


def test_unexpected_cad_asset_in_symbol_folder_is_rejected(tree, tmp_path):
    _, folder, _ = tree
    (folder / "external.step").write_bytes(b"not a symbol")
    rejects_directory_and_zip(tree, tmp_path, "Unexpected")


@pytest.mark.parametrize("units", [0, ezdxf.units.IN])
def test_shipped_drawings_must_declare_millimetres(tree, tmp_path, units):
    _, folder, document = tree
    path = folder / document["entries"][0]["dxf"]
    drawing = ezdxf.readfile(path)
    drawing.units = units
    drawing.saveas(path)
    rejects_directory_and_zip(tree, tmp_path, "millimetres")


def test_nonfinite_geometry_is_rejected(tree, tmp_path):
    _, folder, document = tree
    drawing = ezdxf.new("R2010")
    drawing.units = ezdxf.units.MM
    drawing.modelspace().add_line((float("nan"), 0), (1, 1))
    drawing.saveas(folder / document["entries"][0]["dxf"])
    rejects_directory_and_zip(tree, tmp_path)


def test_unsupported_dxf_entities_cannot_hide_in_release_drawings(tree, tmp_path):
    _, folder, document = tree
    drawing = ezdxf.new("R2010")
    drawing.units = ezdxf.units.MM
    drawing.modelspace().add_3dface([(0, 0, 0), (1, 0, 0), (0, 1, 0)])
    drawing.saveas(folder / document["entries"][0]["dxf"])
    rejects_directory_and_zip(tree, tmp_path, "Unsupported DXF")


def test_liquid_pump_glyph_must_keep_filled_triangle(tree, tmp_path):
    _, folder, document = tree
    path = folder / document["entries"][0]["dxf"]
    write_dxf(path, [{"type": "circle", "cx": 0, "cy": 0, "r": 8},
                     {"type": "polyline", "points": [[-2, 0], [2, 0], [0, 4]], "closed": True}])
    rejects_directory_and_zip(tree, tmp_path, "filled liquid triangle")


def test_source_private_user_libraries_and_generated_builds_are_not_counted(tree):
    root, _, _ = tree
    private = root / "user-libraries/manifold_studio/symbols"
    private.mkdir(parents=True)
    (private / "symbols.json").write_text("not a shipped library")
    generated = root / "portable-old/manifold_studio/symbols"
    generated.mkdir(parents=True)
    (generated / "symbols.json").write_text("not a shipped library")
    assert guard.audit_directory(root)["symbol_count"] == 1


@pytest.mark.parametrize("name", ["../escape.dxf", "/absolute.dxf", "C:/escape.dxf", "folder/../../escape.dxf"])
def test_unsafe_archive_paths_are_rejected_even_outside_symbol_tree(tree, tmp_path, name):
    root, _, _ = tree
    path = pack(root, tmp_path / "unsafe.zip")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(name, b"must not extract")
    with pytest.raises(guard.AuditError, match="Unsafe"):
        guard.audit_archive(path)


def test_archive_rejects_private_libraries_and_symbolic_links(tree, tmp_path):
    root, _, _ = tree
    path = pack(root, tmp_path / "private.zip")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("user-libraries/symbols/private.dxf", b"not public")
    with pytest.raises(guard.AuditError, match="Private"):
        guard.audit_archive(path)
    path = pack(root, tmp_path / "symlink.zip")
    info = zipfile.ZipInfo("ManifoldDesignStudio-source/manifold_studio/symbols/link.dxf")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(info, "../../outside.dxf")
    with pytest.raises(guard.AuditError, match="symbolic links"):
        guard.audit_archive(path)


def test_archive_rejects_case_ambiguous_duplicates(tree, tmp_path):
    root, _, _ = tree
    path = pack(root, tmp_path / "duplicate.zip")
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("MANIFOLDDESIGNSTUDIO-SOURCE/MANIFOLD_STUDIO/SYMBOLS/SYMBOLS.JSON", b"ambiguous metadata")
    with pytest.raises(guard.AuditError, match="Duplicate archive"):
        guard.audit_archive(path)
