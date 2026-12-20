"""Exact capped sections used only to display an existing manifold solid.

The project and original BuildResult are never altered. Export and engineering
metrics should continue to use the original project/result, not this display.
"""

from __future__ import annotations

import math

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

from .geometry import BuildResult, GeometryError, _display_edges, _mesh, shape_volume
from .imported_models import CAD_LOCK
from .model import Block, Project, validate_project


def section_model(result: BuildResult, block: Block, axis: str, position_mm: float,
                  keep_positive: bool = False) -> BuildResult:
    """Clip a copied solid at X/Y/Z=position, including exact planar end caps.

    By default retain coordinates less than the plane. With keep_positive=True,
    retain coordinates greater than the plane. Endpoints are accepted: a full
    side produces an independent copy; an empty side raises a clear error.
    Disconnected but valid solid pieces are allowed in the returned display.
    """
    if not isinstance(result, BuildResult) or result.shape is None or result.shape.IsNull():
        raise GeometryError("A built solid is required before creating a section view.")
    block_errors = validate_project(Project(block=block))
    if block_errors:
        raise GeometryError("\n".join(block_errors))
    if not isinstance(axis, str) or axis.upper() not in ("X", "Y", "Z"):
        raise GeometryError("Section axis must be X, Y or Z.")
    if type(keep_positive) is not bool:
        raise GeometryError("Section side must be selected with a boolean flag.")
    if not isinstance(position_mm, (int, float)) or isinstance(position_mm, bool):
        raise GeometryError("Section position must be a finite millimetre coordinate.")
    try:
        position = float(position_mm)
    except (ValueError, OverflowError) as exc:
        raise GeometryError("Section position must be a finite millimetre coordinate.") from exc
    if not math.isfinite(position):
        raise GeometryError("Section position must be a finite millimetre coordinate.")
    axis_index = ("X", "Y", "Z").index(axis.upper())
    dimensions = (float(block.width), float(block.depth), float(block.height))
    limit = dimensions[axis_index]
    if not 0 <= position <= limit:
        raise GeometryError(f"Section position must lie between 0 and {limit:g} mm on the {axis.upper()} axis.")
    visible_length = limit - position if keep_positive else position
    if visible_length <= 1e-9:
        raise GeometryError("Section leaves no visible solid material; move the plane inward or reverse the visible side.")
    with CAD_LOCK:
        try:
            # Copy both topology and geometry, excluding existing mesh caches.
            # Meshing the section can then never update the original display.
            source = BRepBuilderAPI_Copy(result.shape, True, False).Shape()
            if not BRepCheck_Analyzer(source).IsValid():
                raise GeometryError("The original solid is invalid and cannot be sectioned.")
            full_side = (position == 0 and keep_positive) or (position == limit and not keep_positive)
            if full_side:
                clipped = source
            else:
                margin = max(1.0, max(dimensions) * 0.01)
                lower = [-margin] * 3
                upper = [value + margin for value in dimensions]
                if keep_positive:
                    lower[axis_index] = position
                else:
                    upper[axis_index] = position
                half_stock = BRepPrimAPI_MakeBox(gp_Pnt(*lower), *(upper[i] - lower[i] for i in range(3))).Shape()
                clipping = BRepAlgoAPI_Common(source, half_stock)
                clipping.SetNonDestructive(True)
                clipping.SetFuzzyValue(1e-7)
                clipping.Build()
                if not clipping.IsDone():
                    raise GeometryError("The CAD kernel could not create this section view.")
                clipped = clipping.Shape()
            solids = TopExp_Explorer(clipped, TopAbs_SOLID)
            if clipped.IsNull() or not solids.More():
                raise GeometryError("Section leaves no visible solid material; move the plane or reverse the visible side.")
            if not BRepCheck_Analyzer(clipped).IsValid():
                raise GeometryError("This section produced invalid display geometry. Move the plane away from a tangent surface.")
            volume = shape_volume(clipped)
            if not math.isfinite(volume) or volume <= 1e-9:
                raise GeometryError("Section leaves no visible solid material; move the plane or reverse the visible side.")
            stock_volume = math.prod(dimensions)
            return BuildResult(clipped, _mesh(clipped), _display_edges(clipped), volume,
                               max(0.0, stock_volume - volume))
        except GeometryError:
            raise
        except Exception as exc:
            raise GeometryError(f"Unable to create the section display: {exc}") from exc
