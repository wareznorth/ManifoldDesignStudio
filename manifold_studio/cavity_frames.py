"""Conservative geometric suggestions for stock-with-cavity STEP entry frames.

Suggestions are derived from the supplied solid, never from a filename, catalog
name or hash. A caller must still show the frame and obtain the user's review.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_OUT, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

from .imported_models import CAD_LOCK, ImportedModelInfo, prepare_cutter, shape_bounds


_TOLERANCE_MM = 1e-5


@dataclass(frozen=True)
class FrameSuggestion:
    origin: tuple[float, float, float]
    axis: tuple[float, float, float]
    u: tuple[float, float, float]
    reference_box: tuple[float, float, float, float, float, float]
    source_kind: str = "cavity_block"
    confidence: float = 0.9
    summary: str = ""
    requires_review: bool = True

    @property
    def source_origin(self):
        return self.origin

    @property
    def source_axis(self):
        return self.axis

    @property
    def source_u(self):
        return self.u


def _solids(shape):
    result = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_SOLID, result)
    return result.Extent()


def _one_mouth_component(faces) -> bool:
    """Allow split cap faces, but reject separate openings on the same plane."""
    if not faces:
        return False
    all_edges = TopTools_IndexedMapOfShape()
    edge_sets = []
    for face in faces:
        edges = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(face, TopAbs_EDGE, edges)
        edge_sets.append({all_edges.Add(edges.FindKey(index)) for index in range(1, edges.Extent()+1)})
    reached, pending = {0}, [0]
    while pending:
        current = pending.pop()
        for index in range(len(faces)):
            if index not in reached and edge_sets[current].intersection(edge_sets[index]):
                reached.add(index)
                pending.append(index)
    return len(reached) == len(faces)


def suggest_stock_cavity_frame(info: ImportedModelInfo) -> FrameSuggestion | None:
    """Suggest a reviewed frame only for one connected blind stock void.

    The void must open on exactly one stock-box face, have one connected mouth,
    and admit a real inward/outward probe at its mouth's area centroid. A high
    geometric-match score is not an OEM datum or manufacturing certification.
    Ambiguous, unsupported or numerically invalid models simply return None.
    """
    if not isinstance(info, ImportedModelInfo) or info.solid_count != 1:
        return None
    with CAD_LOCK:
        try:
            if info.shape is None or info.shape.IsNull() or _solids(info.shape) != 1 or not BRepCheck_Analyzer(info.shape).IsValid():
                return None
            stock = tuple(float(value) for value in info.bounds_mm)
            if len(stock) != 6 or not all(math.isfinite(value) for value in stock):
                return None
            actual = shape_bounds(info.shape)
            if any(abs(actual[index]-stock[index]) > _TOLERANCE_MM for index in range(6)):
                return None
            cutter = prepare_cutter(info, "cavity_block", stock)
            if _solids(cutter) != 1 or not BRepCheck_Analyzer(cutter).IsValid():
                return None
            bounds = shape_bounds(cutter)
            if any(bounds[i] < stock[i]-_TOLERANCE_MM or bounds[i+3] > stock[i+3]+_TOLERANCE_MM for i in range(3)):
                return None
            touches = [(axis,side) for axis in range(3) for side in (0,1)
                       if abs(bounds[axis+3*side]-stock[axis+3*side]) <= _TOLERANCE_MM]
            if len(touches) != 1:
                return None
            axis_index, side = touches[0]
            plane = stock[axis_index+3*side]
            inward = tuple(float((1 if side == 0 else -1) if i == axis_index else 0) for i in range(3))
            depth = bounds[axis_index+3]-plane if side == 0 else plane-bounds[axis_index]
            entry_offset = bounds[axis_index]-plane if side == 0 else plane-bounds[axis_index+3]
            if abs(entry_offset) > _TOLERANCE_MM or depth <= _TOLERANCE_MM:
                return None
            cap_faces = []
            explorer = TopExp_Explorer(cutter, TopAbs_FACE)
            while explorer.More():
                face = TopoDS.Face_s(explorer.Current())
                face_bounds = shape_bounds(face)
                if max(abs(face_bounds[axis_index]-plane),abs(face_bounds[axis_index+3]-plane)) <= _TOLERANCE_MM:
                    cap_faces.append(face)
                explorer.Next()
            if not _one_mouth_component(cap_faces):
                return None
            total_area, weighted = 0.0, [0.0,0.0,0.0]
            for face in cap_faces:
                properties = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face,properties,1e-10,False)
                area = float(properties.Mass())
                center = properties.CentreOfMass()
                coordinates = (center.X(),center.Y(),center.Z())
                if not math.isfinite(area) or area <= 1e-12 or not all(math.isfinite(v) for v in coordinates):
                    return None
                total_area += area
                for index,value in enumerate(coordinates):
                    weighted[index] += area*value
            origin = [value/total_area for value in weighted]
            origin[axis_index] = plane
            # Use the same scale as exact placement validation; a suggestion
            # should already pass those geometric entry checks.
            probe_depth = max(1e-5,min(1e-3,max(bounds[i+3]-bounds[i] for i in range(3))*1e-5))
            ahead = gp_Pnt(*(origin[i]+inward[i]*probe_depth for i in range(3)))
            behind = gp_Pnt(*(origin[i]-inward[i]*probe_depth for i in range(3)))
            if BRepClass3d_SolidClassifier(cutter,ahead,1e-7).State() != TopAbs_IN:
                return None
            if BRepClass3d_SolidClassifier(cutter,behind,1e-7).State() != TopAbs_OUT:
                return None
            u = (0.0,1.0,0.0) if axis_index == 0 else (1.0,0.0,0.0)
            face_name = ("+" if side else "−") + "XYZ"[axis_index]
            return FrameSuggestion(tuple(origin),inward,u,stock,summary=(
                f"One connected blind cavity opens only on the source {face_name} stock face. "
                "The proposed entry is the opening's area centroid. Review the preview before confirming this frame."
            ))
        except Exception:
            return None
