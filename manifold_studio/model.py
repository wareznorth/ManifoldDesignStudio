"""Editable, versioned manifold design data. All lengths are millimetres."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any, TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from .circuit import CircuitDocument


SCHEMA_VERSION = 1
FACES = ("TOP", "BOTTOM", "FRONT", "BACK", "LEFT", "RIGHT")
MAX_DIMENSION = 2000.0
MAX_BORES = 200
MAX_STEPS = 50
MAX_PROJECT_BYTES = 16_000_000
MAX_LIBRARY_SOURCE_BYTES = 256_000


class ProjectError(ValueError):
    """A malformed project or an invalid geometric specification."""


@dataclass
class Block:
    width: float = 120.0
    depth: float = 80.0
    height: float = 50.0


@dataclass
class Step:
    diameter: float
    length: float
    end_diameter: float | None = None


@dataclass
class Bore:
    name: str
    face: str
    u: float
    v: float
    steps: list[Step]
    through: bool = False
    enabled: bool = True
    id: str = field(default_factory=lambda: str(uuid4()))
    library_source: dict[str, Any] | None = None


@dataclass
class ImportedCavity:
    """An external, fingerprinted STEP solid with an explicitly reviewed frame."""
    name: str
    source_path: str
    source_sha256: str
    face: str
    u: float
    v: float
    source_origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    source_axis: tuple[float, float, float] = (0.0, 0.0, 1.0)
    source_u: tuple[float, float, float] = (1.0, 0.0, 0.0)
    source_kind: str = "cutter"
    reference_box: tuple[float, float, float, float, float, float] | None = None
    rotation_degrees: float = 0.0
    allow_breakthrough: bool = False
    enabled: bool = True
    id: str = field(default_factory=lambda: str(uuid4()))
    frame_confirmed: bool = False


@dataclass
class Project:
    name: str = "Untitled manifold"
    block: Block = field(default_factory=Block)
    bores: list[Bore] = field(default_factory=list)
    imported_cavities: list[ImportedCavity] = field(default_factory=list)
    circuit: CircuitDocument | None = None


def new_project() -> Project:
    return Project()


def demo_project() -> Project:
    """An original example with crossed passages and a three-step top cavity."""
    return Project(
        name="Cross passage demo",
        block=Block(120.0, 80.0, 50.0),
        bores=[
            Bore("Top stepped cavity", "TOP", 40.0, 40.0,
                 [Step(24.0, 8.0), Step(18.0, 12.0), Step(10.0, 15.0)]),
            Bore("Pressure passage", "LEFT", 40.0, 25.0, [Step(10.0, 120.0)], through=True),
            Bore("Cross passage", "FRONT", 40.0, 25.0, [Step(10.0, 80.0)], through=True),
            Bore("Return passage", "RIGHT", 60.0, 15.0, [Step(8.0, 75.0)]),
            Bore("Top service port", "TOP", 85.0, 60.0, [Step(16.0, 7.0), Step(8.0, 30.0)]),
        ],
    )


def face_dimensions(block: Block, face: str) -> tuple[float, float, float]:
    """Return face u width, v width, and inward available thickness."""
    if face in ("TOP", "BOTTOM"):
        return block.width, block.depth, block.height
    if face in ("FRONT", "BACK"):
        return block.width, block.height, block.depth
    if face in ("LEFT", "RIGHT"):
        return block.depth, block.height, block.width
    raise ProjectError(f"Unknown face {face!r}.")


def effective_steps(block: Block, bore: Bore) -> list[Step]:
    """Copy steps with the through bore's final length resolved to the exit."""
    result = [Step(step.diameter, step.length, step.end_diameter) for step in bore.steps]
    if bore.through and result:
        thickness = face_dimensions(block, bore.face)[2]
        result[-1].length = thickness - sum(s.length for s in result[:-1])
    return result


