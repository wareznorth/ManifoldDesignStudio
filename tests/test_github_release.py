"""Public source exports omit local material and remain self-contained."""
import base64
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import zipfile
import zlib

import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("prepare_github", ROOT / "tools/prepare_github.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    for name in guard.REQUIRED_FILES:
        (root / name).write_text("Original public fixture\n", encoding="utf-8")
    (root / "manifold_studio").mkdir()
    (root / "manifold_studio/__init__.py").write_text('__version__ = "1.2.3"\n', encoding="utf-8")
    for name in ("data", "symbols"):
        shutil.copytree(ROOT / "manifold_studio" / name, root / "manifold_studio" / name)
    (root / "docs").mkdir()
    (root / "docs/github-upload.md").write_text("Upload the prepared source only.\n", encoding="utf-8")
    return root


def test_export_is_fresh_complete_audited_and_portable(source, tmp_path):
    (source / "LICENSE").write_text("Application license fixture\n", encoding="utf-8")
    (source / ".github/workflows").mkdir(parents=True)
    (source / ".github/workflows/ci.yml").write_text("name: Checks\non: push\n", encoding="utf-8")
    first = guard.prepare_repository(source, tmp_path / "exports")
    second = guard.prepare_repository(source, tmp_path / "exports")
    assert first["passed"] and second["passed"] and first["repository"] != second["repository"]
    repository = Path(first["repository"])
    assert (repository / "LICENSE").read_text() == "Application license fixture\n"
    assert (repository / ".github/workflows/ci.yml").is_file()
    manifest = json.loads(Path(first["manifest"]).read_text())
    assert manifest["license_file"] == "LICENSE" and manifest["version"] == "1.2.3"
    assert not (repository / "manifest.json").exists() and not (repository / "audit.json").exists()
    with zipfile.ZipFile(first["archive"]) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {"ManifoldDesignStudio/" + row["path"] for row in manifest["files"]}
    audits = json.loads(Path(first["audit"]).read_text())
    assert audits["passed"] and audits["archive"]["symbols"]["symbol_count"] == 16
    assert str(tmp_path) not in Path(first["audit"]).read_text()


def test_only_explicit_source_inputs_ship_and_private_caches_are_skipped(source, tmp_path):
    for name in (".env", "customer.manifold.json", "vendor.exe"):
        (source / name).write_text("private root material", encoding="utf-8")
    for directory in ("analysis", "verification", "user-libraries", ".venv", "portable-0.1", "tests/__pycache__"):
        folder = source / directory
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "private.bin").write_bytes(b"private payload")
    report = guard.prepare_repository(source, tmp_path / "exports")
    manifest = json.loads(Path(report["manifest"]).read_text())
    paths = {row["path"] for row in manifest["files"]}
    assert not any("private" in name or name.endswith((".bin", ".env", ".exe")) for name in paths)
    assert report["license_status"] == "no application license selected"


@pytest.mark.parametrize("kind,payload", [
    ("GitHub token", "gh" + "p_" + "A" * 36),
    ("OpenAI project key", "sk-" + "proj-" + "b" * 90),
    ("private key", "-----BEGIN " + "RSA PRIVATE KEY-----"),
    ("absolute user path", "C:" + "/Users/" + "PrivatePerson/design.json"),
])
def test_sensitive_inputs_fail_without_echoing_the_matched_value(source, tmp_path, kind, payload):
    (source / "docs/private.md").write_text("Fixture\n" + payload, encoding="utf-8")
    with pytest.raises(guard.PreparationError) as caught:
        guard.prepare_repository(source, tmp_path / "exports")
    assert kind in str(caught.value) and "docs/private.md:2" in str(caught.value)
    assert payload not in str(caught.value)
    assert not (tmp_path / "exports").exists()


def test_short_synthetic_transport_keys_are_not_mistaken_for_live_credentials(source):
    (source / "docs/fixture.md").write_text('api_key = "sk-test-local-fixture"\n', encoding="utf-8")
    assert guard.scan_source(source)["file_count"] > 10


def test_unexpected_cad_and_disguised_binary_cannot_enter_source(source):
    (source / "docs/private.step").write_text("unapproved geometry", encoding="utf-8")
    with pytest.raises(guard.PreparationError, match="Unexpected public source file type"):
        guard.scan_source(source)
    (source / "docs/private.step").unlink()
    (source / "docs/disguised.md").write_bytes(b"MZ\x00private")
    with pytest.raises(guard.PreparationError, match="Unexpected binary payload"):
        guard.scan_source(source)


