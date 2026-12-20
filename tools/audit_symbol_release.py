"""Validate original hydraulic DXF starter assets in release trees and ZIPs.

This is a packaging and provenance regression gate, not a certification of
symbol standards or a legal determination about arbitrary drawing authorship.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
import tempfile
from urllib.parse import urlsplit
import zipfile


class AuditError(ValueError):
    """Invalid, incomplete, or inappropriate shipped symbol assets."""


SymbolAuditError = AuditError
MAX_MANIFEST_BYTES = 2_000_000
MAX_DXF_BYTES = 8_000_000
MAX_SYMBOL_TOTAL_BYTES = 40_000_000
MANUFACTURER_DOMAINS = frozenset({
    "hydraforce.com", "parker.com", "boschrexroth.com", "sunhydraulics.com",
    "festo.com", "eaton.com", "danfoss.com", "hydac.com", "hawe.com",
    "atos.com", "bucherhydraulics.com", "argo-hytos.com", "moog.com",
    "walvoil.com", "stauff.com",
})
PRIVATE_ROOTS = frozenset({
    ".venv", ".pytest_cache", "__pycache__", "build", "dist", "release",
    "verification", "user-libraries", "wheelhouse", ".git",
})


def _private_root(name):
    folded = name.casefold()
    return folded in PRIVATE_ROOTS or folded == "portable" or folded.startswith("portable-")


def _safe_path(name):
    if not isinstance(name, str) or not name or "\0" in name:
        raise AuditError("A release path must be nonempty text without a NUL character.")
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts)
            or normalized.startswith("/")):
        raise AuditError(f"Unsafe release path: {name}")
    return path


def _drawing_name(value):
    if not isinstance(value, str) or "\\" in value:
        raise AuditError("Shipped symbol drawings require portable relative DXF paths.")
    path = _safe_path(value)
    if (path.suffix.casefold() != ".dxf" or str(path) != value or len(value) > 240):
        raise AuditError(f"Invalid relative symbol DXF path: {value}")
    return path.as_posix()


def _asset_location(path):
    parts = path.parts
    folded = tuple(part.casefold() for part in parts)
    for index in range(len(parts) - 1):
        if folded[index:index + 2] == ("manifold_studio", "symbols"):
            relative = PurePosixPath(*parts[index + 2:])
            return PurePosixPath(*parts[:index + 2]).as_posix(), relative.as_posix()
    return None


def _json(data, name):
    def constant(value):
        raise AuditError(f"Non-finite JSON value in {name}: {value}")
    try:
        return json.loads(data.decode("utf-8-sig"), parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise AuditError(f"Invalid symbol metadata {name}: {exc}") from exc


def _reference_domain(source):
    if not isinstance(source, dict):
        raise AuditError("A shipped symbol reference must be an object.")
    value = source.get("url")
    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        raise AuditError("A shipped symbol reference requires an HTTPS manufacturer URL.")
    try:
        parts = urlsplit(value)
        host = (parts.hostname or "").casefold()
        if (parts.scheme != "https" or not host or parts.username is not None
                or parts.password is not None or parts.port not in (None, 443)
                or parts.fragment):
            raise ValueError("untrusted URL components")
    except ValueError as exc:
        raise AuditError(f"Invalid manufacturer reference URL: {value}") from exc
    for domain in MANUFACTURER_DOMAINS:
        if host == domain or host.endswith("." + domain):
            return domain
    raise AuditError(f"Reference URL is not an approved manufacturer source: {value}")


def _read(record):
    name, size, read, _ = record
    data = read()
    if len(data) != size:
        raise AuditError(f"Symbol asset changed during release audit: {name}")
    return data


def _audit(records, source):
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import ezdxf
    from manifold_studio.symbol_library import SymbolError, SymbolLibrary

    libraries, examined = {}, 0
    for record in records:
        examined += 1
        name, size, _, symlink = record
        path = _safe_path(name)
        location = _asset_location(path)
        if location is None:
            continue
        directory, relative = location
        if symlink:
            raise AuditError(f"A shipped symbol asset cannot be a symbolic link: {name}")
        key = relative.casefold()
        assets = libraries.setdefault(directory, {})
        if key in assets:
            raise AuditError(f"Duplicate or case-ambiguous symbol asset: {name}")
        if not relative or relative == ".":
            raise AuditError(f"Invalid symbol asset path: {name}")
        assets[key] = record
    if not libraries:
        raise AuditError("No manifold_studio/symbols starter library was included.")
    total_bytes = sum(record[1] for assets in libraries.values() for record in assets.values())
    if total_bytes > MAX_SYMBOL_TOTAL_BYTES:
        raise AuditError("Shipped symbol assets exceed the release size limit.")
    results, hashes, domains = [], [], set()
    for directory, assets in sorted(libraries.items()):
        if "symbols.json" not in assets:
            raise AuditError(f"Symbol manifest is missing from {directory}.")
        manifest_record = assets["symbols.json"]
        if manifest_record[1] > MAX_MANIFEST_BYTES:
            raise AuditError("The shipped symbol manifest exceeds 2 MB.")
        manifest_data = _read(manifest_record)
        document = _json(manifest_data, manifest_record[0])
        if not isinstance(document, dict) or not isinstance(document.get("entries"), list) or not document["entries"]:
            raise AuditError("A shipped symbol library requires at least one symbol entry.")
        references, ids = {}, set()
        for entry in document["entries"]:
            if not isinstance(entry, dict):
                raise AuditError("A shipped symbol entry must be an object.")
            identifier = entry.get("id")
            if not isinstance(identifier, str) or identifier.casefold() in ids:
                raise AuditError("Shipped symbol IDs must be unique.")
            ids.add(identifier.casefold())
            if entry.get("authorship") != "original":
                raise AuditError(f"Only original authored symbols may be bundled: {identifier}")
            sources = entry.get("sources")
            if not isinstance(sources, list) or not sources:
                raise AuditError(f"A shipped symbol requires manufacturer reference provenance: {identifier}")
            domains.update(_reference_domain(item) for item in sources)
            relative = _drawing_name(entry.get("dxf"))
            if relative.casefold() not in assets:
                raise AuditError(f"Referenced symbol DXF is missing: {relative}")
            references.setdefault(relative.casefold(), []).append(entry)
        for relative, record in assets.items():
            suffix = PurePosixPath(relative).suffix.casefold()
            if suffix == ".dxf" and relative not in references:
                raise AuditError(f"Unreferenced symbol DXF would be bundled: {record[0]}")
            if relative != "symbols.json" and suffix not in (".dxf", ".md", ".txt"):
                raise AuditError(f"Unexpected bundled symbol asset: {record[0]}")
        # Materialize only validated symbol assets. Never use ZipFile.extract or
        # extractall: archive-controlled paths cannot choose a filesystem target.
        with tempfile.TemporaryDirectory(prefix="manifold-symbol-audit-") as temporary:
            target = Path(temporary)
            (target / "symbols.json").write_bytes(manifest_data)
            for relative, entries in references.items():
                record = assets[relative]
                if record[1] > MAX_DXF_BYTES:
                    raise AuditError(f"Shipped DXF exceeds 8 MB: {record[0]}")
                drawing = target.joinpath(*PurePosixPath(entries[0]["dxf"]).parts)
                drawing.parent.mkdir(parents=True, exist_ok=True)
                drawing.write_bytes(_read(record))
            try:
                library = SymbolLibrary(target / "symbols.json")
                filled_count = 0
                for entry in library.entries:
                    drawing = library.directory / entry["dxf"]
                    dxf = ezdxf.readfile(drawing)
                    if dxf.units != ezdxf.units.MM:
                        raise AuditError(f"Shipped symbol DXF must declare millimetres: {entry['dxf']}")
                    if dxf.audit().has_errors:
                        raise AuditError(f"Invalid DXF drawing structure: {entry['dxf']}")
                    geometry = library.geometry(entry["id"])
                    filled = any(primitive.get("fill") for primitive in geometry)
                    filled_count += int(filled)
                    if entry["id"] in ("basic:pump-fixed", "basic:motor-fixed") and not filled:
                        raise AuditError(f"Hydraulic pump/motor symbol lost its filled liquid triangle: {entry['id']}")
            except (SymbolError, OSError, ValueError, TypeError, ezdxf.DXFError) as exc:
                if isinstance(exc, AuditError):
                    raise
                raise AuditError(f"Invalid shipped symbol library: {exc}") from exc
            results.append({"path": directory, "symbol_count": len(library.entries),
                            "dxf_count": len(references), "filled_symbol_count": filled_count})
        for relative, record in sorted(assets.items()):
            if relative in references or relative == "symbols.json":
                data = _read(record)
                hashes.append({"path": record[0], "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    count = sum(item["symbol_count"] for item in results)
    return {"passed": True, "source": source, "count": count, "symbol_count": count,
            "dxf_count": sum(item["dxf_count"] for item in results), "library_count": len(results),
            "filled_symbol_count": sum(item["filled_symbol_count"] for item in results),
            "reference_domains": sorted(domains), "files_examined": examined,
            "libraries": results, "assets": hashes,
            "scope": "Original shipped hydraulic DXF symbol assets and manufacturer-reference provenance"}


def audit_directory(path):
    root = Path(path).resolve()
    if not root.is_dir():
        raise AuditError(f"Release directory does not exist: {root}")
    def files():
        for directory, directories, filenames in os.walk(root, followlinks=False):
            here = Path(directory)
            if here == root:
                directories[:] = [name for name in directories if not _private_root(name)]
            directories[:] = [name for name in directories if name != "__pycache__"]
            for filename in sorted(filenames):
                file = here / filename
                yield file.relative_to(root).as_posix(), file.lstat().st_size, file.read_bytes, file.is_symlink()
    return _audit(files(), str(root))


def audit_archive(path):
    path = Path(path).resolve()
    try:
        with zipfile.ZipFile(path) as archive:
            records, seen = [], set()
            for info in archive.infolist():
                pure = _safe_path(info.filename)
                key = pure.as_posix().casefold().rstrip("/")
                if key in seen:
                    raise AuditError(f"Duplicate archive path: {info.filename}")
                seen.add(key)
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise AuditError(f"Archive cannot contain symbolic links: {info.filename}")
                if "user-libraries" in (part.casefold() for part in pure.parts):
                    raise AuditError(f"Private user symbols cannot be bundled: {info.filename}")
                if not info.is_dir():
                    records.append((pure.as_posix(), info.file_size, lambda item=info: archive.read(item), False))
            return _audit(records, str(path))
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise AuditError(f"Cannot read symbol release archive: {exc}") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = audit_directory(args.path) if args.path.is_dir() else audit_archive(args.path)
    except AuditError as exc:
        parser.exit(1, f"Symbol release audit failed: {exc}\n")
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