def _finite(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def _positive(value: Any) -> bool:
    return _finite(value) and 0.0 < value <= MAX_DIMENSION


def _vector(value: Any, length: int = 3) -> bool:
    return isinstance(value, (tuple, list)) and len(value) == length and all(_finite(component) for component in value)


def _valid_library_source(value: Any) -> bool:
    """Accept a bounded JSON snapshot, with no executable or custom objects."""
    if value is None:
        return True
    if not isinstance(value, dict):
        return False
    remaining = 20_000

    def basic(item: Any, depth: int) -> bool:
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 16:
            return False
        if item is None or type(item) in (str, bool):
            return True
        if type(item) in (int, float):
            return _finite(item)
        if type(item) is list:
            return all(basic(child, depth + 1) for child in item)
        if type(item) is dict:
            return all(type(key) is str and basic(child, depth + 1) for key, child in item.items())
        return False

    try:
        return basic(value, 0) and len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")) <= MAX_LIBRARY_SOURCE_BYTES
    except (TypeError, ValueError, RecursionError, UnicodeError):
        return False


def validate_project(project: Project) -> list[str]:
    errors: list[str] = []
    if not isinstance(project, Project):
        return ["Expected a Project object."]
    if not isinstance(project.name, str) or not project.name.strip() or len(project.name) > 200:
        errors.append("Project name must contain 1–200 characters.")
    if not isinstance(project.block, Block):
        return errors + ["Block must be a Block object."]
    block_valid = True
    for name in ("width", "depth", "height"):
        if not _positive(getattr(project.block, name)):
            block_valid = False
            errors.append(f"Block {name} must be finite, positive, and at most {MAX_DIMENSION:g} mm.")
    if not isinstance(project.bores, list):
        return errors + ["Bores must be a list."]
    if len(project.bores) > MAX_BORES:
        errors.append(f"At most {MAX_BORES} bores are supported.")
    seen_ids: set[str] = set()
    for index, bore in enumerate(project.bores):
        prefix = f"Bore {index + 1}"
        if not isinstance(bore, Bore):
            errors.append(f"{prefix} must be a Bore object.")
            continue
        if not isinstance(bore.name, str) or not bore.name.strip() or len(bore.name) > 200:
            errors.append(f"{prefix} name must contain 1–200 characters.")
        else:
            prefix += f" ({bore.name})"
        if not isinstance(bore.id, str) or not bore.id.strip() or len(bore.id) > 100:
            errors.append(f"{prefix} must have a nonempty ID of at most 100 characters.")
        elif bore.id in seen_ids:
            errors.append(f"{prefix} has a duplicate ID.")
        else:
            seen_ids.add(bore.id)
        if bore.face not in FACES:
            errors.append(f"{prefix} face must be one of {', '.join(FACES)}.")
        if type(bore.through) is not bool or type(bore.enabled) is not bool:
            errors.append(f"{prefix} through and enabled must be booleans.")
        if not _valid_library_source(bore.library_source):
            errors.append(f"{prefix} library source must be a finite JSON object of at most {MAX_LIBRARY_SOURCE_BYTES // 1000} KB and 16 nesting levels.")
        coords_valid = _finite(bore.u) and _finite(bore.v)
        if not coords_valid:
            errors.append(f"{prefix} coordinates must be finite numbers.")
        if not isinstance(bore.steps, list) or not bore.steps:
            errors.append(f"{prefix} must have at least one step.")
            continue
        if len(bore.steps) > MAX_STEPS:
            errors.append(f"{prefix} supports at most {MAX_STEPS} steps.")
        steps_valid = True
        for j, step in enumerate(bore.steps):
            if not isinstance(step, Step):
                steps_valid = False
                errors.append(f"{prefix}, step {j + 1} must be a Step object.")
                continue
            if not _positive(step.diameter):
                steps_valid = False
                errors.append(f"{prefix}, step {j + 1} diameter must be finite, positive, and at most {MAX_DIMENSION:g} mm.")
            if not _positive(step.length):
                steps_valid = False
                errors.append(f"{prefix}, step {j + 1} length must be finite, positive, and at most {MAX_DIMENSION:g} mm.")
            if step.end_diameter is not None and not (_finite(step.end_diameter) and 0.0 <= step.end_diameter <= MAX_DIMENSION):
                steps_valid = False
                errors.append(f"{prefix}, step {j + 1} end diameter must be finite and between 0 and {MAX_DIMENSION:g} mm, or omitted for a cylinder.")
        if not (block_valid and bore.face in FACES and coords_valid and steps_valid):
            continue
        face_u, face_v, thickness = face_dimensions(project.block, bore.face)
        radius = max(max(step.diameter, step.end_diameter if step.end_diameter is not None else step.diameter) for step in bore.steps) / 2.0
        # Tangency to the edge can split a face or leave zero-thickness walls.
        if not (radius < bore.u < face_u - radius and radius < bore.v < face_v - radius):
            errors.append(f"{prefix} must fit strictly inside its face; leave material around the largest diameter.")
        if bore.through:
            if any(step.end_diameter is not None and step.end_diameter != step.diameter for step in bore.steps):
                errors.append(f"{prefix} tapered profiles require explicit depths; Through is supported only for cylindrical steps.")
            if sum(step.length for step in bore.steps[:-1]) >= thickness - 1e-7:
                errors.append(f"{prefix} steps before the final through step must stop before the opposite face.")
        elif sum(step.length for step in bore.steps) >= thickness - 1e-7:
            errors.append(f"{prefix} blind depth must stop before the opposite face ({thickness:g} mm); enable Through for breakthrough.")
    if not isinstance(project.imported_cavities, list):
        return errors + ["Imported cavities must be a list."]
    if len(project.bores) + len(project.imported_cavities) > MAX_BORES:
        errors.append(f"At most {MAX_BORES} total machining features are supported.")
    for index, cavity in enumerate(project.imported_cavities):
        prefix = f"Imported cavity {index + 1}"
        if not isinstance(cavity, ImportedCavity):
            errors.append(f"{prefix} must be an ImportedCavity object.")
            continue
        if not isinstance(cavity.name, str) or not cavity.name.strip() or len(cavity.name) > 200:
            errors.append(f"{prefix} name must contain 1–200 characters.")
        else:
            prefix += f" ({cavity.name})"
        if not isinstance(cavity.id, str) or not cavity.id.strip() or len(cavity.id) > 100:
            errors.append(f"{prefix} must have a nonempty ID of at most 100 characters.")
        elif cavity.id in seen_ids:
            errors.append(f"{prefix} has a duplicate feature ID.")
        else:
            seen_ids.add(cavity.id)
        if not isinstance(cavity.source_path, str) or not cavity.source_path.strip() or len(cavity.source_path) > 4096 or "\x00" in cavity.source_path:
            errors.append(f"{prefix} requires a valid external STEP path.")
        elif Path(cavity.source_path).suffix.casefold() not in (".step", ".stp"):
            errors.append(f"{prefix} source must be a .step or .stp file.")
        if not isinstance(cavity.source_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", cavity.source_sha256):
            errors.append(f"{prefix} requires a SHA256 fingerprint of its external source.")
        if cavity.face not in FACES:
            errors.append(f"{prefix} face must be one of {', '.join(FACES)}.")
        if not (_finite(cavity.u) and _finite(cavity.v)):
            errors.append(f"{prefix} placement coordinates must be finite.")
        if not all(type(getattr(cavity, field_name)) is bool for field_name in ("enabled", "allow_breakthrough", "frame_confirmed")):
            errors.append(f"{prefix} enabled, breakthrough and frame confirmation flags must be booleans.")
        elif cavity.enabled and not cavity.frame_confirmed:
            errors.append(f"{prefix} source entry frame must be reviewed and confirmed before placement.")
        if not _vector(cavity.source_origin):
            errors.append(f"{prefix} source origin must contain three finite millimetre coordinates.")
        axis_ok, u_ok = _vector(cavity.source_axis), _vector(cavity.source_u)
        if axis_ok and u_ok:
            axis_length, u_length = math.hypot(*cavity.source_axis), math.hypot(*cavity.source_u)
            axis_ok = math.isfinite(axis_length) and axis_length > 1e-12
            u_ok = math.isfinite(u_length) and u_length > 1e-12
            if axis_ok and u_ok:
                dot = sum((a / axis_length) * (b / u_length) for a, b in zip(cavity.source_axis, cavity.source_u))
                if abs(dot) > 1e-7:
                    errors.append(f"{prefix} source inward axis and U direction must be perpendicular.")
        if not (axis_ok and u_ok):
            errors.append(f"{prefix} source axis and U direction must be finite, nonzero three-dimensional vectors.")
        if not _finite(cavity.rotation_degrees):
            errors.append(f"{prefix} rotation must be a finite angle in degrees.")
        if cavity.source_kind not in ("cutter", "cavity_block"):
            errors.append(f"{prefix} source kind must be cutter or cavity_block.")
        if cavity.reference_box is not None:
            if not _vector(cavity.reference_box, 6) or not all(0 < cavity.reference_box[i + 3] - cavity.reference_box[i] <= MAX_DIMENSION for i in range(3)):
                errors.append(f"{prefix} reference box must contain finite min/max coordinates with positive dimensions no greater than {MAX_DIMENSION:g} mm.")
        elif cavity.source_kind == "cavity_block":
            errors.append(f"{prefix} stock-with-cavity mode requires an explicit reference box.")
    if project.circuit is not None:
        from .circuit import validate_document
        errors.extend("Circuit: " + error for error in validate_document(project.circuit, feature_ids=seen_ids))
    return errors


def _require_valid(project: Project) -> None:
    errors = validate_project(project)
    if errors:
        raise ProjectError("\n".join(errors))


def to_dict(project: Project) -> dict[str, Any]:
    _require_valid(project)
    values = asdict(project)
    values.pop("circuit")
    if project.circuit is not None:
        from .circuit import to_dict as circuit_to_dict
        values["circuit"] = circuit_to_dict(project.circuit)
    return {"schema_version": SCHEMA_VERSION, **values}


def _object(data: Any, label: str, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not isinstance(data, dict):
        raise ProjectError(f"{label} must be an object.")
    missing = required - data.keys()
    unknown = data.keys() - required - optional
    if missing:
        raise ProjectError(f"{label} is missing: {', '.join(sorted(map(str, missing)))}.")
    if unknown:
        raise ProjectError(f"{label} has unknown fields: {', '.join(sorted(map(str, unknown)))}.")
    return data


def from_dict(data: Any) -> Project:
    data = _object(data, "Project", {"schema_version", "name", "block", "bores"}, {"imported_cavities", "circuit"})
    if type(data["schema_version"]) is not int or data["schema_version"] != SCHEMA_VERSION:
        raise ProjectError(f"Unsupported schema version {data['schema_version']!r}; expected {SCHEMA_VERSION}.")
    b = _object(data["block"], "Block", {"width", "depth", "height"})
    if not isinstance(data["bores"], list):
        raise ProjectError("Bores must be a list.")
    if len(data["bores"]) > MAX_BORES:
        raise ProjectError(f"At most {MAX_BORES} bores are supported.")
    bores = []
    for i, item in enumerate(data["bores"]):
        item = _object(item, f"Bore {i + 1}", {"id", "name", "face", "u", "v", "steps", "through", "enabled"}, {"library_source"})
        if not isinstance(item["steps"], list) or len(item["steps"]) > MAX_STEPS:
            raise ProjectError(f"Bore {i + 1} steps must be a list of at most {MAX_STEPS} steps.")
        steps = [Step(**_object(step, f"Bore {i + 1}, step {j + 1}", {"diameter", "length"}, {"end_diameter"}))
                 for j, step in enumerate(item["steps"])]
        bores.append(Bore(**{**item, "steps": steps}))
    imported_data = data.get("imported_cavities", [])
    if not isinstance(imported_data, list) or len(imported_data) + len(bores) > MAX_BORES:
        raise ProjectError(f"Imported cavities must be a list, with at most {MAX_BORES} total features.")
    imported = []
    for index, value in enumerate(imported_data):
        value = _object(value, f"Imported cavity {index + 1}",
                        {"name", "source_path", "source_sha256", "face", "u", "v"},
                        {"id", "source_origin", "source_axis", "source_u", "source_kind", "reference_box", "rotation_degrees", "allow_breakthrough", "enabled", "frame_confirmed"})
        value = dict(value)
        for field_name in ("source_origin", "source_axis", "source_u", "reference_box"):
            if field_name in value and isinstance(value[field_name], list):
                value[field_name] = tuple(value[field_name])
        imported.append(ImportedCavity(**value))
    circuit = None
    if data.get("circuit") is not None:
        from .circuit import from_dict as circuit_from_dict
        try:
            circuit = circuit_from_dict(data["circuit"])
        except ValueError as exc:
            raise ProjectError(f"Invalid circuit: {exc}") from exc
    project = Project(name=data["name"], block=Block(**b), bores=bores, imported_cavities=imported, circuit=circuit)
    _require_valid(project)
    for bore in project.bores:
        bore.library_source = copy.deepcopy(bore.library_source)
    return project


def save_project(project: Project, path: str | Path) -> None:
    """Validate and atomically replace a project file after serialization succeeds."""
    destination = Path(path).resolve()
    data = to_dict(project)
    _verify_imported_sources(project)
    for cavity in data["imported_cavities"]:
        asset_path = Path(cavity["source_path"]).expanduser().resolve()
        try:
            cavity["source_path"] = os.path.relpath(asset_path, destination.parent)
        except ValueError:  # Different Windows drives cannot share relative paths.
            cavity["source_path"] = str(asset_path)
    content = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(content.encode("utf-8")) > MAX_PROJECT_BYTES:
        raise ProjectError("Project file exceeds the 16 MB limit; reduce the number or size of library and symbol snapshots.")
    temporary = destination.with_name(destination.name + f".{uuid4().hex}.tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def load_project(path: str | Path) -> Project:
    try:
        source = Path(path)
        if source.stat().st_size > MAX_PROJECT_BYTES:
            raise ProjectError("Project file exceeds the 16 MB limit.")
        def reject_constant(value: str):
            raise ProjectError(f"Invalid JSON numeric constant: {value}.")
        data = json.loads(source.read_text(encoding="utf-8-sig"), parse_constant=reject_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProjectError(f"Unable to read project JSON: {exc}") from exc
    project = from_dict(data)
    for cavity in project.imported_cavities:
        asset_path = Path(cavity.source_path)
        if not asset_path.is_absolute():
            cavity.source_path = str((source.resolve().parent / asset_path).resolve())
    _verify_imported_sources(project)
    return project


def _verify_imported_sources(project: Project) -> None:
    """File persistence never silently accepts a changed active CAD reference."""
    for cavity in project.imported_cavities:
        if not cavity.enabled:
            continue
        source = Path(cavity.source_path).expanduser().resolve()
        if not source.is_file():
            raise ProjectError(f"External cavity file is missing: {source}. Restore it or disable the feature before saving.")
        if source.stat().st_size > 250_000_000:
            raise ProjectError(f"External cavity file exceeds the 250 MB limit: {source}.")
        digest = hashlib.sha256()
        with source.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest().casefold() != cavity.source_sha256.casefold():
            raise ProjectError(f"External cavity file has changed (SHA256 mismatch): {source}. Review and re-import it before saving.")
