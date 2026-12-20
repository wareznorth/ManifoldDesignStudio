"""Native Open CASCADE display presentations, isolated from the editable solid.

Only a private topology copy is triangulated for rendering. The manifold's
canonical shape, its export mesh, and project data remain untouched.
"""
from __future__ import annotations

import math
from collections import Counter

from OCP.AIS import AIS_ColoredShape
from OCP.Aspect import Aspect_TOL_SOLID
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GeomAbs import GeomAbs_C0, GeomAbs_Plane
from OCP.Graphic3d import Graphic3d_MaterialAspect, Graphic3d_NOM_ALUMINIUM
from OCP.Prs3d import Prs3d_IsoAspect, Prs3d_LineAspect
from OCP.Quantity import Quantity_Color, Quantity_TOC_sRGB
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.V3d import V3d_AmbientLight, V3d_DirectionalLight
from OCP.gp import gp_Dir

from .imported_models import CAD_LOCK


LINEAR_DEFLECTION_MM = 0.045
ANGULAR_DEFLECTION_RAD = 0.12
PLANE_TOLERANCE_MM = 1e-5

BODY_COLOR = (0.68, 0.70, 0.73)
CAP_COLOR = (0.83, 0.57, 0.29)
INTERNAL_COLOR = (0.12, 0.56, 0.74)
EDGE_COLOR = (0.10, 0.14, 0.19)
XRAY_TRANSPARENCY = {"stock": 0.94, "internal": 0.45, "cap": 0.35}


def _color(rgb):
    # Palette values describe on-screen sRGB colors. OCCT stores linear light;
    # treating these values as linear made the aluminum nearly white.
    return Quantity_Color(*rgb, Quantity_TOC_sRGB)


def configure_lighting(viewer):
    """Use a restrained, camera-relative studio rig for readable CAD surfaces.

    Both directional lights follow the camera, so a freely rolled SpaceMouse
    view keeps useful highlights and cavity contrast. The off-axis key avoids
    the flat, bright front faces produced by a single frontal headlight.
    """
    viewer.SetLightOff()
    for old in tuple(viewer.DefinedLights()):
        viewer.DelLight(old)
    ambient = V3d_AmbientLight(_color((0.99, 0.99, 0.99)))
    ambient.SetName("Studio ambient")
    ambient.SetIntensity(0.18)
    key = V3d_DirectionalLight(gp_Dir(0.45, -0.65, -1.0), _color((1.0, 0.995, 0.985)), True)
    key.SetName("Studio key")
    key.SetIntensity(0.60)
    key.SetSmoothAngle(0.18)
    fill = V3d_DirectionalLight(gp_Dir(-0.7, 0.15, -1.0), _color((0.96, 0.98, 1.0)), True)
    fill.SetName("Studio fill")
    fill.SetIntensity(0.22)
    fill.SetSmoothAngle(0.3)
    lights = (ambient, key, fill)
    for light in lights:
        viewer.AddLight(light)
        viewer.SetLightOn(light)
    return lights


def _bounds(minimum, maximum):
    try:
        low, high = tuple(map(float, minimum)), tuple(map(float, maximum))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Display bounds require finite three-dimensional limits.") from exc
    if (len(low) != 3 or len(high) != 3
            or not all(math.isfinite(x) for x in (*low, *high))
            or any(a >= b for a, b in zip(low, high))):
        raise ValueError("Display bounds require positive finite dimensions.")
    return low, high


def _cap(cap_plane):
    if cap_plane is None:
        return None
    try:
        axis, position = cap_plane
        axis = str(axis).upper()
        position = float(position)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("A section cap requires an axis and finite position.") from exc
    if axis not in ("X", "Y", "Z") or not math.isfinite(position):
        raise ValueError("A section cap requires an axis and finite position.")
    return "XYZ".index(axis), position


def _faces(shape):
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        yield TopoDS.Face_s(explorer.Current())
        explorer.Next()


