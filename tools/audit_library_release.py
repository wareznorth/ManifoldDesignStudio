"""Check release trees and ZIPs for independent library data and provenance.

The check covers bundled definitions and examples. It is a packaging regression
gate, not a legal certification or a claim about authorship of arbitrary code.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterable
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import zipfile


class AuditError(ValueError):
    """The proposed release contains disallowed or invalid library inputs."""


MAX_DATA_FILE_BYTES = 5_000_000
MAX_DATA_TOTAL_BYTES = 20_000_000
RETIRED_FILES = frozenset({
    "cavity_library.sqlite", "cavity_library.audit.json",
    "cavity_library.manifest.json", "cavity_library.verification.json",
    "import_cavity_library.py", "export_mdb_raw.ps1",
})
RETIRED_KEYS = frozenset({"source_database", "source_table", "source_key", "circle0dia"})
PRIVATE_ROOTS = frozenset({
    ".venv", ".pytest_cache", "__pycache__", "build", "dist", "release",
    "verification", "user-libraries", "wheelhouse", ".git",
})


def _private_root(name: str) -> bool:
    folded = name.casefold()
    return folded in PRIVATE_ROOTS or folded == "portable" or folded.startswith("portable-")


def _data_path(parts: tuple[str, ...]) -> bool:
    return any(parts[index:index + 2] == ("manifold_studio", "data")
               for index in range(len(parts) - 1))


def _json(data: bytes, name: str):
    def constant(value):
        raise AuditError(f"Non-finite JSON number in {name}: {value}")
    try:
        return json.loads(data.decode("utf-8-sig"), parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise AuditError(f"Invalid JSON in {name}: {exc}") from exc


def _check_provenance(value, name: str) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key.casefold() in RETIRED_KEYS or re.fullmatch(r"circle\d+(?:dia|depth|angle)", key.casefold()):
                raise AuditError(f"Retired catalog field {key!r} in {name}")
            _check_provenance(child, name)
    elif isinstance(value, list):
        for child in value:
            _check_provenance(child, name)


def _validate_library(document, name: str) -> dict:
    # The same independent format validator is used by the application. Import
    # lazily so this tool can be loaded without initializing a desktop app.
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from manifold_studio.library import validate_library_document
    try:
        return validate_library_document(document)
    except ValueError as exc:
        raise AuditError(f"Invalid bundled library {name}: {exc}") from exc


def _audit(records: Iterable[tuple[str, int, Callable[[], bytes]]], source: str) -> dict:
    definitions = []
    libraries = []
    examined = 0
    total_bytes = 0
    for name, size, read in records:
        examined += 1
        path = PurePosixPath(name.replace("\\", "/"))
        parts = tuple(part.casefold() for part in path.parts)
        basename = path.name.casefold()
        if "user-libraries" in parts:
            raise AuditError(f"Private user library included in release: {name}")
        if basename in RETIRED_FILES:
            raise AuditError(f"Retired catalog artifact included: {name}")
        in_data = _data_path(parts)
        in_example = "examples" in parts and path.suffix.casefold() in (".json", ".csv")
        if not (in_data or in_example):
            continue
        if in_data and path.suffix.casefold() not in (".json", ".md"):
            raise AuditError(f"Unexpected bundled library asset: {name}")
        if size > MAX_DATA_FILE_BYTES:
            raise AuditError(f"Bundled definition is too large: {name}")
        total_bytes += size
        if total_bytes > MAX_DATA_TOTAL_BYTES:
            raise AuditError("Bundled definitions/examples exceed the release size limit")
        data = read()
        if len(data) != size:
            raise AuditError(f"Definition changed during release audit: {name}")
        if path.suffix.casefold() == ".json":
            document = _json(data, name)
            try:
                _check_provenance(document, name)
            except RecursionError as exc:
                raise AuditError(f"Definition nesting is too deep: {name}") from exc
            if in_data and basename == "library.json":
                normalized = _validate_library(document, name)
                libraries.append({"path": name, "entries": len(normalized["entries"]),
                                  "format": normalized["format"], "version": normalized["version"]})
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeError as exc:
                raise AuditError(f"Non-text bundled documentation: {name}") from exc
            _check_provenance(text, name)
            if in_example and (any(key in text.casefold() for key in RETIRED_KEYS)
                               or re.search(r"circle\d+(?:dia|depth|angle)", text, re.IGNORECASE)):
                raise AuditError(f"Retired catalog field in example export: {name}")
        if in_data:
            definitions.append({"path": name, "bytes": size,
                                "sha256": hashlib.sha256(data).hexdigest()})
    if not libraries:
        raise AuditError("No independent manifold_studio/data/library.json was included")
    return {"passed": True, "source": source, "files_examined": examined,
            "library_count": len(libraries), "library_entries": sum(row["entries"] for row in libraries),
            "bundled_definition_files": definitions, "libraries": libraries,
            "scope": "Bundled library definitions, example provenance, and retired data/tooling artifacts"}


def audit_directory(path: str | Path) -> dict:
    """Audit an extracted portable folder or the public source tree.

    Development runtimes, generated builds, caches, and private user libraries
    are excluded when auditing source; they are not source-release inputs.
    """
    root = Path(path).resolve()
    if not root.is_dir():
        raise AuditError(f"Release directory does not exist: {root}")

    def files():
        for directory, directories, filenames in os.walk(root, followlinks=False):
            here = Path(directory)
            if here == root:
                directories[:] = [item for item in directories if not _private_root(item)]
            directories[:] = [item for item in directories if item != "__pycache__"]
            for filename in sorted(filenames):
                file = here / filename
                name = file.relative_to(root).as_posix()
                if file.is_symlink():
                    raise AuditError(f"Release includes a symbolic link: {name}")
                yield name, file.stat().st_size, file.read_bytes
    return _audit(files(), str(root))


def audit_archive(path: str | Path) -> dict:
    """Audit proposed ZIP contents without extracting or running any files."""
    archive_path = Path(path).resolve()
    try:
        with zipfile.ZipFile(archive_path) as archive:
            seen = set()

            def files():
                for info in archive.infolist():
                    name = info.filename.replace("\\", "/")
                    pure = PurePosixPath(name)
                    if pure.is_absolute() or ".." in pure.parts or any(":" in part for part in pure.parts):
                        raise AuditError(f"Unsafe archive path: {info.filename}")
                    key = name.casefold().rstrip("/")
                    if key in seen:
                        raise AuditError(f"Duplicate archive path: {info.filename}")
                    seen.add(key)
                    if stat.S_ISLNK(info.external_attr >> 16):
                        raise AuditError(f"Archive includes a symbolic link: {info.filename}")
                    if not info.is_dir():
                        yield name, info.file_size, lambda item=info: archive.read(item)
            return _audit(files(), str(archive_path))
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise AuditError(f"Unable to read release archive: {exc}") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, required=True, help="Public source/portable directory or release ZIP")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = audit_directory(args.path) if args.path.is_dir() else audit_archive(args.path)
    except AuditError as exc:
        parser.exit(1, f"Library release audit failed: {exc}\n")
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
