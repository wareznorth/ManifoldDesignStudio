"""Exact checks for an explicitly positioned straight cylindrical passage.

An overlap is geometric evidence only. Imported STEP solids do not identify
hydraulic port working regions, intended circuits, or acceptable flow areas.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopoDS import TopoDS_Compound, TopoDS_Shape

from . import geometry, model
from .imported_models import CAD_LOCK, placed_shape


_DISTANCE_TOLERANCE = 1e-7
_VOLUME_TOLERANCE = 1e-7


class PassageError(geometry.GeometryError):
    """Invalid passage or a proposed cut that cannot change a valid manifold."""

    def __init__(self, message, contacts=()):
        super().__init__(message)
        self.contacts = tuple(contacts)


@dataclass(frozen=True)
class PassageContact:
    feature_id: str
    feature_name: str
    kind: str
    status: str
    common_volume_mm3: float
    distance_mm: float


@dataclass
class PassageAnalysis:
    project: model.Project
    bore: model.Bore
    build_result: geometry.BuildResult
    contacts: tuple[PassageContact, ...]
    removed_volume_mm3: float

    @property
    def intersections(self):
        return tuple(contact for contact in self.contacts if contact.status == "intersects")

    @property
    def touches(self):
        return tuple(contact for contact in self.contacts if contact.status == "touches")


def _candidate(project, bore):
    errors = model.validate_project(project)
    if errors:
        raise PassageError("\n".join(errors))
    if not isinstance(bore, model.Bore):
        raise PassageError("A passage must be a parametric Bore.")
    if not bore.enabled:
        raise PassageError("The new passage must be enabled.")
    if (not isinstance(bore.steps, list) or len(bore.steps) != 1
            or not isinstance(bore.steps[0], model.Step)
            or bore.steps[0].end_diameter not in (None, bore.steps[0].diameter)):
        raise PassageError("A passage requires one cylindrical step with a flat full-diameter end.")
    candidate = copy.deepcopy(project)
    copied_bore = copy.deepcopy(bore)
    candidate.bores.append(copied_bore)
    errors = model.validate_project(candidate)
    if errors:
        raise PassageError("\n".join(errors))
    return candidate, copied_bore


def _common(first: TopoDS_Shape, second: TopoDS_Shape) -> TopoDS_Shape:
    operation = BRepAlgoAPI_Common(first, second)
    # Keep the kernel's ordinary geometric tolerance: inflating the tools
    # could turn a zero-width touch into a misleading open-volume result.
    operation.Build()
    if not operation.IsDone():
        raise PassageError("The CAD kernel could not determine passage intersections.")
    return operation.Shape()


def _volume(shape):
    value = 0.0 if shape.IsNull() else geometry.shape_volume(shape)
    if not math.isfinite(value) or value < -_VOLUME_TOLERANCE:
        raise PassageError("The passage check produced an invalid overlap volume.")
    return max(0.0, value)


def _bore_cutter(project, bore):
    """Build the exact nominal envelope inside the entry/exit planes.

    Steps occupy disjoint axial intervals, so a compound represents their
    volume union without extra fusing or introduction of an exterior drill tip.
    """
    entrance, direction = geometry.bore_axis(project, bore)
    builder, compound = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(compound)
    distance = 0.0
    for step in model.effective_steps(project.block, bore):
        start = [entrance[index] + direction[index] * distance for index in range(3)]
        axis = gp_Ax2(gp_Pnt(*start), gp_Dir(*direction))
        radius = float(step.diameter / 2)
        end_radius = radius if step.end_diameter is None else float(step.end_diameter / 2)
        if radius == end_radius:
            shape = BRepPrimAPI_MakeCylinder(axis, radius, float(step.length)).Shape()
        else:
            shape = BRepPrimAPI_MakeCone(axis, radius, end_radius, float(step.length)).Shape()
        builder.Add(compound, shape)
        distance += step.length
    return compound


def _contacts(project, passage, stock):
    contacts = []
    features = [("bore", feature) for feature in project.bores]
    features.extend(("imported", feature) for feature in project.imported_cavities)
    for kind, feature in features:
        if not feature.enabled:
            continue
        # The final stock clip matters for allowed-breakthrough STEP tools:
        # proximity outside the manifold must never count as a connection.
        tool = _bore_cutter(project, feature) if kind == "bore" else _common(stock, placed_shape(project, feature))
        common_volume = _volume(_common(passage, tool))
        if common_volume > _VOLUME_TOLERANCE:
            status, distance = "intersects", 0.0
        else:
            proximity = BRepExtrema_DistShapeShape(passage, tool)
            proximity.Perform()
            if not proximity.IsDone() or not math.isfinite(proximity.Value()):
                raise PassageError(f"Unable to measure the passage against {feature.name}.")
            distance = max(0.0, float(proximity.Value()))
            status = "touches" if distance <= _DISTANCE_TOLERANCE else "separate"
        contacts.append(PassageContact(feature.id, feature.name, kind, status, common_volume, distance))
    return tuple(contacts)


def passage_contacts(project: model.Project, bore: model.Bore):
    """Return geometry-only contact diagnostics, without committing any cut.

    This can identify a tangent-only contact even when the eventual manifold
    cut would be invalid and therefore cannot be accepted by analyze_passage.
    """
    _candidate(project, bore)
    try:
        with CAD_LOCK:
            b = project.block
            stock = BRepPrimAPI_MakeBox(float(b.width), float(b.depth), float(b.height)).Shape()
            passage = _bore_cutter(project, bore)
            return _contacts(project, passage, stock)
    except model.ProjectError:
        raise
    except Exception as exc:
        raise PassageError(f"Unable to check passage intersections: {exc}") from exc


def analyze_passage(project: model.Project, bore: model.Bore) -> PassageAnalysis:
    """Check contacts and build one validated candidate, leaving inputs intact.

    Run on explicit Check/Apply actions rather than pointer movement. Enabled
    external assets are fingerprinted by the ordinary build/placement paths.
    A flat-ended depth is a nominal geometric model, not a drill-tip or tooling
    specification; overlaps do not establish correct hydraulic port routing.
    """
    candidate, copied_bore = _candidate(project, bore)
    contacts = ()
    try:
        with CAD_LOCK:
            b = project.block
            stock = BRepPrimAPI_MakeBox(float(b.width), float(b.depth), float(b.height)).Shape()
            passage = _bore_cutter(project, copied_bore)
            contacts = _contacts(project, passage, stock)
            before = geometry._build_shape(project)
            new_volume = _volume(_common(passage, before))
            if new_volume <= _VOLUME_TOLERANCE:
                raise PassageError("This passage removes no new material; it is already contained in existing openings.", contacts)
            try:
                result = geometry.build_model(candidate)
            except model.ProjectError as exc:
                raise PassageError(str(exc), contacts) from exc
            return PassageAnalysis(candidate, copied_bore, result, contacts, new_volume)
    except PassageError:
        raise
    except model.ProjectError:
        raise
    except Exception as exc:
        raise PassageError(f"Unable to check or build the passage: {exc}", contacts) from exc
