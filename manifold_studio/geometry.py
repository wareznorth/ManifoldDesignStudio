"""Exact OpenCascade solids, display tessellation, and engineering exports.

The design origin is the block's front-left-bottom corner. All input, output,
and OpenCascade coordinates use millimetres; volume is cubic millimetres.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Line
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.StlAPI import StlAPI_Writer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape

from .model import Bore, Project, ProjectError, effective_steps, validate_project
from .imported_models import CAD_LOCK


_KERNEL_LOCK = CAD_LOCK
_FUZZ = 1e-7


class GeometryError(ProjectError):
    """A validated specification could not produce a sound single solid."""


@dataclass
class BuildResult:
    shape: TopoDS_Shape
    triangles: np.ndarray
    edges: list[np.ndarray]
    volume: float
    removed_volume: float


def bore_axis(project: Project, bore: Bore) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return the entrance point and the unit vector directed into the block."""
    b = project.block
    axes = {
        "TOP": ((bore.u, bore.v, b.height), (0.0, 0.0, -1.0)),
        "BOTTOM": ((bore.u, bore.v, 0.0), (0.0, 0.0, 1.0)),
        "FRONT": ((bore.u, 0.0, bore.v), (0.0, 1.0, 0.0)),
        "BACK": ((bore.u, b.depth, bore.v), (0.0, -1.0, 0.0)),
        "LEFT": ((0.0, bore.u, bore.v), (1.0, 0.0, 0.0)),
        "RIGHT": ((b.width, bore.u, bore.v), (-1.0, 0.0, 0.0)),
    }
    try:
        return axes[bore.face]
    except (KeyError, TypeError) as exc:
        raise GeometryError(f"Unknown bore face {bore.face!r}.") from exc


def shape_volume(shape: TopoDS_Shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props, 1e-10, True, False)
    return float(props.Mass())


def _check_solid(shape: TopoDS_Shape) -> None:
    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise GeometryError("The cuts produced an invalid solid. Adjust coincident or tangent passages.")
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while explorer.More():
        count += 1
        explorer.Next()
    if count != 1:
        raise GeometryError(f"The cuts produced {count} separate solids; the manifold must remain one connected block.")


def _build_shape(project: Project) -> TopoDS_Shape:
    errors = validate_project(project)
    if errors:
        raise GeometryError("\n".join(errors))
    b = project.block
    try:
        shape = BRepPrimAPI_MakeBox(float(b.width), float(b.depth), float(b.height)).Shape()
        for bore in project.bores:
            if not bore.enabled:
                continue
            entrance, direction = bore_axis(project, bore)
            distance = 0.0
            steps = effective_steps(b, bore)
            for index, step in enumerate(steps):
                # Extra cutter length lies outside the stock. Interior shoulders
                # remain at their exact specified axial position.
                outside_start = 1e-5 if index == 0 else 0.0
                outside_end = 1e-5 if bore.through and index == len(steps) - 1 else 0.0
                radius = float(step.diameter / 2.0)
                end_radius = radius if step.end_diameter is None else float(step.end_diameter / 2.0)
                tapered = end_radius != radius
                slope = (end_radius - radius) / step.length
                if tapered and slope > 0:
                    outside_start = min(outside_start, radius / (2.0 * slope))
                start = [entrance[i] + direction[i] * (distance - outside_start) for i in range(3)]
                axis = gp_Ax2(gp_Pnt(*start), gp_Dir(*direction))
                cutter_length = float(step.length + outside_start + outside_end)
                if tapered:
                    # Extend the same cone outside the entrance, preserving the
                    # exact radius and slope at every interior axial position.
                    tool = BRepPrimAPI_MakeCone(
                        axis, radius - slope * outside_start,
                        end_radius + slope * outside_end, cutter_length,
                    ).Shape()
                else:
                    tool = BRepPrimAPI_MakeCylinder(axis, radius, cutter_length).Shape()
                operation = BRepAlgoAPI_Cut(shape, tool)
                operation.SetFuzzyValue(_FUZZ)
                operation.Build()
                if not operation.IsDone():
                    raise GeometryError(f"Could not cut {bore.name}, step {index + 1}.")
                shape = operation.Shape()
                distance += step.length
        if project.imported_cavities:
            from .imported_models import placed_shape
            for cavity in project.imported_cavities:
                if not cavity.enabled:
                    continue
                tool = placed_shape(project, cavity)
                operation = BRepAlgoAPI_Cut(shape, tool)
                operation.SetFuzzyValue(_FUZZ)
                operation.Build()
                if not operation.IsDone():
                    raise GeometryError(f"Could not cut the imported cavity {cavity.name}.")
                shape = operation.Shape()
        _check_solid(shape)
        volume = shape_volume(shape)
        stock_volume = b.width * b.depth * b.height
        if not math.isfinite(volume) or volume <= 0 or volume > stock_volume * (1.0 + 1e-9):
            raise GeometryError("The resulting solid has an invalid volume.")
        return shape
    except ProjectError:
        raise
    except Exception as exc:
        raise GeometryError(f"The CAD kernel could not build this design: {exc}") from exc


