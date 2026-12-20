"""Exact, local STEP cavity assets and reviewed source-to-stock placement.

Source files stay external. Project references carry a SHA256 fingerprint and
an explicit millimetre entry frame; no downloaded model is bundled by this code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
from pathlib import Path
import threading

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TColStd import TColStd_SequenceOfAsciiString
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_IN, TopAbs_ON, TopAbs_OUT, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.TopTools import TopTools_IndexedMapOfShape

from .model import ImportedCavity, Project, ProjectError, validate_project


CAD_LOCK = threading.RLock()
_TOLERANCE = 1e-6


class ImportedModelError(ProjectError):
    pass


@dataclass
class ImportedModelInfo:
    path: str
    sha256: str
    shape: TopoDS_Shape
    bounds_mm: tuple[float, float, float, float, float, float]
    volume_mm3: float
    source_units: list[str]
    solid_count: int
    warnings: list[str] = field(default_factory=list)


def _volume(shape: TopoDS_Shape) -> float:
    props = GProp_GProps()
    # Adaptive integration is required for STEP files whose circular and planar
    # surfaces were exported as B-splines. Fixed quadrature can be inaccurate.
    BRepGProp.VolumeProperties_s(shape, props, 1e-10, True, False)
    return float(props.Mass())


def shape_bounds(shape: TopoDS_Shape) -> tuple[float, float, float, float, float, float]:
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    if bounds.IsVoid() or bounds.IsOpen():
        raise ImportedModelError("The STEP solid has no finite bounding box.")
    result = tuple(float(value) for value in bounds.Get())
    if not all(math.isfinite(value) for value in result):
        raise ImportedModelError("The STEP solid has nonfinite coordinates.")
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _solid_list(shape):
    explorer = TopExp_Explorer(shape, TopAbs_SOLID)
    solids = []
    while explorer.More():
        solid = TopoDS.Solid_s(explorer.Current())
        if not any(solid.IsSame(other) for other in solids):
            solids.append(solid)
        explorer.Next()
    return solids


def _topology_count(shape, kind) -> int:
    shapes = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, shapes)
    return shapes.Extent()


def inspect_step(path: str | Path, expected_sha256: str | None = None) -> ImportedModelInfo:
    """Read a sole valid STEP solid in mm; reject meshes and ambiguous assemblies."""
    source = Path(path).expanduser().resolve()
    if source.suffix.casefold() not in (".step", ".stp"):
        raise ImportedModelError("Choose a STEP solid (.step or .stp); mesh formats are not supported as exact cavities.")
    if not source.is_file():
        raise ImportedModelError(f"External cavity file is missing: {source}. Restore it or update the feature's source reference.")
    if source.stat().st_size > 250_000_000:
        raise ImportedModelError("The STEP file exceeds the 250 MB import limit.")
    before = _sha256(source)
    if expected_sha256 is not None and before.casefold() != expected_sha256.casefold():
        raise ImportedModelError(f"External cavity file has changed (SHA256 mismatch): {source}. Review and re-import the changed geometry.")
    with CAD_LOCK:
        reader = STEPControl_Reader()
        if reader.ReadFile(str(source)) != IFSelect_RetDone:
            raise ImportedModelError("The STEP reader could not read this file.")
        lengths, angles, solids_units = (TColStd_SequenceOfAsciiString() for _ in range(3))
        reader.FileUnits(lengths, angles, solids_units)
        units = [lengths.Value(index).ToCString() for index in range(1, lengths.Length() + 1)]
        if not units:
            raise ImportedModelError("The STEP file does not identify its length units; normalize and re-export it with explicit units before import.")
        reader.SetSystemLengthUnit(1.0)  # OpenCascade system length is one millimetre.
        if reader.TransferRoots() < 1:
            raise ImportedModelError("The STEP file contains no transferable exact geometry.")
        if _sha256(source) != before:
            raise ImportedModelError("The STEP file changed while it was being read; retry after the source is stable.")
        whole = reader.OneShape()
        solids = _solid_list(whole)
        if len(solids) != 1:
            raise ImportedModelError(f"The STEP file must contain exactly one solid; found {len(solids)}. Open shells, meshes and multi-solid assemblies cannot be placed as one cavity.")
        shape = solids[0]
        if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
            raise ImportedModelError("The STEP file's solid is topologically invalid.")
        bounds = shape_bounds(shape)
        if any(not 1e-7 < bounds[i + 3] - bounds[i] <= 2000 for i in range(3)):
            raise ImportedModelError("The normalized STEP solid dimensions must be positive and at most 2000 mm.")
        volume = _volume(shape)
        if not math.isfinite(volume) or volume <= 1e-9:
            raise ImportedModelError("The STEP solid has no finite positive volume.")
        warnings = []
        if any(_topology_count(whole, kind) != _topology_count(shape, kind) for kind in (TopAbs_EDGE, TopAbs_FACE)):
            warnings.append("Loose construction edges or surfaces were ignored; only the file's sole solid is used.")
        return ImportedModelInfo(str(source), before, shape, bounds, volume, units, 1, warnings)


def prepare_cutter(info: ImportedModelInfo, source_kind: str = "cutter", reference_box=None) -> TopoDS_Shape:
    """Keep a negative cutter, or explicitly extract a void from a stock block."""
    if source_kind not in ("cutter", "cavity_block"):
        raise ImportedModelError("Select a negative cutter or a stock block with cavity.")
    with CAD_LOCK:
        if source_kind == "cutter":
            return info.shape
        if not isinstance(reference_box, (list, tuple)) or len(reference_box) != 6:
            raise ImportedModelError("Stock-with-cavity mode requires an explicit reference box (min X/Y/Z, max X/Y/Z) in millimetres.")
        try:
            box = tuple(float(value) for value in reference_box)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ImportedModelError("The reference box coordinates must be finite numbers.") from exc
        if not all(math.isfinite(value) for value in box) or any(not 0 < box[i + 3] - box[i] <= 2000 for i in range(3)):
            raise ImportedModelError("The reference box must have finite, positive dimensions no greater than 2000 mm.")
        if any(info.bounds_mm[i] < box[i] - _TOLERANCE or info.bounds_mm[i + 3] > box[i + 3] + _TOLERANCE for i in range(3)):
            raise ImportedModelError("The reference box must contain the complete source solid; it cannot crop the supplied geometry.")
        if any(abs(info.bounds_mm[i] - box[i]) > 1e-5 for i in range(6)):
            raise ImportedModelError("The reference stock box must match the source solid's outer bounds within 0.00001 mm. An oversized box would add unrelated stock removal.")
        stock = BRepPrimAPI_MakeBox(gp_Pnt(*box[:3]), *(box[i + 3] - box[i] for i in range(3))).Shape()
        difference = BRepAlgoAPI_Cut(stock, info.shape)
        difference.SetFuzzyValue(1e-7)
        difference.Build()
        if not difference.IsDone():
            raise ImportedModelError("Unable to extract the cavity from the reference stock box.")
        cutter = difference.Shape()
        if cutter.IsNull() or not _solid_list(cutter) or not BRepCheck_Analyzer(cutter).IsValid() or _volume(cutter) <= 1e-8:
            raise ImportedModelError("The reference box contains no valid cavity volume. Review the source mode and box dimensions.")
        if len(_solid_list(cutter)) != 1:
            raise ImportedModelError("The stock contains multiple separate voids. This import workflow requires one connected cavity cutter.")
        return cutter


def preview_cavity(info: ImportedModelInfo, source_kind: str = "cutter", reference_box=None):
    """Return display geometry in unchanged source millimetre coordinates."""
    from .geometry import BuildResult, _display_edges, _mesh
    with CAD_LOCK:
        cutter = prepare_cutter(info, source_kind, reference_box)
        volume = _volume(cutter)
        return BuildResult(cutter, _mesh(cutter), _display_edges(cutter), volume, volume)


def make_cavity(info: ImportedModelInfo, face: str, u: float, v: float, name: str | None = None, *,
                source_origin, source_axis, source_u, source_kind: str = "cutter", reference_box=None,
                rotation_degrees: float = 0.0, allow_breakthrough: bool = False,
                frame_confirmed: bool = True) -> ImportedCavity:
    return ImportedCavity(name=name or Path(info.path).stem, source_path=info.path, source_sha256=info.sha256,
                          face=face, u=u, v=v, source_origin=tuple(source_origin), source_axis=tuple(source_axis),
                          source_u=tuple(source_u), source_kind=source_kind,
                          reference_box=tuple(reference_box) if reference_box is not None else None,
                          rotation_degrees=rotation_degrees, allow_breakthrough=allow_breakthrough,
                          frame_confirmed=frame_confirmed)


def prepare_reviewed_cutter(cavity: ImportedCavity) -> TopoDS_Shape:
    """Validate the source frame and return its exact cutter at origin, inward +Z.

    This stage is independent of the eventual stock face and coordinates. The
    returned frame has source U along +X; target rotation is applied at placement.
    """
    errors = validate_project(Project(imported_cavities=[cavity]))
    if errors:
        raise ImportedModelError("\n".join(errors))
    with CAD_LOCK:
        info = inspect_step(cavity.source_path, cavity.source_sha256)
        cutter = prepare_cutter(info, cavity.source_kind, cavity.reference_box)
        axis_length = math.hypot(*cavity.source_axis)
        inward = tuple(component / axis_length for component in cavity.source_axis)
        source_frame = gp_Ax3(gp_Pnt(*cavity.source_origin), gp_Dir(*cavity.source_axis), gp_Dir(*cavity.source_u))
        normalizer = gp_Trsf()
        normalizer.SetDisplacement(source_frame, gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)))
        local_shape = BRepBuilderAPI_Transform(cutter, normalizer, True).Shape()
        local_bounds = shape_bounds(local_shape)
        if abs(local_bounds[2]) > 1e-5:
            raise ImportedModelError(f"{cavity.name}: the complete cutter must start at the reviewed entry plane and lie in its inward halfspace. An embedded or offset datum would truncate the source geometry.")
        # The entry datum must actually enter the cutter, not a random point on
        # its source stock or a datum on the wrong end of the solid.
        extent = shape_bounds(cutter)
        probe_depth = max(1e-5, min(1e-3, max(extent[i + 3] - extent[i] for i in range(3)) * 1e-5))
        point = gp_Pnt(*(cavity.source_origin[i] + inward[i] * probe_depth for i in range(3)))
        if BRepClass3d_SolidClassifier(cutter, point, 1e-7).State() not in (TopAbs_IN, TopAbs_ON):
            raise ImportedModelError(f"{cavity.name}: the source entry datum and inward axis do not enter the cavity. Review the source frame.")
        backward = gp_Pnt(*(cavity.source_origin[i] - inward[i] * probe_depth for i in range(3)))
        if BRepClass3d_SolidClassifier(cutter, backward, 1e-7).State() != TopAbs_OUT:
            raise ImportedModelError(f"{cavity.name}: the source entry datum is inside the cutter rather than at its mouth. Review the entry plane.")
        return local_shape


def placed_shape(project: Project, cavity: ImportedCavity) -> TopoDS_Shape:
    """Re-read and fingerprint an asset, then rigidly place its exact cutter."""
    from .geometry import bore_axis
    errors = validate_project(project)
    if errors:
        raise ImportedModelError("\n".join(errors))
    with CAD_LOCK:
        cutter = prepare_reviewed_cutter(cavity)
        entrance, direction = bore_axis(project, cavity)
        u_direction = (0.0, 1.0, 0.0) if cavity.face in ("LEFT", "RIGHT") else (1.0, 0.0, 0.0)
        destination_frame = gp_Ax3(gp_Pnt(*entrance), gp_Dir(*direction), gp_Dir(*u_direction))
        destination_frame.Rotate(gp_Ax1(gp_Pnt(*entrance), gp_Dir(*direction)), math.radians(cavity.rotation_degrees % 360.0))
        transform = gp_Trsf()
        transform.SetDisplacement(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)), destination_frame)
        positioned = BRepBuilderAPI_Transform(cutter, transform, True).Shape()
        bounds = shape_bounds(positioned)
        b = project.block
        if cavity.face in ("TOP", "BOTTOM"):
            tangential = (bounds[0], bounds[3], b.width, bounds[1], bounds[4], b.depth)
            start, end = ((b.height - bounds[5], b.height - bounds[2]) if cavity.face == "TOP" else (bounds[2], bounds[5]))
            thickness = b.height
        elif cavity.face in ("FRONT", "BACK"):
            tangential = (bounds[0], bounds[3], b.width, bounds[2], bounds[5], b.height)
            start, end = ((bounds[1], bounds[4]) if cavity.face == "FRONT" else (b.depth - bounds[4], b.depth - bounds[1]))
            thickness = b.depth
        else:
            tangential = (bounds[1], bounds[4], b.depth, bounds[2], bounds[5], b.height)
            start, end = ((bounds[0], bounds[3]) if cavity.face == "LEFT" else (b.width - bounds[3], b.width - bounds[0]))
            thickness = b.width
        if not (tangential[0] > _TOLERANCE and tangential[1] < tangential[2] - _TOLERANCE and
                tangential[3] > _TOLERANCE and tangential[4] < tangential[5] - _TOLERANCE):
            raise ImportedModelError(f"{cavity.name}: the exact cutter reaches a stock side face. Move it inward or enlarge the stock.")
        if end <= _TOLERANCE or start >= thickness:
            raise ImportedModelError(f"{cavity.name}: the cutter does not enter the block at this placement.")
        if end >= thickness - _TOLERANCE and not cavity.allow_breakthrough:
            raise ImportedModelError(f"{cavity.name}: the cutter needs {end:g} mm depth but the stock is {thickness:g} mm thick. Enlarge the stock or explicitly allow breakthrough.")
        return positioned


# Descriptive alias for callers that only need the unplaced exact solid.
cutter_shape = prepare_cutter
