"""Original JSON cavity definitions with explicit axial geometry and provenance."""
from __future__ import annotations

from dataclasses import dataclass, field
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import urlsplit

from .model import Bore, Step, MAX_DIMENSION, MAX_STEPS

LIBRARY_FORMAT = "manifold-studio.cavity-library"
LIBRARY_VERSION = 1
DEFAULT_LIBRARY_PATH = Path(__file__).parent / "data" / "library.json"
MAX_LIBRARY_BYTES = 8_000_000
MAX_LIBRARY_ENTRIES = 10_000
MAX_ENTRY_BYTES = 128_000
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_CODE = re.compile(r"[A-Z][A-Z0-9]{0,7}-[A-Z0-9]{1,12}(?:-[A-Z0-9]{1,12}){0,2}\Z")
_DEFAULT_DATUM = {"origin": "mouth", "inward_axis": "+Z", "u_axis": "+X", "status": "defined"}


class LibraryError(ValueError):
    """A library document or requested definition is invalid."""


@dataclass
class LibraryEntry:
    id: str
    name: str
    units: str
    category: str
    manufacturer: str
    description: str = ""
    geometry: dict[str, Any] = field(default_factory=dict)
    ports: list[dict[str, Any]] = field(default_factory=list)
    datum: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(_DEFAULT_DATUM))
    sources: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class CavityProfile:
    entry: LibraryEntry
    steps_mm: list[Step]
    supported: bool
    limitations: list[str]
    warnings: list[str]
    source_rows: list[dict[str, Any]]
    max_diameter_mm: float
    total_depth_mm: float
    preview_segments_mm: list[tuple[float, float, float]]


def _text(value, label, maximum=500, *, empty=False):
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()):
        raise LibraryError(f"{label} must be {'0' if empty else '1'}–{maximum} characters.")
    return value


def _object(value, label, allowed=None):
    if not isinstance(value, dict) or any(type(key) is not str for key in value):
        raise LibraryError(f"{label} must be an object with string keys.")
    if allowed is not None and set(value) - allowed:
        raise LibraryError(f"{label} contains unknown fields: {', '.join(sorted(set(value) - allowed))}.")
    return value


def _number(value, label, *, zero=False, scale=1.0):
    if type(value) not in (int, float):
        raise LibraryError(f"{label} must be a numeric value, without expressions or unit suffixes.")
    try:
        number = float(value)
        valid = math.isfinite(number) and (0 <= number * scale <= MAX_DIMENSION if zero else 0 < number * scale <= MAX_DIMENSION)
    except (ValueError, OverflowError):
        valid = False
    if not valid:
        raise LibraryError(f"{label} must be finite and {'nonnegative' if zero else 'positive'}, at most {MAX_DIMENSION:g} mm.")
    return number


def _json_copy(value, label, maximum):
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > maximum:
            raise LibraryError(f"{label} exceeds the {maximum // 1000} KB size limit.")
        return json.loads(encoded)
    except (TypeError, ValueError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, LibraryError):
            raise
        raise LibraryError(f"{label} must contain finite JSON values.") from exc