def _mesh(shape: TopoDS_Shape, deflection: float = 0.12) -> np.ndarray:
    mesher = BRepMesh_IncrementalMesh(shape, deflection, False, 0.25, False)
    mesher.Perform()
    if not mesher.IsDone():
        raise GeometryError("Unable to tessellate the solid for display/export.")
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    triangles: list[list[tuple[float, float, float]]] = []
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        location = TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, location)
        if mesh is None:
            raise GeometryError("A solid face has no triangulation.")
        transform = location.Transformation()
        points = [None] + [mesh.Node(i).Transformed(transform) for i in range(1, mesh.NbNodes() + 1)]
        for index in range(1, mesh.NbTriangles() + 1):
            a, b, c = mesh.Triangle(index).Get()
            if face.Orientation() == TopAbs_REVERSED:
                b, c = c, b
            triangles.append([(points[j].X(), points[j].Y(), points[j].Z()) for j in (a, b, c)])
        faces.Next()
    if not triangles:
        raise GeometryError("The solid produced an empty display mesh.")
    return np.asarray(triangles, dtype=np.float64).reshape((-1, 3, 3))


def _display_edges(shape: TopoDS_Shape) -> list[np.ndarray]:
    edges: list[np.ndarray] = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    seen = []
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        if any(edge.IsSame(other) for other in seen):
            explorer.Next()
            continue
        seen.append(edge)
        if not BRep_Tool.Degenerated_s(edge):
            curve = BRepAdaptor_Curve(edge)
            first, last = curve.FirstParameter(), curve.LastParameter()
            if math.isfinite(first) and math.isfinite(last):
                count = 2 if curve.GetType() == GeomAbs_Line else 65
                points = [curve.Value(float(t)) for t in np.linspace(first, last, count)]
                edges.append(np.asarray([(p.X(), p.Y(), p.Z()) for p in points], dtype=np.float64))
        explorer.Next()
    return edges


def build_model(project: Project) -> BuildResult:
    with _KERNEL_LOCK:
        shape = _build_shape(project)
        volume = shape_volume(shape)
        b = project.block
        return BuildResult(shape, _mesh(shape), _display_edges(shape), volume,
                           max(0.0, float(b.width * b.depth * b.height - volume)))


def _temporary_path(destination: Path) -> Path:
    return destination.with_name(f".{destination.stem}.{uuid4().hex}.tmp{destination.suffix}")


