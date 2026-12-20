"""Portable hydraulic circuit intent, independent of CAD and drawing files.

Ports are connected only by explicit wires or matching net labels. Symbol
linework, valve-state arrows, and coincident drawing lines do not establish
hydraulic connectivity, and a manifold link is not physical verification.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import copy
import csv
import io
import json
import math
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4


CIRCUIT_FORMAT = "manifold-studio.circuit"
CIRCUIT_VERSION = 1
MAX_COMPONENTS = 1000
MAX_WIRES = 5000
MAX_CIRCUIT_BYTES = 8_000_000
MAX_SNAPSHOT_BYTES = 512_000
MAX_PRIMITIVES = 5000
MAX_PORTS = 64
MAX_COORDINATE_MM = 100_000.
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z")


class CircuitError(ValueError):
    """An invalid circuit or an edit that would lose circuit consistency."""


@dataclass(frozen=True)
class CircuitEndpoint:
    component_id: str
    port_id: str


@dataclass
class CircuitComponent:
    symbol_id: str
    tag: str
    x: float = 0.
    y: float = 0.
    rotation: int = 0
    symbol_snapshot: dict[str, Any] = field(default_factory=dict)
    manifold_feature_id: str | None = None
    id: str = field(default_factory=lambda: str(uuid4()))
    port_nets: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        self.symbol_snapshot = copy.deepcopy(self.symbol_snapshot)
        self.port_nets = copy.deepcopy(self.port_nets)

    @property
    def ports(self):
        return copy.deepcopy(self.symbol_snapshot.get("ports", []))


@dataclass
class CircuitWire:
    start: CircuitEndpoint
    end: CircuitEndpoint
    net: str = ""
    bends: list[tuple[float, float]] = field(default_factory=list)
    id: str = field(default_factory=lambda: str(uuid4()))


@dataclass
class CircuitDocument:
    name: str = "Circuit"
    components: list[CircuitComponent] = field(default_factory=list)
    wires: list[CircuitWire] = field(default_factory=list)

    @property
    def is_empty(self):
        return not self.components and not self.wires

    @property
    def nets(self):
        return self.netlist()

    def validate(self, feature_ids=None):
        errors = validate_document(self, feature_ids)
        if errors:
            raise CircuitError("\n".join(errors))
        return self

    def component(self, component_id):
        return _find(self.components, component_id, "component")

    def wire(self, wire_id):
        return _find(self.wires, wire_id, "wire")

    def _edit(self, operation):
        self.validate()
        candidate = copy.deepcopy(self)
        result_id = operation(candidate)
        candidate.validate()
        self.name, self.components, self.wires = candidate.name, candidate.components, candidate.wires
        return result_id

    def add_component(self, symbol_id, tag, symbol_snapshot, x=0., y=0., rotation=0,
                      manifold_feature_id=None):
        component = CircuitComponent(symbol_id, tag, x, y, _rotation(rotation), symbol_snapshot,
                                     manifold_feature_id)
        self._edit(lambda doc: doc.components.append(copy.deepcopy(component)))
        return self.component(component.id)

    def move_component(self, component_id, x, y):
        def change(doc):
            item = doc.component(component_id)
            item.x, item.y = x, y
        self._edit(change)
        return self.component(component_id)

    def rotate_component(self, component_id, rotation=None):
        def change(doc):
            item = doc.component(component_id)
            item.rotation = _rotation(item.rotation + 90 if rotation is None else rotation)
        self._edit(change)
        return self.component(component_id)

    def rename_component(self, component_id, tag):
        self._edit(lambda doc: setattr(doc.component(component_id), "tag", tag))
        return self.component(component_id)

    def remove_component(self, component_id):
        def change(doc):
            doc.component(component_id)
            doc.components = [item for item in doc.components if item.id != component_id]
            doc.wires = [wire for wire in doc.wires
                         if component_id not in (wire.start.component_id, wire.end.component_id)]
        self._edit(change)

    def link_component(self, component_id, feature_id):
        self._edit(lambda doc: setattr(doc.component(component_id), "manifold_feature_id", feature_id))
        return self.component(component_id)

    def connect(self, start, end, net="", bends=()):
        wire = CircuitWire(_endpoint(start), _endpoint(end), _net_name(net),
                           [tuple(point) for point in bends])
        def change(doc):
            doc.wires.append(copy.deepcopy(wire))
            # Validate the merged graph before inheriting a single existing
            # name. Connecting two differently named nets requires a deliberate
            # rename first rather than silently changing circuit intent.
            doc.validate()
            _propagate_existing_names(doc)
        self._edit(change)
        return self.wire(wire.id)

    def remove_wire(self, wire_id):
        def change(doc):
            doc.wire(wire_id)
            doc.wires = [wire for wire in doc.wires if wire.id != wire_id]
        self._edit(change)

    def set_wire_bends(self, wire_id, bends):
        """Replace a connection's drawing route as one validated edit."""
        if not isinstance(bends, (list, tuple)) or len(bends) > 128:
            raise CircuitError("A wire supports at most 128 bend points.")
        for point in bends:
            _point(point, "Wire bend")
        points = [tuple(point) for point in bends]
        self._edit(lambda doc: setattr(doc.wire(wire_id), 'bends', points))
        return self.wire(wire_id)

    def assign_net(self, wire_id, name):
        name = _net_name(name)
        def change(doc):
            wire = doc.wire(wire_id)
            _rename_group(doc, wire.start, name)
        self._edit(change)

    def assign_port_net(self, component_id, port_id, name):
        name = _net_name(name)
        def change(doc):
            component = doc.component(component_id)
            _port(component, port_id)
            if name:
                component.port_nets[port_id] = name
            else:
                component.port_nets.pop(port_id, None)
            _rename_group(doc, CircuitEndpoint(component_id, port_id), name)
        self._edit(change)

    def netlist(self):
        return netlist(self)

    def to_dict(self):
        return to_dict(self)

    def save(self, path):
        save_circuit(self, path)


