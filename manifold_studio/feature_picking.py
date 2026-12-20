"""Pick visible cavity mouths from prepared, source-accurate entry footprints.

The picker itself performs no file reads or CAD work. Imported entry polygons
are prepared separately and reused when a feature moves or rotates.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from . import model
from .mouse_placement import FaceHit, pick_face


@dataclass(frozen=True)
class FeatureHit:
    feature_id: str
    hit: FaceHit


def _inside_loop(point, polygon, tolerance=1e-7):
    a = np.asarray(polygon, dtype=float)
    if len(a) < 3:
        return False
    b = np.roll(a, -1, axis=0)
    delta = b - a
    length_squared = np.einsum("ij,ij->i", delta, delta)
    fraction = np.clip(np.einsum("ij,ij->i", point - a, delta) / np.maximum(length_squared, 1e-30), 0, 1)
    closest = a + fraction[:, None] * delta
    if np.any(np.linalg.norm(closest - point, axis=1) <= tolerance):
        return True
    crossings = (a[:, 1] > point[1]) != (b[:, 1] > point[1])
    denominator = np.where(crossings, delta[:, 1], 1.)
    x_at_y = a[:, 0] + (point[1] - a[:, 1]) * delta[:, 0] / denominator
    return bool(np.count_nonzero(crossings & (point[0] < x_at_y)) % 2)


@dataclass(frozen=True)
class MouthFootprint:
    """Union of planar cap faces; each face uses even/odd wire containment."""
    faces: tuple[tuple[np.ndarray, ...], ...]

    def contains(self, x, y):
        point = np.array((float(x), float(y)))
        if not np.isfinite(point).all():
            return False
        return any(sum(_inside_loop(point, loop) for loop in face) % 2 for face in self.faces)


def _entry_footprint(cavity):
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from .imported_models import CAD_LOCK, ImportedModelError, prepare_reviewed_cutter, shape_bounds

    caps = []
    with CAD_LOCK:
        shape = prepare_reviewed_cutter(cavity)
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        while faces.More():
            face = TopoDS.Face_s(faces.Current())
            bounds = shape_bounds(face)
            # Inspect positions, not surface type: Sun's flat cap may be a
            # B-spline surface rather than GeomAbs_Plane.
            if abs(bounds[2]) <= 1e-5 and abs(bounds[5]) <= 1e-5:
                loops = []
                wires = TopExp_Explorer(face, TopAbs_WIRE)
                while wires.More():
                    wire = TopoDS.Wire_s(wires.Current())
                    walker = BRepTools_WireExplorer(wire, face)
                    points = []
                    while walker.More():
                        edge = TopoDS.Edge_s(walker.Current())
                        if not BRep_Tool.Degenerated_s(edge):
                            curve = BRepAdaptor_Curve(edge)
                            first, last = curve.FirstParameter(), curve.LastParameter()
                            if not all(math.isfinite(t) for t in (first, last)):
                                raise ImportedModelError("The cavity mouth has an unbounded edge.")
                            count = 2 if curve.GetType() == GeomAbs_Line else 129
                            parameters = np.linspace(first, last, count)
                            if edge.Orientation() == TopAbs_REVERSED:
                                parameters = parameters[::-1]
                            values = [curve.Value(float(t)) for t in parameters]
                            points.extend((point.X(), point.Y()) for point in values[:-1])
                        walker.Next()
                    if len(points) >= 3:
                        polygon = np.asarray(points, dtype=float)
                        polygon.setflags(write=False)
                        loops.append(polygon)
                    wires.Next()
                if loops:
                    caps.append(tuple(loops))
            faces.Next()
    if not caps:
        raise ImportedModelError("The cavity has no planar mouth cap available for mouse selection. Use the feature list to select it.")
    return MouthFootprint(tuple(caps))


class ImportedMouthCache:
    def __init__(self):
        self._cache = {}
        self.errors = {}

    @staticmethod
    def _key(cavity):
        return (cavity.source_path, cavity.source_sha256, cavity.source_kind,
                tuple(cavity.source_origin), tuple(cavity.source_axis), tuple(cavity.source_u),
                tuple(cavity.reference_box) if cavity.reference_box is not None else None,
                cavity.frame_confirmed)

    def prepare(self, project):
        """Return active imported footprints, reusing unchanged source frames."""
        result, self.errors = {}, {}
        for cavity in project.imported_cavities:
            if not cavity.enabled:
                continue
            try:
                key = self._key(cavity)
                if key not in self._cache:
                    self._cache[key] = _entry_footprint(cavity)
                result[cavity.id] = self._cache[key]
            except Exception as exc:
                self.errors[cavity.id] = str(exc)
        # Keep at most the sources used by this committed project. Moving or
        # rotating features reuses entries; deleting assets releases their data.
        active = {self._key(cavity) for cavity in project.imported_cavities if cavity.enabled}
        self._cache = {key: footprint for key, footprint in self._cache.items() if key in active}
        return result


def pick_feature(project, camera, position, imported_footprints=None, selected_id=None):
    """Pick a visible mouth; first-step diameter defines a parametric entrance.

    Arc footprints use 128 segments per source edge, matching the visible mouth
    closely while keeping pointer interaction independent of OpenCascade.
    """
    hit = pick_face(project.block, camera, position)
    if hit is None:
        return None
    imported_footprints = imported_footprints or {}
    candidates = []
    for index, feature in enumerate([*project.bores, *project.imported_cavities]):
        if not feature.enabled or feature.face != hit.face:
            continue
        dx, dy = hit.u - feature.u, hit.v - feature.v
        if isinstance(feature, model.Bore):
            inside = bool(feature.steps and dx * dx + dy * dy <= (feature.steps[0].diameter / 2) ** 2 + 1e-10)
        else:
            footprint = imported_footprints.get(feature.id)
            if footprint is None:
                continue
            # target_frame's second tangential axis may oppose world V.
            dy *= -1 if hit.face in ("TOP", "FRONT", "RIGHT") else 1
            angle = math.radians(feature.rotation_degrees % 360)
            c, s = math.cos(angle), math.sin(angle)
            inside = footprint.contains(c * dx + s * dy, -s * dx + c * dy)
        if inside:
            candidates.append((feature.id != selected_id, dx * dx + dy * dy, index, feature.id))
    if not candidates:
        return None
    return FeatureHit(min(candidates)[3], hit)
