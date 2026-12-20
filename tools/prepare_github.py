"""Create a small, audited source tree for GitHub without publishing anything.

Only the explicit public inputs below can enter an export. Build products,
private downloads, local verification output, and the parent research workspace
are never copied. The report and content manifest stay outside the public tree.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))
from audit_library_release import audit_archive as audit_library_archive, audit_directory as audit_library_directory
from audit_symbol_release import audit_archive as audit_symbol_archive, audit_directory as audit_symbol_directory


class PreparationError(ValueError):
    """An input is unsuitable for the proposed public source export."""


PUBLIC_DIRECTORIES = ("manifold_studio", "tests", "tools", "examples", "docs", "THIRD_PARTY_LICENSES", ".github")
REQUIRED_FILES = ("README.md", "THIRD-PARTY.md", "VERIFICATION.md", "requirements.txt", "requirements-dev.txt",
                  "requirements-lock.txt", "run_studio.py", "run.ps1", "build.ps1", ".gitignore")
OPTIONAL_FILES = ("LICENSE", "LICENSE.md", "COPYING", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md",
                  ".gitattributes", ".editorconfig", "pyproject.toml")
PRIVATE_NAMES = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                           "build", "dist", "release", "verification", "user-libraries", "wheelhouse", "analysis"})
TEXT_SUFFIXES = frozenset({".py", ".json", ".md", ".txt", ".ps1", ".yml", ".yaml", ".svg", ".toml", ".csv"})
APPROVED_EXAMPLES = frozenset({"circuit-demo.manifold.json", "cross-passage.manifold.json", "cross-passage.step",
                               "library-cavity.manifold.json", "library-cavity.step", "library-cavity.stl",
                               "library-cavity-schedule.csv"})
APPROVED_SCREENSHOTS = frozenset({"docs/images/manifold-3d.png", "docs/images/manifold-section.jpg",
                                  "docs/images/circuit-editor.png"})
MAX_FILE_BYTES = 100_000_000
MAX_TOTAL_BYTES = 250_000_000
# These identify recognizable long token formats rather than generic variable
# names or the short, synthetic credentials used by transport regression tests.
SENSITIVE_PATTERNS = (
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{70,255})\b")),
    ("OpenAI project key", re.compile(r"\bsk-proj-[A-Za-z0-9_-]{80,}\b")),
    ("AWS access identifier", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
    ("absolute user path", re.compile(r"(?:[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s'\"<>]+|/(?:Users|home)/[^/\s'\"<>]+)")),
)


def _private(name: str) -> bool:
    name = name.casefold()
    return name in PRIVATE_NAMES or name.startswith("portable") or name.endswith((".pyc", ".pyo"))


def _local(path: Path, root: Path) -> None:
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise PreparationError(f"Links cannot enter a public export: {path.relative_to(root).as_posix()}")
    if not path.resolve().is_relative_to(root):
        raise PreparationError(f"A source path escapes the repository: {path.relative_to(root).as_posix()}")


def _files(root: Path):
    """Walk only allowlisted roots, rejecting links before descending."""
    def walk(folder):
        _local(folder, root)
        for path in sorted(folder.iterdir(), key=lambda item: item.name.casefold()):
            if _private(path.name):
                continue
            _local(path, root)
            if path.is_dir():
                yield from walk(path)
            elif path.is_file():
                yield path
            else:
                raise PreparationError(f"Unsupported source entry: {path.relative_to(root).as_posix()}")
    for filename in REQUIRED_FILES:
        path = root / filename
        if not path.is_file():
            raise PreparationError(f"Required public source file is missing: {filename}")
        _local(path, root)
        yield path
    for filename in OPTIONAL_FILES:
        path = root / filename
        if path.exists() or path.is_symlink():
            _local(path, root)
            if not path.is_file():
                raise PreparationError(f"Expected a source file: {filename}")
            yield path
    for name in PUBLIC_DIRECTORIES:
        directory = root / name
        if directory.exists() or directory.is_symlink():
            if not directory.is_dir():
                raise PreparationError(f"Expected a source directory: {name}")
            yield from walk(directory)


def _check_sensitive(relative: Path, text: str) -> None:
    for kind, pattern in SENSITIVE_PATTERNS:
        match = pattern.search(text)
        if match:
            line = text.count("\n", 0, match.start()) + 1
            # Never put a token or private path's matched contents in a report.
            raise PreparationError(f"Potential {kind} in {relative.as_posix()}:{line}; remove or replace it before exporting.")


def _jpeg_screenshot(relative: Path, data: bytes) -> None:
    """Check the JPEG header/scan structure while preserving the original capture."""
    try:
        if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
            raise ValueError("missing JPEG markers")
        offset, found_frame = 2, False
        while offset + 4 < len(data) - 2:
            marker, length = data[offset + 1], struct.unpack_from(">H", data, offset + 2)[0]
            end = offset + 2 + length
            if data[offset] != 0xff or marker in {0, 1, 0xff, *range(0xd0, 0xda)} or length < 2 or end > len(data) - 2:
                raise ValueError("invalid JPEG segment")
            if marker in {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}:
                if length < 8 or not all(struct.unpack_from(">HH", data, offset + 5)):
                    raise ValueError("invalid JPEG frame")
                found_frame = True
            elif marker == 0xda:
                if not found_frame or end >= len(data) - 2:
                    raise ValueError("missing JPEG image data")
                _check_sensitive(relative, data.decode("latin1"))
                return
            offset = end
        raise ValueError("incomplete JPEG")
    except (ValueError, struct.error) as exc:
        if isinstance(exc, PreparationError):
            raise
        raise PreparationError(f"Invalid documentation screenshot: {relative.as_posix()}") from exc


def _screenshot(relative: Path, data: bytes) -> None:
    """Check reviewed captures without admitting arbitrary documentation binaries."""
    if relative.suffix == ".jpg":
        _jpeg_screenshot(relative, data)
        return
    try:
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("missing PNG signature")
        offset, found_pixels = 8, False
        while offset + 12 <= len(data):
            length, kind = struct.unpack_from(">I4s", data, offset)
            end = offset + 12 + length
            if end > len(data):
                raise ValueError("truncated PNG chunk")
            chunk = data[offset + 4:end - 4]
            if zlib.crc32(chunk) != struct.unpack_from(">I", data, end - 4)[0]:
                raise ValueError("invalid PNG checksum")
            if offset == 8 and kind != b"IHDR":
                raise ValueError("missing PNG header")
            if kind == b"IHDR":
                if offset != 8 or length != 13 or not all(struct.unpack_from(">II", data, offset + 8)):
                    raise ValueError("invalid PNG header")
            elif kind == b"IDAT":
                found_pixels = True
            elif kind == b"IEND":
                if length or not found_pixels or end != len(data):
                    raise ValueError("invalid PNG ending")
                _check_sensitive(relative, data.decode("latin1"))
                return
            offset = end
        raise ValueError("incomplete PNG")
    except (ValueError, struct.error) as exc:
        if isinstance(exc, PreparationError):
            raise
        raise PreparationError(f"Invalid documentation screenshot: {relative.as_posix()}") from exc


def _stl(relative: Path, data: bytes) -> None:
    if data.startswith((b"MZ", b"\x7fELF", b"PK\x03\x04", b"%PDF-")):
        raise PreparationError(f"Unexpected binary payload: {relative.as_posix()}")
    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if count > 0 and len(data) == 84 + 50 * count:
            if any(not math.isfinite(value) for values in struct.iter_unpack("<12fH", data[84:]) for value in values[:12]):
                raise PreparationError(f"Non-finite original STL example: {relative.as_posix()}")
            _check_sensitive(relative, data.decode("latin1"))
            return
    try:
        text = data.decode("utf-8-sig")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines or not re.fullmatch(r"solid(?:\s.*)?", lines[0]) or not re.fullmatch(r"endsolid(?:\s.*)?", lines[-1]):
            raise ValueError("missing STL solid markers")
        facets = lines[1:-1]
        if not facets or len(facets) % 7:
            raise ValueError("incomplete STL facets")
        for index in range(0, len(facets), 7):
            block = facets[index:index+7]
            normal = block[0].split()
            if normal[:2] != ["facet", "normal"] or len(normal) != 5 or block[1] != "outer loop" or block[5:] != ["endloop", "endfacet"]:
                raise ValueError("invalid STL facet")
            numbers = [float(value) for value in normal[2:]]
            for line in block[2:5]:
                vertex = line.split()
                if len(vertex) != 4 or vertex[0] != "vertex":
                    raise ValueError("invalid STL vertex")
                numbers.extend(float(value) for value in vertex[1:])
            if not all(math.isfinite(value) for value in numbers):
                raise ValueError("non-finite STL coordinates")
    except (UnicodeError, ValueError) as exc:
        raise PreparationError(f"Invalid original STL example: {relative.as_posix()}") from exc
    _check_sensitive(relative, text)


def _check_content(relative: Path, data: bytes) -> None:
    parts = relative.parts
    suffix = relative.suffix.casefold()
    if parts[0] == "examples":
        if len(parts) != 2 or relative.name not in APPROVED_EXAMPLES:
            raise PreparationError(f"Only approved original examples can ship: {relative.as_posix()}")
        if suffix == ".stl":
            _stl(relative, data)
            return
        if suffix == ".step" and not (data.lstrip().startswith(b"ISO-10303-21;") and data.rstrip().endswith(b"END-ISO-10303-21;")):
            raise PreparationError(f"Invalid original STEP example: {relative.as_posix()}")
    elif parts[:2] == ("manifold_studio", "assets") and len(parts) == 3 and suffix in {".png", ".ico"}:
        if not (data.startswith(b"\x89PNG\r\n\x1a\n") if suffix == ".png" else data.startswith(b"\x00\x00\x01\x00")):
            raise PreparationError(f"Invalid application image: {relative.as_posix()}")
        _check_sensitive(relative, data.decode("latin1"))
        return
    elif relative.as_posix() in APPROVED_SCREENSHOTS:
        _screenshot(relative, data)
        return
    elif parts[:2] == ("manifold_studio", "symbols") and suffix == ".dxf":
        pass  # The DXF provenance/structure gate runs on the copied tree and ZIP.
    elif parts[0] != "THIRD_PARTY_LICENSES" and len(parts) > 1 and suffix not in TEXT_SUFFIXES:
        raise PreparationError(f"Unexpected public source file type: {relative.as_posix()}")
    if b"\x00" in data or data.startswith((b"MZ", b"\x7fELF", b"PK\x03\x04", b"%PDF-")):
        raise PreparationError(f"Unexpected binary payload: {relative.as_posix()}")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise PreparationError(f"Non-UTF-8 public text: {relative.as_posix()}") from exc
    _check_sensitive(relative, text)


def scan_source(source_root: str | Path) -> dict:
    """Validate selected inputs and return portable hashes without file contents."""
    supplied_root = Path(source_root)
    if supplied_root.is_symlink() or (hasattr(supplied_root, "is_junction") and supplied_root.is_junction()):
        raise PreparationError("The source root must be a real directory, not a link.")
    root = supplied_root.resolve()
    if not root.is_dir():
        raise PreparationError("The source root does not exist.")
    records, seen, total = [], set(), 0
    for path in _files(root):
        relative = path.relative_to(root)
        name = relative.as_posix()
        if name.casefold() in seen:
            raise PreparationError(f"Case-ambiguous source path: {name}")
        seen.add(name.casefold())
        size = path.stat().st_size
        if size >= MAX_FILE_BYTES:
            raise PreparationError(f"A source file reaches GitHub's 100 MB limit: {name}")
        total += size
        if total > MAX_TOTAL_BYTES:
            raise PreparationError("The proposed source tree exceeds the 250 MB preparation limit.")
        data = path.read_bytes()
        if len(data) != size:
            raise PreparationError(f"A source file changed during preparation: {name}")
        _check_content(relative, data)
        records.append({"path": name, "bytes": size, "sha256": hashlib.sha256(data).hexdigest()})
    return {"files": records, "file_count": len(records), "total_bytes": total,
            "license_file": next((name for name in ("LICENSE", "LICENSE.md", "COPYING") if (root/name).is_file()), None)}


def _version(root: Path) -> str:
    try:
        tree = ast.parse((root / "manifold_studio/__init__.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets):
                value = ast.literal_eval(node.value)
                if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}(?:[a-zA-Z0-9.-]*)?", value):
                    return value
    except (OSError, SyntaxError, ValueError) as exc:
        raise PreparationError("Cannot read the source version.") from exc
    raise PreparationError("A portable application version is required.")


def collect_source_files(source_root: str | Path) -> list[Path]:
    """Return validated source Paths for other release tools to reuse."""
    root = Path(source_root).resolve()
    return [root / row["path"] for row in scan_source(source_root)["files"]]


def prepare_repository(source_root: str | Path, output_dir: str | Path | None = None) -> dict:
    """Create one fresh export container with repository, ZIP, and audit records."""
    root = Path(source_root).resolve()
    manifest = scan_source(source_root)
    version = _version(root)
    parent = Path(output_dir).resolve() if output_dir is not None else root / "release/github"
    if any(parent.is_relative_to(root/name) for name in PUBLIC_DIRECTORIES):
        raise PreparationError("Export output cannot be inside a public source directory.")
    parent.mkdir(parents=True, exist_ok=True)
    archive_stem = f"ManifoldDesignStudio-{version}-github"
    # Keep the physical copy shallow for ordinary Windows MAX_PATH settings.
    # The ZIP retains the descriptive application folder name for extraction.
    container_stem = f"source-{version}"
    destination = parent / container_stem
    number = 2
    while destination.exists() or destination.is_symlink():
        destination = parent / f"{container_stem}-{number}"
        number += 1
    if sys.platform == 'win32':
        for base in (destination / 'repo', parent / '.gh-xxxxxxxx' / 'repo'):
            for row in manifest['files']:
                candidate = base / row['path']
                if len(str(candidate)) >= 260 or len(str(candidate.parent)) >= 248:
                    raise PreparationError('Choose a shorter output directory for ordinary Windows path compatibility.')
    with tempfile.TemporaryDirectory(prefix=".gh-", dir=parent) as temporary:
        container = Path(temporary)
        repository = container / "repo"
        repository.mkdir(parents=True)
        for row in manifest["files"]:
            source = root / row["path"]
            _local(source, root)
            data = source.read_bytes()
            if len(data) != row["bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
                raise PreparationError(f"A source file changed before copying: {row['path']}")
            target = repository / row["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        directory_audits = {"library": audit_library_directory(repository), "symbols": audit_symbol_directory(repository)}
        archive = container / f"{archive_stem}-source.zip"
        with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
            for row in manifest["files"]:
                packed.write(repository / row["path"], "ManifoldDesignStudio/" + row["path"])
        archive_audits = {"library": audit_library_archive(archive), "symbols": audit_symbol_archive(archive)}
        with zipfile.ZipFile(archive) as packed:
            bad = packed.testzip()
            if bad is not None:
                raise PreparationError(f"Archive integrity check failed: {bad}")
        archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
        manifest.update({"version": version, "archive": archive.name, "archive_sha256": archive_hash})
        (container / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        # Audit paths are temporary implementation details, not portable inputs.
        for reports in (directory_audits, archive_audits):
            for report in reports.values():
                report["source"] = "repository" if reports is directory_audits else archive.name
        audits = {"passed": True, "directory": directory_audits, "archive": archive_audits,
                  "content_scan": "Explicit source allowlist, content types, private paths, recognizable tokens, links, and file sizes",
                  "license_status": "license file included" if manifest["license_file"] else "no application license selected"}
        (container / "audit.json").write_text(json.dumps(audits, indent=2) + "\n", encoding="utf-8")
        # A complete audited container appears only after every check passes.
        if destination.exists() or destination.is_symlink():
            raise PreparationError("Another export claimed the selected output name; run again.")
        container.rename(destination)
    return {"passed": True, "repository": str(destination / "repo"),
            "archive": str(destination / archive.name), "manifest": str(destination / "manifest.json"),
            "audit": str(destination / "audit.json"), "file_count": manifest["file_count"],
            "total_bytes": manifest["total_bytes"], "archive_sha256": archive_hash,
            "license_status": audits["license_status"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, help="Parent for a fresh export container; existing exports are never overwritten.")
    parser.add_argument("--check", action="store_true", help="Scan the selected source inputs without creating an export.")
    args = parser.parse_args()
    try:
        if args.check:
            manifest = scan_source(args.source)
            report = {"passed": True, "file_count": manifest["file_count"], "total_bytes": manifest["total_bytes"],
                      "license_file": manifest["license_file"], "scope": "Allowlisted public source inputs"}
        else:
            report = prepare_repository(args.source, args.output_dir)
    except (PreparationError, OSError, ValueError) as exc:
        parser.exit(1, f"GitHub source preparation failed: {exc}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