def _find(items, identifier, kind):
    for item in items:
        if item.id == identifier:
            return item
    raise CircuitError(f"Unknown circuit {kind}: {identifier}.")


def _text(value, label, maximum=200, *, empty=False):
    if (not isinstance(value, str) or len(value) > maximum
            or (not empty and not value.strip())
            or any(ord(char) < 32 for char in value)):
        raise CircuitError(f"{label} must be {'0' if empty else '1'}–{maximum} plain-text characters.")
    return value


def _identifier(value, label):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise CircuitError(f"{label} is not a valid stable identifier.")
    return value


def _number(value, label, *, positive=False):
    if type(value) not in (int, float):
        raise CircuitError(f"{label} must be a finite number.")
    try:
        valid = math.isfinite(value) and abs(value) <= MAX_COORDINATE_MM
    except OverflowError:
        valid = False
    if not valid or (positive and value <= 0):
        raise CircuitError(f"{label} is outside the supported drawing range.")
    return value


def _rotation(value):
    if type(value) is not int or value % 90:
        raise CircuitError("Component rotation must be a multiple of 90 degrees.")
    return value % 360


def _net_name(value):
    return _text(value, "Line name", 100, empty=True).strip()


def _endpoint(value):
    if isinstance(value, CircuitEndpoint):
        return value
    if isinstance(value, (tuple, list)) and len(value) == 2:
        return CircuitEndpoint(*value)
    if isinstance(value, dict) and set(value) == {"component_id", "port_id"}:
        return CircuitEndpoint(value["component_id"], value["port_id"])
    raise CircuitError("A wire endpoint requires component_id and port_id.")


def _point(value, label):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise CircuitError(f"{label} requires two drawing coordinates.")
    _number(value[0], label + " X")
    _number(value[1], label + " Y")


def _json_copy(value, label, maximum):
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
        if len(encoded.encode("utf-8")) > maximum:
            raise CircuitError(f"{label} exceeds its size limit.")
        return json.loads(encoded)
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError) as exc:
        if isinstance(exc, CircuitError):
            raise
        raise CircuitError(f"{label} must contain finite JSON data.") from exc