def _face_kind(face, low, high, cap):
    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() != GeomAbs_Plane:
        return "internal"
    plane = surface.Plane()
    normal, point = plane.Axis().Direction(), plane.Location()
    values = (normal.X(), normal.Y(), normal.Z())
    for axis, component in enumerate(values):
        if (abs(abs(component) - 1.0) > 1e-10
                or any(abs(value) > 1e-10 for i, value in enumerate(values) if i != axis)):
            continue
        position = point.Coord(axis + 1)
        if cap is not None and axis == cap[0] and abs(position - cap[1]) <= PLANE_TOLERANCE_MM:
            return "cap"
        if min(abs(position - low[axis]), abs(position - high[axis])) <= PLANE_TOLERANCE_MM:
            return "stock"
    return "internal"


def face_style_counts(shape, minimum, maximum, cap_plane=None):
    """Count exact B-rep faces by inspection role, without creating a mesh."""
    low, high = _bounds(minimum, maximum)
    cap = _cap(cap_plane)
    with CAD_LOCK:
        counts = Counter(_face_kind(face, low, high, cap) for face in _faces(shape))
    return {kind: counts[kind] for kind in ("stock", "internal", "cap")}


def build_presentation(shape, minimum, maximum, cap_plane=None, mode="Solid", show_edges=True):
    """Create a shaded native AIS object with CAD edges and per-face inspection styles.

    The returned object's Shape() is a display-only topology copy. Call this on
    model/style changes, never for camera movement. Open CASCADE supplies analytic
    surface normals and the viewer supplies smooth per-fragment lighting.
    """
    low, high = _bounds(minimum, maximum)
    cap = _cap(cap_plane)
    if mode not in ("Solid", "X-ray", "Section"):
        raise ValueError("Unknown CAD presentation mode.")
    if not isinstance(shape, TopoDS_Shape) or shape.IsNull():
        raise ValueError("A nonempty CAD shape is required for display.")
    with CAD_LOCK:
        # Copy topology but share read-only analytic geometry. Omitting source
        # triangulations prevents finer display meshing from changing exports.
        display_shape = BRepBuilderAPI_Copy(shape, False, False).Shape()
        mesh = BRepMesh_IncrementalMesh(display_shape, LINEAR_DEFLECTION_MM, False,
                                      ANGULAR_DEFLECTION_RAD, False)
        if not mesh.IsDone():
            raise RuntimeError("Open CASCADE could not triangulate the display shape.")
        presentation = AIS_ColoredShape(display_shape)
        presentation.SetDisplayMode(1)
        material = Graphic3d_MaterialAspect(Graphic3d_NOM_ALUMINIUM)
        material.SetShininess(0.32)
        material.SetSpecularColor(_color((0.50, 0.51, 0.52)))
        presentation.SetMaterial(material)
        presentation.SetColor(_color(BODY_COLOR))
        drawer = presentation.Attributes()
        diagonal = math.sqrt(sum((b - a) ** 2 for a, b in zip(low, high)))
        drawer.SetDeviationCoefficient(LINEAR_DEFLECTION_MM / diagonal)
        drawer.SetDeviationAngle(ANGULAR_DEFLECTION_RAD)
        drawer.SetMaximalChordialDeviation(LINEAR_DEFLECTION_MM)
        drawer.SetFaceBoundaryDraw(bool(show_edges))
        drawer.SetFaceBoundaryUpperContinuity(GeomAbs_C0)
        drawer.SetFaceBoundaryAspect(Prs3d_LineAspect(_color(EDGE_COLOR), Aspect_TOL_SOLID, 1.0))
        drawer.SetIsoOnPlane(False)
        drawer.SetIsoOnTriangulation(False)
        drawer.SetUIsoAspect(Prs3d_IsoAspect(_color(EDGE_COLOR), Aspect_TOL_SOLID, 1.0, 0))
        drawer.SetVIsoAspect(Prs3d_IsoAspect(_color(EDGE_COLOR), Aspect_TOL_SOLID, 1.0, 0))
        for face in _faces(display_shape):
            kind = _face_kind(face, low, high, cap)
            if kind == "cap":
                presentation.SetCustomColor(face, _color(CAP_COLOR))
            elif mode == "X-ray" and kind == "internal":
                presentation.SetCustomColor(face, _color(INTERNAL_COLOR))
            if mode == "X-ray":
                presentation.SetCustomTransparency(face, XRAY_TRANSPARENCY[kind])
        return presentation
