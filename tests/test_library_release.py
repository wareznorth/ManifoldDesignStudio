"""Release gates reject data leakage in both source trees and ZIP contents."""
import copy
import importlib.util
import json
from pathlib import Path
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("audit_library_release", ROOT / "tools/audit_library_release.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


@pytest.fixture
def release_tree(tmp_path):
    root = tmp_path / "release"
    data = root / "_internal/manifold_studio/data"
    data.mkdir(parents=True)
    document = json.loads((ROOT / "manifold_studio/data/library.json").read_text(encoding="utf-8"))
    (data / "library.json").write_text(json.dumps(document), encoding="utf-8")
    (data / "README.md").write_text("Independent definitions; manufacturer CAD remains local.", encoding="utf-8")
    (root / "sqlite3.dll").write_bytes(b"native runtime dependency")
    # The checker must not mistake its own regression rules for bundled data.
    (root / "application.py").write_text("forbidden_name = 'cavity_library.sqlite'", encoding="utf-8")
    return root, data, document


def archive_tree(root, destination):
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in root.rglob("*"):
            if file.is_file():
                archive.write(file, Path("ManifoldStudio") / file.relative_to(root))
    return destination


def test_clean_directory_and_zip_record_matching_definition_hashes(release_tree, tmp_path):
    root, _, document = release_tree
    directory = guard.audit_directory(root)
    packed = guard.audit_archive(archive_tree(root, tmp_path / "release.zip"))
    assert directory["passed"] and packed["passed"]
    assert directory["library_entries"] == packed["library_entries"] == len(document["entries"])
    assert {row["sha256"] for row in directory["bundled_definition_files"]} == {
        row["sha256"] for row in packed["bundled_definition_files"]}


@pytest.mark.parametrize("name", ["cavity_library.sqlite", "cavity_library.manifest.json",
                                  "cavity_library.audit.json", "cavity_library.verification.json",
                                  "copied.mdb", "copied.sqlite3", "copied.db", "T-10A.stp", "T-11A.step", "tool.stl"])
def test_old_or_binary_bundled_data_is_rejected_in_directory_and_zip(release_tree, tmp_path, name):
    root, data, _ = release_tree
    (data / name).write_bytes(b"unwanted release asset")
    with pytest.raises(guard.AuditError):
        guard.audit_directory(root)
    with pytest.raises(guard.AuditError):
        guard.audit_archive(archive_tree(root, tmp_path / "bad.zip"))


@pytest.mark.parametrize("filename", ["import_cavity_library.py", "export_mdb_raw.ps1"])
def test_retired_conversion_tooling_is_not_a_source_release_input(release_tree, filename):
    root, _, _ = release_tree
    (root / filename).write_text("retired", encoding="utf-8")
    with pytest.raises(guard.AuditError, match="Retired catalog artifact"):
        guard.audit_directory(root)


@pytest.mark.parametrize("source", [{"source_database": "source"}, {"definition": {"Circle0Dia": 20}},
                                    {"definition": {"Circle12Depth": 40}},
                                    {"source_table": "legacy_profile"}, {"source_key": "legacy-record"}])
def test_example_provenance_cannot_reintroduce_removed_catalog(release_tree, source):
    root, _, _ = release_tree
    examples = root / "examples"
    examples.mkdir()
    (examples / "profile.json").write_text(json.dumps({"bores": [{"library_source": source}]}), encoding="utf-8")
    with pytest.raises(guard.AuditError, match="Retired catalog"):
        guard.audit_directory(root)


def test_wrong_format_or_missing_library_cannot_pass(release_tree):
    root, data, document = release_tree
    invalid = copy.deepcopy(document)
    invalid["version"] = 99
    (data / "library.json").write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(guard.AuditError, match="Invalid bundled library"):
        guard.audit_directory(root)
    (data / "library.json").unlink()
    with pytest.raises(guard.AuditError, match="No independent"):
        guard.audit_directory(root)


def test_example_csv_cannot_embed_a_retired_record(release_tree):
    root, _, _ = release_tree
    examples = root / "examples"
    examples.mkdir()
    (examples / "schedule.csv").write_text('id,library_source_json\n1,"{""source_database"":""old""}"', encoding="utf-8")
    with pytest.raises(guard.AuditError, match="Retired catalog field"):
        guard.audit_directory(root)


def test_source_private_downloads_and_caches_are_not_release_inputs(release_tree):
    root, _, _ = release_tree
    private = root / "user-libraries/sun"
    private.mkdir(parents=True)
    (private / "T-10A.stp").write_bytes(b"local download")
    cache = root / ".venv/manifold_studio/data"
    cache.mkdir(parents=True)
    (cache / "cavity_library.sqlite").write_bytes(b"development copy")
    assert guard.audit_directory(root)["passed"]


@pytest.mark.parametrize("bad_name", ["../escape", "/absolute/file", "C:/windows/file", "folder/../../escape"])
def test_archive_paths_must_stay_inside_the_package(tmp_path, bad_name):
    archive = tmp_path / "bad-path.zip"
    with zipfile.ZipFile(archive, "w") as packed:
        packed.writestr(bad_name, "bad")
    with pytest.raises(guard.AuditError, match="Unsafe archive path"):
        guard.audit_archive(archive)


def test_archive_cannot_publish_private_user_downloads(release_tree, tmp_path):
    root, _, _ = release_tree
    private = root / "user-libraries/sun"
    private.mkdir(parents=True)
    (private / "T-10A.stp").write_bytes(b"user-local model")
    with pytest.raises(guard.AuditError, match="Private user library"):
        guard.audit_archive(archive_tree(root, tmp_path / "private.zip"))