def export_step(project: Project, path: str | Path) -> None:
    """Rebuild and write a millimetre STEP solid; validate a readback before replacement."""
    destination = Path(path)
    temporary = _temporary_path(destination)
    with _KERNEL_LOCK:
        try:
            shape = _build_shape(project)
            Interface_Static.SetCVal_s("write.step.unit", "MM")
            writer = STEPControl_Writer()
            if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
                raise GeometryError("STEP transfer failed.")
            if writer.Write(str(temporary)) != IFSelect_RetDone:
                raise GeometryError("Unable to write STEP file.")
            reader = STEPControl_Reader()
            if reader.ReadFile(str(temporary)) != IFSelect_RetDone or reader.TransferRoots() < 1:
                raise GeometryError("STEP readback failed.")
            readback = reader.OneShape()
            _check_solid(readback)
            original_volume = shape_volume(shape)
            if not math.isclose(shape_volume(readback), original_volume, rel_tol=1e-7, abs_tol=1e-4):
                raise GeometryError("STEP readback volume differs from the design.")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def export_stl(project: Project, path: str | Path) -> None:
    """Rebuild the design and export a binary STL mesh with coordinates in mm."""
    destination = Path(path)
    temporary = _temporary_path(destination)
    with _KERNEL_LOCK:
        try:
            shape = _build_shape(project)
            _mesh(shape, deflection=0.06)
            writer = StlAPI_Writer()
            writer.ASCIIMode = False
            if not writer.Write(shape, str(temporary)):
                raise GeometryError("Unable to write STL file.")
            if not temporary.is_file() or temporary.stat().st_size < 84:
                raise GeometryError("STL export is empty.")
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def export_schedule(project: Project, path: str | Path) -> None:
    """Write the current bore schedule, including explicitly marked disabled bores."""
    errors = validate_project(project)
    if errors:
        raise GeometryError("\n".join(errors))
    # Imported source fingerprints and exact placement are checked even when
    # the requested deliverable is a schedule rather than a geometric format.
    if project.imported_cavities:
        with _KERNEL_LOCK:
            _build_shape(project)
    destination = Path(path)
    temporary = _temporary_path(destination)
    try:
        with temporary.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["bore_id", "name", "face", "u_mm", "v_mm", "step", "diameter_mm",
                             "start_depth_mm", "end_depth_mm", "length_mm", "through", "enabled",
                             "end_diameter_mm", "library_source_id", "library_vendor", "library_cavity_name",
                             "library_units", "library_source_json", "feature_kind", "asset_path",
                             "asset_sha256", "asset_source_kind", "asset_frame_json"])
            for bore in project.bores:
                start = 0.0
                source = bore.library_source or {}
                source_json = json.dumps(source, ensure_ascii=False, sort_keys=True, allow_nan=False) if source else ""
                for index, step in enumerate(effective_steps(project.block, bore), start=1):
                    end = start + step.length
                    end_diameter = step.diameter if step.end_diameter is None else step.end_diameter
                    writer.writerow([bore.id, bore.name, bore.face, f"{bore.u:.9g}", f"{bore.v:.9g}",
                                     index, f"{step.diameter:.9g}", f"{start:.9g}", f"{end:.9g}",
                                     f"{step.length:.9g}", bore.through, bore.enabled,
                                     f"{end_diameter:.9g}", source.get("id", ""), source.get("manufacturer", source.get("vendor", "")),
                                     source.get("name", source.get("cavity_name", "")),
                                     source.get("units", source.get("source_units", "")), source_json,
                                     "bore", "", "", "", ""])
                    start = end
            for cavity in project.imported_cavities:
                source_json = json.dumps(asdict(cavity), ensure_ascii=False, sort_keys=True, allow_nan=False)
                frame_json = json.dumps({"origin_mm": cavity.source_origin, "inward_axis": cavity.source_axis,
                                         "u_direction": cavity.source_u, "rotation_degrees": cavity.rotation_degrees,
                                         "reference_box_mm": cavity.reference_box}, allow_nan=False, sort_keys=True)
                writer.writerow([cavity.id, cavity.name, cavity.face, f"{cavity.u:.9g}", f"{cavity.v:.9g}",
                                 "CAD", "", "", "", "", cavity.allow_breakthrough, cavity.enabled, "",
                                 cavity.source_sha256, "", cavity.name, "mm", source_json, "imported_step",
                                 cavity.source_path, cavity.source_sha256, cavity.source_kind, frame_json])
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