def _snapshot(snapshot):
    if not isinstance(snapshot, dict):
        raise CircuitError("A component requires a portable symbol snapshot.")
    _json_copy(snapshot, "Symbol snapshot", MAX_SNAPSHOT_BYTES)
    primitives, ports = snapshot.get("primitives"), snapshot.get("ports")
    if not isinstance(primitives, list) or not 1 <= len(primitives) <= MAX_PRIMITIVES:
        raise CircuitError(f"A symbol snapshot needs 1–{MAX_PRIMITIVES} drawing primitives.")
    if not isinstance(ports, list) or len(ports) > MAX_PORTS:
        raise CircuitError(f"A symbol snapshot supports at most {MAX_PORTS} ports.")
    port_ids = set()
    for port in ports:
        if not isinstance(port, dict) or not {"id", "x", "y"} <= set(port):
            raise CircuitError("A symbol port requires id, x, and y.")
        _identifier(port["id"], "Symbol port ID")
        if port["id"] in port_ids:
            raise CircuitError("Symbol port IDs must be unique.")
        port_ids.add(port["id"])
        _text(port.get("name", port["id"]), "Symbol port name", 100)
        _number(port["x"], "Symbol port X")
        _number(port["y"], "Symbol port Y")
    point_count = 0
    primitive_fields = {"line": {"x1", "y1", "x2", "y2"},
                        "circle": {"cx", "cy", "r"},
                        "arc": {"cx", "cy", "r", "start", "end"},
                        "polyline": {"points", "closed", "fill"},
                        "text": {"x", "y", "text", "height", "rotation"}}
    for primitive in primitives:
        if not isinstance(primitive, dict):
            raise CircuitError("A symbol primitive must be an object.")
        kind = primitive.get("type")
        if kind not in primitive_fields or set(primitive) - (primitive_fields[kind] | {"type", "dashed"}):
            raise CircuitError(f"Unsupported symbol primitive fields: {kind}.")
        fields = {"line": ("x1", "y1", "x2", "y2"),
                  "circle": ("cx", "cy", "r"),
                  "arc": ("cx", "cy", "r", "start", "end"),
                  "text": ("x", "y", "height")}.get(kind)
        if fields is not None:
            for key in fields:
                _number(primitive.get(key), f"Symbol {kind} {key}", positive=key in ("r", "height"))
        elif kind == "polyline":
            points = primitive.get("points")
            if not isinstance(points, list) or not 2 <= len(points) <= 50_000:
                raise CircuitError("A polyline requires 2–50,000 points.")
            point_count += len(points)
            if point_count > 50_000:
                raise CircuitError("A symbol supports at most 50,000 polyline points.")
            for point in points:
                _point(point, "Polyline point")
            for key in ("closed", "fill"):
                if key in primitive and type(primitive[key]) is not bool:
                    raise CircuitError(f"Polyline {key} must be Boolean.")
            if primitive.get("fill") and (not primitive.get("closed") or len(points) < 3):
                raise CircuitError("A filled polyline requires a closed polygon with at least three points.")
        else:
            raise CircuitError(f"Unsupported symbol primitive: {kind}.")
        if kind == "text":
            text = primitive.get("text")
            if not isinstance(text, str) or len(text) > 2000 or "\0" in text:
                raise CircuitError("Symbol text must contain at most 2000 characters.")
            if "rotation" in primitive:
                _number(primitive["rotation"], "Symbol text rotation")
        if "dashed" in primitive and type(primitive["dashed"]) is not bool:
            raise CircuitError("A symbol's dashed style must be Boolean.")
    return port_ids


def _port(component, port_id):
    for port in component.symbol_snapshot.get("ports", []):
        if port.get("id") == port_id:
            return port
    raise CircuitError(f"Unknown port {component.tag}.{port_id}.")


def port_position(component, port_id):
    """World position in drawing millimetres; positive rotation is DXF CCW."""
    port = _port(component, port_id)
    angle = math.radians(component.rotation)
    c, s = math.cos(angle), math.sin(angle)
    return (component.x + c * port["x"] - s * port["y"],
            component.y + s * port["x"] + c * port["y"])


world_port = port_position


def _clusters(document):
    parents = {(component.id, port["id"]): (component.id, port["id"])
               for component in document.components for port in component.symbol_snapshot["ports"]}
    def find(node):
        while parents[node] != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node
    for wire in document.wires:
        a, b = (wire.start.component_id, wire.start.port_id), (wire.end.component_id, wire.end.port_id)
        parents[find(b)] = find(a)
    groups = {}
    for node in parents:
        groups.setdefault(find(node), {"ports": [], "wires": [], "names": []})["ports"].append(node)
    for wire in document.wires:
        group = groups[find((wire.start.component_id, wire.start.port_id))]
        group["wires"].append(wire)
        if wire.net:
            group["names"].append(wire.net)
    for component in document.components:
        for port_id, name in component.port_nets.items():
            if name:
                groups[find((component.id, port_id))]["names"].append(name)
    return list(groups.values())


