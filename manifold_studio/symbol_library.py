"""Editable DXF hydraulic symbols with explicit connection anchors.

Drawings use a deliberately small, portable 2D primitive vocabulary in
millimetres, with DXF's Y-up convention. Library metadata never executes code.
"""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import ezdxf
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path


LIBRARY_FORMAT = "manifold-studio.hydraulic-symbol-library"
LIBRARY_VERSION = 1
BUNDLED_LIBRARY = Path(__file__).parent / "symbols" / "symbols.json"
MAX_DXF_BYTES = 8_000_000
MAX_PRIMITIVES = 5000
MAX_POINTS = 50_000
MAX_COORDINATE = 100_000.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")


class SymbolError(ValueError):
    """Malformed library, unsupported DXF geometry, or failed symbol write."""


def _text(value, label, maximum=200, empty=False, multiline=False):
    if (not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip())
            or any(ord(char) < 32 and not (multiline and char in '\n\r\t') for char in value)):
        raise SymbolError(f"{label} must be {'0' if empty else '1'}–{maximum} characters.")
    return value


def _number(value, label, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > MAX_COORDINATE:
        raise SymbolError(f"{label} must be a finite number within {MAX_COORDINATE:g} mm.")
    if positive and value <= 0:
        raise SymbolError(f"{label} must be positive.")
    return float(value)


def validate_ports(ports):
    if not isinstance(ports, list) or len(ports) > 64:
        raise SymbolError("A symbol supports at most 64 explicit ports.")
    result, seen = [], set()
    for raw in ports:
        if not isinstance(raw, dict) or set(raw) - {"id", "name", "x", "y"}:
            raise SymbolError("Each port needs id, name, x, and y fields.")
        identifier = _text(raw.get("id"), "Port ID", 128)
        if not _ID.fullmatch(identifier) or identifier in seen:
            raise SymbolError("Port IDs must be unique and use letters, digits, '.', '_', ':', or '-'.")
        seen.add(identifier)
        result.append(dict(id=identifier, name=_text(raw.get("name", identifier), "Port name", 100),
                           x=_number(raw.get("x"), "Port X"), y=_number(raw.get("y"), "Port Y")))
    return result


def validate_primitives(primitives):
    if not isinstance(primitives, list) or not 1 <= len(primitives) <= MAX_PRIMITIVES:
        raise SymbolError(f"A drawing needs 1–{MAX_PRIMITIVES} primitives.")
    normalized, point_count = [], 0
    for raw in primitives:
        if not isinstance(raw, dict):
            raise SymbolError("Drawing primitives must be objects.")
        kind = raw.get("type")
        fields = {"line": {"x1", "y1", "x2", "y2"}, "circle": {"cx", "cy", "r"},
                  "arc": {"cx", "cy", "r", "start", "end"},
                  "polyline": {"points", "closed", "fill"},
                  "text": {"x", "y", "text", "height", "rotation"}}
        if kind not in fields or set(raw) - (fields[kind] | {"type", "dashed"}):
            raise SymbolError("Supported primitives are line, circle, arc, polyline, and text.")
        item = {"type": kind}
        if "dashed" in raw:
            if type(raw["dashed"]) is not bool:
                raise SymbolError("A dashed-line flag must be Boolean.")
            item["dashed"] = raw["dashed"]
        if kind == "polyline":
            points = raw.get("points")
            if not isinstance(points, list) or not 2 <= len(points) <= MAX_POINTS:
                raise SymbolError("A polyline needs at least two points.")
            item["points"] = []
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise SymbolError("Polyline points require X and Y coordinates.")
                item["points"].append([_number(point[0], "Point X"), _number(point[1], "Point Y")])
            point_count += len(points)
            for key in ("closed", "fill"):
                value = raw.get(key, False)
                if type(value) is not bool:
                    raise SymbolError("Polyline flags must be Boolean.")
                item[key] = value
            if item["fill"] and (not item["closed"] or len(points) < 3):
                raise SymbolError("Filled geometry must be a closed polygon with at least three points.")
        elif kind == "text":
            item.update(x=_number(raw.get("x"), "Text X"), y=_number(raw.get("y"), "Text Y"),
                        text=_text(raw.get("text"), "Drawing text", 2000, multiline=True),
                        height=_number(raw.get("height"), "Text height", True),
                        rotation=_number(raw.get("rotation", 0), "Text rotation"))
            point_count += 1
        else:
            for key in fields[kind]:
                item[key] = _number(raw.get(key), key, key == "r")
            point_count += 2 if kind == "line" else 1
        if point_count > MAX_POINTS:
            raise SymbolError("The drawing contains too many points.")
        normalized.append(item)
    return normalized


def _atomic_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".symbol-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        raise SymbolError(f"Could not save {path.name}: {exc}") from exc
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink(missing_ok=True)


def write_dxf(path, primitives):
    """Atomically write portable 2D geometry to an editable millimetre DXF."""
    primitives = validate_primitives(primitives)
    doc = ezdxf.new("R2010")
    doc.units = ezdxf.units.MM
    doc.layers.new("SYMBOL", dxfattribs={"color": 7, "lineweight": 25})
    doc.linetypes.new("SYM_DASHED", dxfattribs={"description": "Symbol dashed line", "pattern": [3., 2., -1.]})
    space = doc.modelspace()
    for item in primitives:
        attributes = {"layer": "SYMBOL", "linetype": "SYM_DASHED" if item.get("dashed") else "CONTINUOUS"}
        kind = item["type"]
        if kind == "line":
            space.add_line((item["x1"], item["y1"]), (item["x2"], item["y2"]), dxfattribs=attributes)
        elif kind == "circle":
            space.add_circle((item["cx"], item["cy"]), item["r"], dxfattribs=attributes)
        elif kind == "arc":
            space.add_arc((item["cx"], item["cy"]), item["r"], item["start"], item["end"], dxfattribs=attributes)
        elif kind == "polyline":
            if item.get("fill"):
                # SOLID is the broadly supported DXF fill entity. A fan of
                # triangles preserves arbitrary simple convex arrow polygons.
                points = item["points"]
                for index in range(1, len(points) - 1):
                    space.add_solid((points[0], points[index], points[index + 1]), dxfattribs=attributes)
            else:
                space.add_lwpolyline(item["points"], close=item["closed"], dxfattribs=attributes)
        else:
            text = item["text"]
            if "\n" in text:
                attributes.update(insert=(item["x"], item["y"]), char_height=item["height"], rotation=item["rotation"])
                space.add_mtext(text.replace("\n", "\\P"), dxfattribs=attributes)
            else:
                attributes.update(insert=(item["x"], item["y"]), height=item["height"], rotation=item["rotation"])
                space.add_text(text, dxfattribs=attributes)
    import io
    stream = io.StringIO()
    doc.write(stream)
    _atomic_bytes(path, stream.getvalue().encode("utf-8"))


def _xy(point, scale):
    values = tuple(point)
    if len(values) > 2 and abs(float(values[2]) * scale) > 1e-5:
        raise SymbolError("Symbol geometry must lie in the XY plane. Flatten the drawing before import.")
    return _number(float(values[0]) * scale, "DXF X"), _number(float(values[1]) * scale, "DXF Y")


def read_dxf(path):
    """Read supported DXF linework without loading images or external resources.

    Inserts are decomposed in memory; curved polylines, splines, and ellipses
    become fine polylines. Unsupported entities fail explicitly.
    """
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_DXF_BYTES:
        raise SymbolError("Choose a DXF file smaller than 8 MB.")
    try:
        doc = ezdxf.readfile(path)
        source_units = doc.units
        scale = 1. if source_units == 0 else ezdxf.units.conversion_factor(source_units, ezdxf.units.MM)
        result = []
        for entity in recursive_decompose(doc.modelspace()):
            kind = entity.dxftype()
            if kind == "POINT":
                continue  # Construction points are not connection metadata.
            dashed = entity.dxf.get("linetype", "BYLAYER")
            if dashed == "BYLAYER":
                dashed = doc.layers.get(entity.dxf.layer).dxf.linetype
            style = {"dashed": dashed.upper() not in ("CONTINUOUS", "BYLAYER", "BYBLOCK")}
            if kind == "LINE":
                a, b = _xy(entity.dxf.start, scale), _xy(entity.dxf.end, scale)
                item = dict(type="line", x1=a[0], y1=a[1], x2=b[0], y2=b[1])
            elif kind == "CIRCLE":
                center = _xy(entity.ocs().to_wcs(entity.dxf.center), scale)
                if abs(abs(entity.dxf.extrusion.z) - 1.) > 1e-7:
                    raise SymbolError("Tilted circles must be flattened into XY linework before import.")
                item = dict(type="circle", cx=center[0], cy=center[1], r=float(entity.dxf.radius) * scale)
            elif kind == "ARC" and tuple(entity.dxf.extrusion) == (0., 0., 1.):
                center = _xy(entity.dxf.center, scale)
                item = dict(type="arc", cx=center[0], cy=center[1], r=float(entity.dxf.radius) * scale,
                            start=float(entity.dxf.start_angle), end=float(entity.dxf.end_angle))
            elif kind in ("ARC", "LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
                path_geometry = make_path(entity)
                points = []
                for point in path_geometry.flattening(max(.02 / scale, 1e-9)):
                    points.append(_xy(point, scale))
                    if len(points) > MAX_POINTS:
                        raise SymbolError("DXF curve generates too many drawing points.")
                closed = bool(path_geometry.is_closed)
                if closed and len(points) > 2 and np_close(points[0], points[-1]):
                    points.pop()
                item = dict(type="polyline", points=[list(point) for point in points], closed=closed)
            elif kind in ("SOLID", "TRACE"):
                points = [_xy(point, scale) for point in entity.wcs_vertices()]
                if len(points) > 3 and np_close(points[-1], points[-2]):
                    points.pop()
                item = dict(type="polyline", points=[list(point) for point in points], closed=True, fill=True)
            elif kind in ("TEXT", "ATTRIB", "ATTDEF"):
                point = _xy(entity.ocs().to_wcs(entity.dxf.insert), scale)
                item = dict(type="text", x=point[0], y=point[1], text=entity.dxf.text,
                            height=float(entity.dxf.height) * scale, rotation=float(entity.dxf.get("rotation", 0.)))
            elif kind == "MTEXT":
                point = _xy(entity.dxf.insert, scale)
                item = dict(type="text", x=point[0], y=point[1], text=entity.plain_text(),
                            height=float(entity.dxf.char_height) * scale, rotation=float(entity.get_rotation()))
            else:
                raise SymbolError(f"Unsupported DXF entity {kind}. Convert it to 2D lines, arcs, circles, or polylines.")
            item.update(style)
            result.append(item)
            if len(result) > MAX_PRIMITIVES:
                raise SymbolError("The DXF contains too many drawing entities.")
        return validate_primitives(result)
    except SymbolError:
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, ezdxf.DXFError) as exc:
        raise SymbolError(f"Could not read DXF symbol: {exc}") from exc


def np_close(a, b):
    return abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9


def _validate_entry(raw):
    if not isinstance(raw, dict):
        raise SymbolError("Symbol entries must be objects.")
    identifier = _text(raw.get("id"), "Symbol ID", 128)
    if not _ID.fullmatch(identifier):
        raise SymbolError("Invalid symbol ID.")
    result = dict(id=identifier, name=_text(raw.get("name"), "Symbol name"),
                  category=_text(raw.get("category"), "Symbol category", 100),
                  dxf=_text(raw.get("dxf"), "DXF filename", 240), ports=validate_ports(raw.get("ports", [])),
                  description=_text(raw.get("description", ""), "Description", 2000, True, True),
                  reference_prefix=_text(raw.get("reference_prefix", "SYM"), "Reference prefix", 20),
                  authorship=_text(raw.get("authorship", "user"), "Authorship", 50))
    sources = raw.get("sources", [])
    if not isinstance(sources, list) or len(sources) > 20:
        raise SymbolError("Symbol sources must be a short list.")
    result["sources"] = []
    for source in sources:
        if not isinstance(source, dict):
            raise SymbolError("Source entries must be objects.")
        title = _text(source.get("title"), "Source title", 300)
        url = _text(source.get("url"), "Source URL", 2000)
        if not url.startswith("https://") or any(char in url for char in ("\n", "\r", "\x00")):
            raise SymbolError("Reference sources require HTTPS URLs.")
        result["sources"].append(dict(title=title, url=url))
    return result


class SymbolLibrary:
    def __init__(self, path=None, writable=False):
        self.path = Path(path) if path is not None else BUNDLED_LIBRARY
        if self.path.is_dir():
            self.path = self.path / "symbols.json"
        self.path = self.path.resolve()
        self.directory = self.path.parent
        self.writable = bool(writable)
        if self.writable and self.path == BUNDLED_LIBRARY.resolve():
            raise SymbolError("Edit the user symbol library rather than the bundled originals.")
        self._entries = []
        self._cache = {}
        self.reload()

    @classmethod
    def user_default(cls):
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ManifoldStudio" / "symbols"
        base.mkdir(parents=True, exist_ok=True)
        destination = base / "symbols.json"
        if not destination.exists():
            bundled = cls()
            entries = bundled.entries
            for entry in entries:
                source = bundled._drawing_path(entry)
                filename = entry["dxf"]
                target = base / filename
                if target.exists() and target.read_bytes() != source.read_bytes():
                    filename = f"seed-{uuid4().hex}.dxf"
                    entry["dxf"] = filename
                    target = base / filename
                if not target.exists():
                    _atomic_bytes(target, source.read_bytes())
            _atomic_bytes(destination, cls._document_bytes(entries))
        return cls(destination, writable=True)

    @staticmethod
    def _document_bytes(entries):
        return (json.dumps(dict(format=LIBRARY_FORMAT, version=LIBRARY_VERSION,
                                name="Hydraulic symbols", entries=entries), indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")

    def _drawing_path(self, entry):
        raw = Path(entry["dxf"])
        if raw.is_absolute() or raw.suffix.lower() != ".dxf" or ".." in raw.parts:
            raise SymbolError("Symbol drawings must use relative DXF paths inside the library.")
        result = (self.directory / raw).resolve()
        if self.directory not in result.parents:
            raise SymbolError("Symbol drawings must remain inside the library directory.")
        return result

    def reload(self):
        try:
            if self.path.stat().st_size > 2_000_000:
                raise SymbolError("Symbol metadata exceeds 2 MB.")
            document = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if (document.get("format") != LIBRARY_FORMAT or type(document.get("version")) is not int
                    or document.get("version") != LIBRARY_VERSION):
                raise SymbolError("Unsupported symbol library format or version.")
            raw = document.get("entries")
            if not isinstance(raw, list) or len(raw) > 1000:
                raise SymbolError("A library supports at most 1000 symbol entries.")
            entries = [_validate_entry(entry) for entry in raw]
            if len({entry["id"] for entry in entries}) != len(entries):
                raise SymbolError("Symbol IDs must be unique.")
            for entry in entries:
                path = self._drawing_path(entry)
                if not path.is_file():
                    raise SymbolError(f"Symbol DXF is missing: {entry['dxf']}")
            self._entries = entries
            self._cache.clear()
        except SymbolError:
            raise
        except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            raise SymbolError(f"Could not load symbol library: {exc}") from exc
        return self

    @property
    def entries(self):
        return copy.deepcopy(self._entries)

    def get(self, symbol_id):
        for entry in self._entries:
            if entry["id"] == symbol_id:
                return copy.deepcopy(entry)
        raise SymbolError(f"Unknown symbol: {symbol_id}")

    def geometry(self, symbol_id):
        path = self._drawing_path(self.get(symbol_id))
        try:
            stat = path.stat()
        except OSError as exc:
            raise SymbolError(f"Symbol DXF is unavailable: {path.name}") from exc
        key = (symbol_id, stat.st_mtime_ns, stat.st_size)
        if key not in self._cache:
            self._cache = {old: value for old, value in self._cache.items() if old[0] != symbol_id}
            self._cache[key] = read_dxf(path)
        return copy.deepcopy(self._cache[key])

    def save_symbol(self, name, category, primitives, ports, *, symbol_id=None, sources=None,
                    description=None, reference_prefix=None):
        if not self.writable:
            raise SymbolError("The bundled symbol library is read-only. Edit your user library instead.")
        primitives, ports = validate_primitives(primitives), validate_ports(ports)
        identifier = symbol_id or "user:" + uuid4().hex
        previous = self.get(symbol_id) if symbol_id is not None else None
        sources = (previous["sources"] if previous else []) if sources is None else sources
        description = (previous["description"] if previous else "") if description is None else description
        reference_prefix = (previous["reference_prefix"] if previous else "SYM") if reference_prefix is None else reference_prefix
        filename = f"user-symbol-{uuid4().hex}.dxf"
        entry = _validate_entry(dict(id=identifier, name=name, category=category, dxf=filename,
                                    ports=ports, description=description, reference_prefix=reference_prefix,
                                    sources=sources, authorship="user"))
        entries = [entry if old["id"] == identifier else old for old in self.entries]
        if symbol_id is None:
            entries.append(entry)
        new_path = self.directory / filename
        write_dxf(new_path, primitives)
        try:
            _atomic_bytes(self.path, self._document_bytes(entries))
        except Exception:
            new_path.unlink(missing_ok=True)
            raise
        self._entries = entries
        self._cache.clear()
        if previous and previous["dxf"].startswith("user-symbol-"):
            try:
                self._drawing_path(previous).unlink(missing_ok=True)
            except (OSError, SymbolError):
                pass
        return copy.deepcopy(entry)

    def import_dxf(self, path, name=None, category="Custom", ports=None):
        return self.save_symbol(name or Path(path).stem, category, read_dxf(path), ports if ports is not None else [],
                                description="Imported user DXF linework; connection anchors are user-defined.")

    def remove_symbol(self, symbol_id):
        if not self.writable:
            raise SymbolError("The bundled symbol library is read-only.")
        self.get(symbol_id)
        entries = [entry for entry in self.entries if entry["id"] != symbol_id]
        _atomic_bytes(self.path, self._document_bytes(entries))
        self._entries = entries
        self._cache.clear()

    def export_symbol(self, symbol_id, path):
        write_dxf(path, self.geometry(symbol_id))