def test_exact_original_exchange_examples_are_preserved_but_new_models_are_rejected(source, tmp_path):
    (source / "examples").mkdir()
    for name in ("cross-passage.step", "library-cavity.stl"):
        shutil.copy2(ROOT / "examples" / name, source / "examples" / name)
    report = guard.prepare_repository(source, tmp_path / "exports")
    for name in ("cross-passage.step", "library-cavity.stl"):
        assert (Path(report["repository"]) / "examples" / name).read_bytes() == (ROOT / "examples" / name).read_bytes()
    (source / "examples/download.step").write_text("foreign model", encoding="utf-8")
    with pytest.raises(guard.PreparationError, match="approved original examples"):
        guard.scan_source(source)


@pytest.mark.parametrize('name', ['cross-passage.step', 'library-cavity.stl'])
def test_approved_example_filename_cannot_disguise_an_executable(source, name):
    (source / 'examples').mkdir()
    data = b'MZ\x00renamed executable'
    if name.endswith('.stl'):
        # Retain a valid facet count/length so structure checks alone cannot
        # make a disguised executable header look like an approved STL.
        data = b'MZ' + (ROOT / 'examples' / name).read_bytes()[2:]
    (source / 'examples' / name).write_bytes(data)
    with pytest.raises(guard.PreparationError):
        guard.scan_source(source)


@pytest.mark.parametrize('name', ['cross-passage.step', 'library-cavity.stl'])
def test_approved_exchange_example_cannot_leak_a_private_path(source, name):
    (source / 'examples').mkdir()
    payload = 'C:' + '/Users/' + 'PrivatePerson/design.step'
    original = (ROOT / 'examples' / name).read_bytes()
    if name.endswith('.step'):
        data = original.replace(b'Open CASCADE Shape Model', payload.encode())
    else:
        data = payload.encode().ljust(80, b'\x00') + original[80:]
    (source / 'examples' / name).write_bytes(data)
    with pytest.raises(guard.PreparationError, match='absolute user path') as caught:
        guard.scan_source(source)
    assert payload not in str(caught.value)


def test_malformed_stl_record_count_is_rejected(source):
    (source / 'examples').mkdir()
    data = (ROOT / 'examples/library-cavity.stl').read_bytes()
    (source / 'examples/library-cavity.stl').write_bytes(data[:-1])
    with pytest.raises(guard.PreparationError, match='Invalid original STL'):
        guard.scan_source(source)


def test_valid_ascii_stl_is_checked_as_an_exchange_example(source):
    (source / 'examples').mkdir()
    text = ('solid original\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\n'
            'vertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid original\n')
    (source / 'examples/library-cavity.stl').write_text(text, encoding='utf-8')
    assert any(row['path']=='examples/library-cavity.stl' for row in guard.scan_source(source)['files'])


def test_size_limit_fails_before_copying(source, tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "MAX_FILE_BYTES", 50)
    with pytest.raises(guard.PreparationError, match="100 MB limit"):
        guard.prepare_repository(source, tmp_path / "exports")
    assert not (tmp_path / "exports").exists()


def test_output_cannot_reenter_selected_source_roots(source):
    with pytest.raises(guard.PreparationError, match="inside a public source"):
        guard.prepare_repository(source, source / "docs/exports")
    assert not (source / "docs/exports").exists()


def test_symlink_cannot_exfiltrate_external_file(source, tmp_path):
    outside = tmp_path / "private.txt"
    outside.write_text("private content", encoding="utf-8")
    try:
        (source / "docs/linked.txt").symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"Symbolic-link creation unavailable: {exc}")
    with pytest.raises(guard.PreparationError, match="Links cannot enter"):
        guard.scan_source(source)
    assert outside.read_text() == "private content"


def test_failed_provenance_audit_never_leaves_an_uploadable_partial_export(source, tmp_path):
    folder = source / "manifold_studio/symbols"
    document = json.loads((folder / "symbols.json").read_text())
    document["entries"][0]["authorship"] = "vendor"
    (folder / "symbols.json").write_text(json.dumps(document), encoding="utf-8")
    output = tmp_path / "exports"
    with pytest.raises(ValueError, match="original"):
        guard.prepare_repository(source, output)
    assert list(output.iterdir()) == []