def _group(document, endpoint):
    node = (endpoint.component_id, endpoint.port_id)
    return next(group for group in _clusters(document) if node in group["ports"])


def _rename_group(document, endpoint, name):
    group = _group(document, endpoint)
    for wire in group["wires"]:
        wire.net = name
    for component_id, port_id in group["ports"]:
        component = document.component(component_id)
        if port_id in component.port_nets:
            if name:
                component.port_nets[port_id] = name
            else:
                component.port_nets.pop(port_id)


def _propagate_existing_names(document):
    for group in _clusters(document):
        if group["names"]:
            name = group["names"][0]
            for wire in group["wires"]:
                wire.net = name


def validate_document(document, feature_ids=None):
    """Return an error list without changing the circuit or symbol snapshots."""
    try:
        if not isinstance(document, CircuitDocument):
            raise CircuitError("Expected a CircuitDocument.")
        _text(document.name, "Circuit name")
        if not isinstance(document.components, list) or len(document.components) > MAX_COMPONENTS:
            raise CircuitError(f"A circuit supports at most {MAX_COMPONENTS} components.")
        if not isinstance(document.wires, list) or len(document.wires) > MAX_WIRES:
            raise CircuitError(f"A circuit supports at most {MAX_WIRES} wires.")
        components, tags, ports = {}, set(), {}
        feature_ids = None if feature_ids is None else set(feature_ids)
        for item in document.components:
            if not isinstance(item, CircuitComponent):
                raise CircuitError("Circuit components must be typed component records.")
            _identifier(item.id, "Component ID")
            _identifier(item.symbol_id, "Symbol ID")
            tag = _text(item.tag, "Component tag", 64)
            if item.id in components or tag.casefold() in tags:
                raise CircuitError("Component IDs and tags must be unique.")
            components[item.id], tags = item, tags | {tag.casefold()}
            _number(item.x, "Component X")
            _number(item.y, "Component Y")
            if type(item.rotation) is not int or item.rotation not in (0, 90, 180, 270):
                raise CircuitError("Stored component rotation must be 0, 90, 180, or 270 degrees.")
            ports[item.id] = _snapshot(item.symbol_snapshot)
            if not isinstance(item.port_nets, dict):
                raise CircuitError("Port connections must map port IDs to line names.")
            for port_id, name in item.port_nets.items():
                if port_id not in ports[item.id]:
                    raise CircuitError(f"Unknown port connection assignment: {item.tag}.{port_id}.")
                _net_name(name)
                if name != name.strip():
                    raise CircuitError("Stored line names must not have surrounding whitespace.")
            if item.manifold_feature_id is not None:
                _text(item.manifold_feature_id, "Linked manifold feature ID", 100)
                if feature_ids is not None and item.manifold_feature_id not in feature_ids:
                    raise CircuitError(f"Component {item.tag} links to a missing manifold feature.")
        wire_ids, pairs = set(), set()
        for wire in document.wires:
            if not isinstance(wire, CircuitWire):
                raise CircuitError("Circuit wires must be typed wire records.")
            _identifier(wire.id, "Wire ID")
            if wire.id in wire_ids or wire.id in components:
                raise CircuitError("Circuit IDs must be unique.")
            wire_ids.add(wire.id)
            for endpoint in (wire.start, wire.end):
                if not isinstance(endpoint, CircuitEndpoint):
                    raise CircuitError("A wire endpoint must be a CircuitEndpoint.")
                if endpoint.component_id not in components or endpoint.port_id not in ports[endpoint.component_id]:
                    raise CircuitError("A wire references a missing component or port.")
            if wire.start == wire.end:
                raise CircuitError("A wire must connect two distinct ports.")
            pair = frozenset((wire.start, wire.end))
            if pair in pairs:
                raise CircuitError("Duplicate wires between the same ports are not allowed.")
            pairs.add(pair)
            _net_name(wire.net)
            if wire.net != wire.net.strip():
                raise CircuitError("Stored line names must not have surrounding whitespace.")
            if not isinstance(wire.bends, list) or len(wire.bends) > 128:
                raise CircuitError("A wire supports at most 128 bend points.")
            for point in wire.bends:
                _point(point, "Wire bend")
        for group in _clusters(document):
            if len({name.casefold() for name in group["names"]}) > 1:
                raise CircuitError("Connected ports have conflicting line names. Rename the line before joining them.")
        _json_copy(asdict(document), "Circuit", MAX_CIRCUIT_BYTES)
        return []
    except (CircuitError, TypeError, ValueError, OverflowError, RecursionError, AttributeError) as exc:
        return [str(exc)]