def _https(value, label):
    value = _text(value, label, 2000)
    try:
        parts = urlsplit(value)
        valid = (parts.scheme == "https" and bool(parts.hostname) and parts.username is None
                 and parts.password is None and parts.port in (None, 443) and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise LibraryError(f"{label} must be an HTTPS URL without credentials or a fragment.")
    return value


def _validate_entry(raw, position):
    label = f"Entry {position}"
    raw = _object(raw, label, {"id", "name", "units", "category", "manufacturer", "description", "geometry", "ports", "datum", "sources", "metadata"})
    identifier = _text(raw.get("id"), f"{label} ID", 128)
    if not _ID.fullmatch(identifier):
        raise LibraryError(f"{label} ID must use letters, digits, '.', '_', ':', '/' or '-'.")
    _text(raw.get("name"), f"{label} name", 200)
    _text(raw.get("manufacturer"), f"{label} manufacturer", 200)
    _text(raw.get("category"), f"{label} category", 200)
    units = raw.get("units")
    if units not in ("mm", "inch"):
        raise LibraryError(f"{label} units must be 'mm' or 'inch'.")
    scale = 25.4 if units == "inch" else 1.0
    _text(raw.get("description", ""), f"{label} description", 4000, empty=True)
    geometry = _object(raw.get("geometry"), f"{label} geometry")
    if geometry.get("kind") == "parametric":
        _object(geometry, f"{label} geometry", {"kind", "segments"})
        segments = geometry.get("segments")
        if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_STEPS:
            raise LibraryError(f"{label} geometry needs 1–{MAX_STEPS} explicit segments.")
        total = 0.0
        for index, segment in enumerate(segments, 1):
            segment_label = f"{label}, segment {index}"
            _object(segment, segment_label, {"diameter", "length", "end_diameter"})
            _number(segment.get("diameter"), f"{segment_label} diameter", scale=scale)
            total += _number(segment.get("length"), f"{segment_label} length", scale=scale) * scale
            if "end_diameter" in segment and segment["end_diameter"] is not None:
                _number(segment["end_diameter"], f"{segment_label} end diameter", zero=True, scale=scale)
        if total > MAX_DIMENSION:
            raise LibraryError(f"{label} total depth exceeds {MAX_DIMENSION:g} mm.")
    elif geometry.get("kind") == "step_download":
        _object(geometry, f"{label} geometry", {"kind", "provider", "code", "download_url", "source_page", "storage"})
        if geometry.get("provider") != "sun-hydraulics" or geometry.get("storage") != "user-local":
            raise LibraryError(f"{label} STEP references require the Sun provider and user-local storage.")
        code = _text(geometry.get("code"), f"{label} cavity designation", 64)
        if not _CODE.fullmatch(code):
            raise LibraryError(f"{label} cavity designation is invalid.")
        url = _https(geometry.get("download_url"), f"{label} download URL")
        if url != f"https://cmsimages.sunhydraulics.com/CavityDownloads/CavityFiles/{code}.stp":
            raise LibraryError(f"{label} download URL must match its official Sun designation.")
        page = _https(geometry.get("source_page"), f"{label} source page")
        if page != f"https://www.sunhydraulics.com/cavity/{code}":
            raise LibraryError(f"{label} source page must match its Sun designation.")
    else:
        raise LibraryError(f"{label} geometry kind must be 'parametric' or 'step_download'.")
    datum = _object(raw.get("datum", _DEFAULT_DATUM), f"{label} datum", {"origin", "inward_axis", "u_axis", "status"})
    if any(datum.get(key) != _DEFAULT_DATUM[key] for key in ("origin", "inward_axis", "u_axis")):
        raise LibraryError(f"{label} datum must use mouth origin, inward +Z, and +X across the face.")
    if datum.get("status") not in ("defined", "review-required"):
        raise LibraryError(f"{label} datum status must be 'defined' or 'review-required'.")
    if geometry["kind"] == "step_download" and datum["status"] != "review-required":
        raise LibraryError(f"{label} external CAD datum must require model review.")
    ports = raw.get("ports", [])
    if not isinstance(ports, list) or len(ports) > 64:
        raise LibraryError(f"{label} ports must be an array with at most 64 entries.")
    seen_ports = set()
    for port in ports:
        _object(port, f"{label} port", {"number", "name", "kind", "start", "end", "reference", "verified", "source_id"})
        number = port.get("number")
        if type(number) is not int or not 1 <= number <= 64 or number in seen_ports:
            raise LibraryError(f"{label} port numbers must be unique integers from 1 to 64.")
        seen_ports.add(number)
        _text(port.get("name", str(number)), f"{label} port name", 200)
        if port.get("kind") not in ("side", "bottom") or port.get("reference") != "mouth":
            raise LibraryError(f"{label} ports require a side/bottom kind and mouth depth reference.")
        start = _number(port.get("start"), f"{label} port start", zero=True, scale=scale)
        end = port.get("end")
        if port["kind"] == "side":
            if _number(end, f"{label} port end", zero=True, scale=scale) <= start:
                raise LibraryError(f"{label} side-port end must exceed its start.")
        elif end is not None and _number(end, f"{label} port end", zero=True, scale=scale) <= start:
            raise LibraryError(f"{label} bottom-port end must exceed its start or be null.")
        if type(port.get("verified", False)) is not bool:
            raise LibraryError(f"{label} port verified must be boolean.")
        if "source_id" in port:
            _text(port["source_id"], f"{label} port source ID", 128)
    sources = raw.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 32:
        raise LibraryError(f"{label} sources must be an array with at most 32 records.")
    source_ids = set()
    for source in sources:
        _object(source, f"{label} source", {"id", "title", "publisher", "url", "accessed", "redistribution", "notes"})
        source_id = _text(source.get("id"), f"{label} source ID", 128)
        if source_id in source_ids:
            raise LibraryError(f"{label} source IDs must be unique within the definition.")
        source_ids.add(source_id)
        _text(source.get("title"), f"{label} source title", 500)
        _text(source.get("publisher"), f"{label} source publisher", 200)
        if source.get("redistribution") not in ("original", "reference-only", "redistributable", "private"):
            raise LibraryError(f"{label} source redistribution must be explicitly identified.")
        if "url" in source:
            _https(source["url"], f"{label} source URL")
        for name in ("accessed", "notes"):
            if name in source:
                _text(source[name], f"{label} source {name}", 4000, empty=True)
    if any(port.get("source_id") and port["source_id"] not in source_ids for port in ports):
        raise LibraryError(f"{label} port source IDs must refer to a source in the definition.")
    _object(raw.get("metadata", {}), f"{label} metadata")
    return _json_copy(raw, label, MAX_ENTRY_BYTES)


def validate_library_document(document: Any) -> dict[str, Any]:
    """Validate a complete document and return a detached finite JSON copy."""
    _object(document, "Library", {"format", "version", "name", "description", "entries"})
    if document.get("format") != LIBRARY_FORMAT or type(document.get("version")) is not int or document["version"] != LIBRARY_VERSION:
        raise LibraryError("Unsupported library format or version.")
    _text(document.get("name"), "Library name", 200)
    _text(document.get("description", ""), "Library description", 4000, empty=True)
    entries = document.get("entries")
    if not isinstance(entries, list) or len(entries) > MAX_LIBRARY_ENTRIES:
        raise LibraryError(f"Library entries must be an array with at most {MAX_LIBRARY_ENTRIES} definitions.")
    seen = set()
    for position, raw in enumerate(entries, 1):
        entry = _validate_entry(raw, position)
        if entry["id"] in seen:
            raise LibraryError(f"Duplicate cavity ID {entry['id']!r}.")
        seen.add(entry["id"])
    return _json_copy(document, "Library", MAX_LIBRARY_BYTES)


def save_library(path: str | Path, document: Any) -> Path:
    """Atomically save validated definitions without leaving partial libraries."""
    document = validate_library_document(document)
    destination = Path(path)
    payload = (json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    if len(payload) > MAX_LIBRARY_BYTES:
        raise LibraryError("The formatted library exceeds the file size limit.")
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix="." + destination.name + ".", suffix=".tmp", dir=destination.parent)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        temporary = None
    except OSError as exc:
        raise LibraryError(f"Unable to save library: {exc}") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return destination


def _entry(raw):
    return LibraryEntry(raw["id"], raw["name"], raw["units"], raw["category"], raw["manufacturer"],
                        raw.get("description", ""), copy.deepcopy(raw["geometry"]), copy.deepcopy(raw.get("ports", [])),
                        copy.deepcopy(raw.get("datum", _DEFAULT_DATUM)), copy.deepcopy(raw.get("sources", [])),
                        copy.deepcopy(raw.get("metadata", {})))


def profile_from_entry(entry: LibraryEntry) -> CavityProfile:
    if not isinstance(entry, LibraryEntry):
        raise LibraryError("Expected a cavity definition.")
    raw = {key: copy.deepcopy(getattr(entry, key)) for key in LibraryEntry.__dataclass_fields__}
    _validate_entry(raw, 1)
    if entry.geometry["kind"] == "step_download":
        return CavityProfile(copy.deepcopy(entry), [], False,
            ["Download and review the manufacturer's STEP model to place this cavity."],
            ["The reference contains no embedded CAD geometry or inferred port locations."], [], 0.0, 0.0, [])
    scale = 25.4 if entry.units == "inch" else 1.0
    steps, rows, preview = [], [], []
    for index, segment in enumerate(entry.geometry["segments"], 1):
        diameter = float(segment["diameter"]) * scale
        end = segment.get("end_diameter")
        end = diameter if end is None else float(end) * scale
        length = float(segment["length"]) * scale
        steps.append(Step(diameter, length, None if math.isclose(diameter, end, abs_tol=1e-12) else end))
        preview.append((diameter, end, length))
        rows.append({"section": f"Segment {index}", "diameter": segment["diameter"], "depth": segment["length"],
                     "angle": "", "units": entry.units,
                     "note": "Explicit axial length" if segment.get("end_diameter") is None else f"Tapers to {segment['end_diameter']:g} {entry.units}"})
    limitations = [] if entry.datum["status"] == "defined" else ["Review the definition's entry datum before automatic placement."]
    warnings = []
    if entry.units == "inch":
        warnings.append("Dimensions are converted using exactly 25.4 mm per inch.")
    if entry.ports:
        warnings.append("Port regions are recorded for reference; placement creates the cutting shape.")
    return CavityProfile(copy.deepcopy(entry), steps, not limitations, limitations, warnings, rows,
                         max(max(start, end) for start, end, _ in preview), sum(length for _, _, length in preview), preview)


class CavityLibrary:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else DEFAULT_LIBRARY_PATH
        try:
            if self.path.stat().st_size > MAX_LIBRARY_BYTES:
                raise LibraryError("Library exceeds the file size limit.")
            text = self.path.read_text(encoding="utf-8-sig")
            document = json.loads(text, parse_constant=lambda value: (_ for _ in ()).throw(LibraryError(f"Nonfinite JSON constant {value}.")))
            self._initialize(document)
        except LibraryError:
            raise
        except (OSError, ValueError, UnicodeError, RecursionError) as exc:
            raise LibraryError(f"Unable to read cavity library: {exc}") from exc

    @classmethod
    def from_document(cls, document: Any) -> CavityLibrary:
        result = cls.__new__(cls)
        result.path = None
        result._initialize(document)
        return result

    def _initialize(self, document):
        self._document = validate_library_document(document)
        self._entries = {raw["id"]: raw for raw in self._document["entries"]}
        self.statistics = {"entries": len(self._entries),
            "parametric": sum(raw["geometry"]["kind"] == "parametric" for raw in self._entries.values()),
            "step_references": sum(raw["geometry"]["kind"] == "step_download" for raw in self._entries.values()),
            "manufacturers": len({raw["manufacturer"] for raw in self._entries.values()}),
            "sources": len(self.sources()),
            "units": {unit: sum(raw["units"] == unit for raw in self._entries.values()) for unit in ("mm", "inch")}}

    @property
    def document(self) -> dict:
        return copy.deepcopy(self._document)

    def write(self, path: str | Path) -> Path:
        return save_library(path, self._document)

    def categories(self) -> list[str]:
        return sorted({raw["category"] for raw in self._entries.values()}, key=str.casefold)

    def manufacturers(self) -> list[str]:
        return sorted({raw["manufacturer"] for raw in self._entries.values()}, key=str.casefold)

    def search(self, query: str = "", units: str | None = None, category: str | None = None,
               manufacturer: str | None = None, limit: int = 1000) -> list[LibraryEntry]:
        if not isinstance(query, str):
            raise LibraryError("Search text must be a string.")
        if type(limit) is not int or limit < 1:
            raise LibraryError("Search limit must be a positive integer.")
        words = query.casefold().split()
        records = []
        for raw in self._entries.values():
            if any(value and raw[key] != value for key, value in (("units", units), ("category", category), ("manufacturer", manufacturer))):
                continue
            haystack = " ".join(str(raw.get(key, "")) for key in ("id", "name", "manufacturer", "category", "description")).casefold()
            if all(word in haystack for word in words):
                records.append(raw)
        records.sort(key=lambda raw: (raw["manufacturer"].casefold(), raw["name"].casefold(), raw["id"]))
        return [_entry(raw) for raw in records[:min(limit, MAX_LIBRARY_ENTRIES)]]

    def get(self, entry_id: str) -> LibraryEntry:
        try:
            return _entry(self._entries[entry_id])
        except (KeyError, TypeError) as exc:
            raise LibraryError(f"Unknown cavity ID {entry_id!r}.") from exc

    def profile(self, entry_id: str) -> CavityProfile:
        return profile_from_entry(self.get(entry_id))

    def make_bore(self, entry_id: str, face: str, u: float, v: float, name: str | None = None) -> Bore:
        profile = self.profile(entry_id)
        if not profile.supported:
            raise LibraryError("This cavity needs model review before placement:\n" + "\n".join(profile.limitations))
        entry = self._entries[entry_id]
        canonical = json.dumps(entry, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")
        source = {"format": LIBRARY_FORMAT, "version": LIBRARY_VERSION, "id": entry_id,
                  "name": entry["name"], "vendor": entry["manufacturer"], "units": entry["units"],
                  "definition_sha256": hashlib.sha256(canonical).hexdigest(), "definition": copy.deepcopy(entry)}
        return Bore(name=name or entry["name"], face=face, u=u, v=v, steps=profile.steps_mm, library_source=source)

    def sources(self) -> list[dict[str, Any]]:
        unique = {}
        for raw in self._entries.values():
            for source in raw.get("sources", []):
                key = json.dumps(source, sort_keys=True, ensure_ascii=False, allow_nan=False)
                unique[key] = source
        return [copy.deepcopy(unique[key]) for key in sorted(unique)]