def test_deep_upstream_notices_survive_the_actual_copy_depth(source, tmp_path):
    relative = Path('THIRD_PARTY_LICENSES/PySide6_Essentials/pyside6_essentials-6.12.0.dist-info/licenses/LicenseRef-Qt-Commercial.txt')
    path = source / relative
    path.parent.mkdir(parents=True)
    path.write_text('Original upstream notice fixture\n', encoding='utf-8')
    report = guard.prepare_repository(source, tmp_path / 'exports')
    assert (Path(report['repository']) / relative).read_text() == path.read_text()
    with zipfile.ZipFile(report['archive']) as archive:
        assert archive.read('ManifoldDesignStudio/' + relative.as_posix()) == path.read_bytes()


def screenshot_png(metadata=b""):
    def chunk(kind, payload):
        data = kind + payload
        return struct.pack(">I", len(payload)) + data + struct.pack(">I", zlib.crc32(data))
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + (chunk(b"tEXt", b"Comment\x00" + metadata) if metadata else b"")
            + chunk(b"IDAT", zlib.compress(b"\x00\x20\x40\x60")) + chunk(b"IEND", b""))


def screenshot_jpeg(metadata=b""):
    # Independently generated 1x1 RGB fixture, not a captured user design.
    data = base64.b64decode(
        "/9j/4AAQSkZJRgABAQEAZABkAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcp"
        "LDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
        "MjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
        "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6"
        "Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
        "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5"
        "OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPE"
        "xcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDzmiiivTPOP//Z")
    if metadata:
        data = data[:2] + b"\xff\xfe" + struct.pack(">H", len(metadata) + 2) + metadata + data[2:]
    return data


def test_reviewed_readme_screenshots_survive_source_export_and_zip(source, tmp_path):
    images = {name: screenshot_jpeg() if name.endswith(".jpg") else screenshot_png()
              for name in guard.APPROVED_SCREENSHOTS}
    for name in guard.APPROVED_SCREENSHOTS:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(images[name])
    report = guard.prepare_repository(source, tmp_path / "exports")
    manifest = json.loads(Path(report["manifest"]).read_text())
    assert guard.APPROVED_SCREENSHOTS <= {row["path"] for row in manifest["files"]}
    with zipfile.ZipFile(report["archive"]) as archive:
        for name in guard.APPROVED_SCREENSHOTS:
            assert (Path(report["repository"]) / name).read_bytes() == images[name]
            assert archive.read("ManifoldDesignStudio/" + name) == images[name]


@pytest.mark.parametrize("name", ["docs/images/customer.png", "docs/circuit-editor.png",
                                  "docs/images/nested/manifold-3d.png", "docs/images/manifold-3d.jpg",
                                  "docs/images/manifold-section.png", "docs/images/customer.jpg"])
def test_other_documentation_images_remain_excluded(source, name):
    path = source / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(screenshot_png())
    with pytest.raises(guard.PreparationError, match="Unexpected public source file type"):
        guard.scan_source(source)


@pytest.mark.parametrize("data", [b"MZ\x00disguised executable", screenshot_png()[:-1],
                                  screenshot_png() + b"private appended payload",
                                  screenshot_png().replace(b"IDAT", b"IDAZ")])
def test_approved_screenshot_names_still_require_complete_pngs(source, data):
    path = source / "docs/images/manifold-3d.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    with pytest.raises(guard.PreparationError, match="Invalid documentation screenshot"):
        guard.scan_source(source)


@pytest.mark.parametrize("data", [b"MZ\x00disguised executable", screenshot_png(), screenshot_jpeg()[:-1],
                                  screenshot_jpeg() + b"private appended payload",
                                  b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xff\xd9"])
def test_section_screenshot_requires_a_jpeg_with_frame_and_scan(source, data):
    path = source / "docs/images/manifold-section.jpg"
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    with pytest.raises(guard.PreparationError, match="Invalid documentation screenshot"):
        guard.scan_source(source)


@pytest.mark.parametrize("name,encoder", [("docs/images/circuit-editor.png", screenshot_png),
                                         ("docs/images/manifold-section.jpg", screenshot_jpeg)])
def test_screenshot_metadata_cannot_leak_a_private_path(source, name, encoder):
    payload = "C:" + "/Users/" + "PrivatePerson/design.json"
    path = source / name
    path.parent.mkdir(parents=True)
    path.write_bytes(encoder(payload.encode()))
    with pytest.raises(guard.PreparationError, match="absolute user path") as caught:
        guard.scan_source(source)
    assert payload not in str(caught.value)