def netlist(document):
    """Return circuit intent, including labeled ports without explicit wires."""
    document.validate()
    named, unnamed = {}, []
    used_names = {name.casefold() for group in _clusters(document) for name in group["names"]}
    next_number = 1
    for group in _clusters(document):
        if not group["wires"] and not group["names"]:
            continue
        if group["names"]:
            name = group["names"][0]
            row = named.setdefault(name.casefold(), {"name": name, "ports": [], "wire_ids": [], "wire_groups": 0})
        else:
            while f"N{next_number}".casefold() in used_names:
                next_number += 1
            row = {"name": f"N{next_number}", "ports": [], "wire_ids": [], "wire_groups": 0}
            next_number += 1
            unnamed.append(row)
        row["wire_groups"] += 1
        for component_id, port_id in group["ports"]:
            component = document.component(component_id)
            row["ports"].append({"component_id": component_id, "tag": component.tag,
                                 "port_id": port_id, "manifold_feature_id": component.manifold_feature_id})
        row["wire_ids"].extend(wire.id for wire in group["wires"])
    rows = list(named.values()) + unnamed
    for row in rows:
        row["ports"].sort(key=lambda p: (p["tag"].casefold(), p["port_id"]))
        row["wire_ids"].sort()
    return sorted(rows, key=lambda row: row["name"].casefold())


def to_dict(document):
    document.validate()
    return {"format": CIRCUIT_FORMAT, "version": CIRCUIT_VERSION, **asdict(document)}


def from_dict(data):
    data = _json_copy(data, "Circuit", MAX_CIRCUIT_BYTES)
    if (not isinstance(data, dict) or set(data) - {"format", "version", "name", "components", "wires"}
            or data.get("format") != CIRCUIT_FORMAT or type(data.get("version")) is not int
            or data["version"] != CIRCUIT_VERSION):
        raise CircuitError("Unsupported circuit format or version.")
    if not isinstance(data.get("components", []), list) or not isinstance(data.get("wires", []), list):
        raise CircuitError("Circuit components and wires must be arrays.")
    try:
        components = []
        for item in data.get("components", []):
            if not isinstance(item, dict) or "id" not in item:
                raise CircuitError("A saved component requires its stable ID.")
            components.append(CircuitComponent(**item))
        wires = []
        for item in data.get("wires", []):
            if not isinstance(item, dict):
                raise CircuitError("A wire record must be an object.")
            if "id" not in item:
                raise CircuitError("A saved wire requires its stable ID.")
            values = dict(item)
            values["start"], values["end"] = _endpoint(values.get("start")), _endpoint(values.get("end"))
            if isinstance(values.get("bends", []), list):
                values["bends"] = [tuple(point) if isinstance(point, list) else point for point in values.get("bends", [])]
            wires.append(CircuitWire(**values))
        return CircuitDocument(data.get("name", "Circuit"), components, wires).validate()
    except (TypeError, AttributeError) as exc:
        raise CircuitError(f"Invalid circuit record: {exc}") from exc


def _atomic_text(path, text):
    path = Path(path)
    temporary = path.with_name(path.name + "." + str(uuid4()) + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_circuit(document, path):
    _atomic_text(path, json.dumps(to_dict(document), ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def load_circuit(path):
    path = Path(path)
    if path.stat().st_size > MAX_CIRCUIT_BYTES:
        raise CircuitError("Circuit file exceeds its size limit.")
    try:
        return from_dict(json.loads(path.read_text(encoding="utf-8-sig")))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise CircuitError(f"Cannot read circuit file: {exc}") from exc


def export_netlist(document, path):
    path = Path(path)
    rows = netlist(document)
    if path.suffix.casefold() == ".csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(("Line name", "Component", "Component ID", "Port", "Manifold feature ID"))
        for net in rows:
            for port in net["ports"]:
                writer.writerow((net["name"], port["tag"], port["component_id"], port["port_id"],
                                 port["manifold_feature_id"] or ""))
        text = stream.getvalue()
    else:
        text = json.dumps({"format": "manifold-studio.circuit-netlist", "version": 1,
                           "name": document.name, "nets": rows}, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    _atomic_text(path, text)
