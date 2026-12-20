"""Prepared cutter outlines for mouse placement, without per-motion CAD work."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math

import numpy as np

from . import model


def target_frame(block, face, u, v):
    """Use the same right-handed inward frame as exact STEP placement."""
    from .geometry import bore_axis
    origin, inward = bore_axis(model.Project(block=block), model.Bore("Preview", face, u, v, []))
    x = np.array((0., 1., 0.) if face in ("LEFT", "RIGHT") else (1., 0., 0.))
    z = np.asarray(inward)
    return np.asarray(origin), np.array((x, np.cross(z, x), z))


@dataclass
class PlacementPreview:
    feature: model.Bore | model.ImportedCavity
    edges: list[np.ndarray]
    bounds: tuple[float, ...] | None = None

    @classmethod
    def create(cls, block, feature):
        feature = copy.deepcopy(feature)
        if isinstance(feature, model.ImportedCavity):
            from .imported_models import prepare_reviewed_cutter, shape_bounds
            from .geometry import _display_edges
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
            from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

            cutter = prepare_reviewed_cutter(feature)
            rotation = gp_Trsf()
            rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(feature.rotation_degrees % 360))
            cutter = BRepBuilderAPI_Transform(cutter, rotation, True).Shape()
            return cls(feature, _display_edges(cutter), shape_bounds(cutter))
        return cls(feature, [])

    def local_edges(self, block, face):
        if isinstance(self.feature, model.ImportedCavity):
            return self.edges
        edges = []
        depth = 0.
        theta = np.linspace(0, math.tau, 65)
        for step in model.effective_steps(block, self.feature_at(face, 0, 0)):
            r0 = step.diameter / 2
            r1 = (step.end_diameter if step.end_diameter is not None else step.diameter) / 2
            for radius, z in ((r0, depth), (r1, depth + step.length)):
                edges.append(np.column_stack((radius * np.cos(theta), radius * np.sin(theta), np.full_like(theta, z))))
            for angle in (0, math.pi / 2, math.pi, math.pi * 1.5):
                edges.append(np.array(((r0 * math.cos(angle), r0 * math.sin(angle), depth),
                                       (r1 * math.cos(angle), r1 * math.sin(angle), depth + step.length))))
            depth += step.length
        return edges

    def feature_at(self, face, u, v):
        feature = copy.copy(self.feature)
        feature.face, feature.u, feature.v = face, float(u), float(v)
        return feature

    def world_edges(self, block, face, u, v):
        origin, frame = target_frame(block, face, u, v)
        return [np.asarray(edge) @ frame + origin for edge in self.local_edges(block, face)]

    def error_at(self, block, face, u, v):
        """Fast fit check only; the final click still builds the exact candidate."""
        feature = self.feature_at(face, u, v)
        imported = isinstance(feature, model.ImportedCavity)
        candidate = model.Project(block=block, imported_cavities=[feature] if imported else [], bores=[] if imported else [feature])
        errors = model.validate_project(candidate)
        if errors:
            return errors[0]
        if imported:
            origin, frame = target_frame(block, face, u, v)
            low, high = np.array(self.bounds[:3]), np.array(self.bounds[3:])
            corners = np.array([[x, y, z] for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]) @ frame + origin
            axes = (0, 1) if face in ("TOP", "BOTTOM") else (0, 2) if face in ("FRONT", "BACK") else (1, 2)
            dimensions = (block.width, block.depth, block.height)
            for axis in axes:
                if corners[:, axis].min() <= 1e-6 or corners[:, axis].max() >= dimensions[axis] - 1e-6:
                    return "Cavity reaches a stock side face. Move it inward."
            thickness = model.face_dimensions(block, face)[2]
            if high[2] >= thickness - 1e-6 and not feature.allow_breakthrough:
                return f"Cavity needs {high[2]:g} mm depth; this face has {thickness:g} mm. Choose a thicker face."
        return ""
