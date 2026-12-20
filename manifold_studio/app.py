"""Desktop entry point, diagnostics, and repeatable packaged-build verification."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
import traceback

from manifold_studio import __version__


def verify_local_project(project_path: Path, destination: Path) -> dict:
    """Verify a saved local project with the same engine used by the desktop."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    from manifold_studio import geometry, model

    project = model.load_project(project_path)
    destination.mkdir(parents=True, exist_ok=True)
    result = geometry.build_model(project)
    geometry.export_step(project, destination / "model.step")
    geometry.export_stl(project, destination / "model.stl")
    geometry.export_schedule(project, destination / "schedule.csv")
    model.save_project(project, destination / "project.manifold.json")
    restored = model.load_project(destination / "project.manifold.json")
    restored_result = geometry.build_model(restored)
    reader = STEPControl_Reader()
    if reader.ReadFile(str(destination / "model.step")) != IFSelect_RetDone:
        raise RuntimeError("Local project STEP export could not be read")
    if reader.TransferRoots() < 1:
        raise RuntimeError("Local project STEP export contains no geometry")
    recovered = reader.OneShape()
    if not BRepCheck_Analyzer(recovered).IsValid():
        raise RuntimeError("Local project STEP export is not valid")
    recovered_volume = geometry.shape_volume(recovered)
    tolerance = max(1e-5, result.volume * 1e-8)
    if abs(recovered_volume - result.volume) > tolerance:
        raise RuntimeError("Local project STEP round-trip changed the volume")
    if abs(restored_result.volume - result.volume) > tolerance:
        raise RuntimeError("Saving the local project changed the volume")
    return {
        "project": project.name,
        "features": len(project.bores) + len(project.imported_cavities),
        "local_step_cavities": len(project.imported_cavities),
        "volume_mm3": result.volume,
        "removed_volume_mm3": result.removed_volume,
        "step_roundtrip_volume_mm3": recovered_volume,
        "step_roundtrip_valid": True,
        "project_roundtrip_valid": True,
    }


def smoke_test(destination: Path, project_path: Path | None = None) -> dict:
    """Exercise the real geometry engine and exported CAD round trip."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    from manifold_studio import geometry, model
    from manifold_studio.library import CavityLibrary

    destination.mkdir(parents=True, exist_ok=True)
    project = model.demo_project()
    model.save_project(project, destination / "example.manifold.json")
    restored = model.load_project(destination / "example.manifold.json")
    result = geometry.build_model(restored)
    geometry.export_step(restored, destination / "example.step")
    geometry.export_stl(restored, destination / "example.stl")
    geometry.export_schedule(restored, destination / "machining-schedule.csv")
    reader = STEPControl_Reader()
    if reader.ReadFile(str(destination / "example.step")) != IFSelect_RetDone:
        raise RuntimeError("STEP reader could not read the exported model")
    if reader.TransferRoots() < 1:
        raise RuntimeError("STEP reader found no transferable geometry")
    recovered = reader.OneShape()
    if not BRepCheck_Analyzer(recovered).IsValid():
        raise RuntimeError("Reimported STEP model is not a valid solid")
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(recovered, properties)
    roundtrip_volume = properties.Mass()
    if abs(roundtrip_volume - result.volume) > max(1e-5, result.volume * 1e-8):
        raise RuntimeError("STEP round-trip changed the model volume")
    report = {
        "application": "Manifold Design Studio",
        "version": __version__,
        "project": restored.name,
        "features": len(restored.bores),
        "triangles": len(result.triangles),
        "volume_mm3": result.volume,
        "removed_volume_mm3": result.removed_volume,
        "step_roundtrip_volume_mm3": roundtrip_volume,
        "step_roundtrip_valid": True,
    }
    catalog = CavityLibrary()
    library_profile = None
    for entry in catalog.search(units="mm", limit=10000):
        candidate = catalog.profile(entry.id)
        if candidate.supported and candidate.max_diameter_mm < 100 and candidate.total_depth_mm < 150:
            has_taper = any(step.end_diameter is not None for step in candidate.steps_mm)
            if library_profile is None or has_taper:
                library_profile = candidate
            if has_taper:
                break
    if library_profile is None:
        raise RuntimeError("Packaged library contains no parametric profile for verification")
    bore = catalog.make_bore(library_profile.entry.id, face="TOP", u=60, v=60)
    library_project = model.Project(
        name="Library cavity example",
        block=model.Block(120, 120, max(60, library_profile.total_depth_mm + 15)),
        bores=[bore],
    )
    model.save_project(library_project, destination / "library-cavity.manifold.json")
    library_result = geometry.build_model(model.load_project(destination / "library-cavity.manifold.json"))
    geometry.export_step(library_project, destination / "library-cavity.step")
    geometry.export_stl(library_project, destination / "library-cavity.stl")
    geometry.export_schedule(library_project, destination / "library-cavity-schedule.csv")
    report["library_statistics"] = catalog.statistics
    report["library_sources"] = len(catalog.sources())
    report["library_cavity"] = {
        "id": library_profile.entry.id,
        "name": library_profile.entry.name,
        "manufacturer": library_profile.entry.manufacturer,
        "profile_segments": len(library_profile.steps_mm),
        "conical_segments": sum(step.end_diameter is not None for step in library_profile.steps_mm),
        "volume_mm3": library_result.volume,
        "step_roundtrip_valid": True,
        "source_provenance_saved": bool(library_project.bores[0].library_source),
    }
    if project_path is not None:
        report["local_project"] = verify_local_project(project_path, destination / "local-project")
    (destination / "verification.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return report


def _configure_logging() -> None:
    # Keep the established user-data namespace across display-name changes.
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ManifoldStudio" / "logs"
    try:
        base.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=base / "application.log",
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
            encoding="utf-8",
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manifold Design Studio: standalone manifold CAD")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--smoke-test", type=Path, metavar="DIRECTORY")
    parser.add_argument("--project", type=Path, metavar="PROJECT", help="Open a saved project, or include it in --smoke-test")
    parser.add_argument("--screenshot", type=Path, metavar="PNG")
    parser.add_argument("--workspace", choices=("manifold", "circuit"), default="manifold", help="Choose the initial design canvas")
    parser.add_argument("--render-benchmark", type=Path, metavar="DIRECTORY", help="Measure native display frames and check camera mesh reuse")
    args = parser.parse_args(argv)
    _configure_logging()
    if args.smoke_test:
        try:
            report = smoke_test(args.smoke_test.resolve(), args.project.resolve() if args.project else None)
            if sys.stdout is not None:
                print(json.dumps(report, indent=2))
            return 0
        except Exception:
            logging.exception("Packaged smoke test failed")
            args.smoke_test.mkdir(parents=True, exist_ok=True)
            (args.smoke_test / "failure.txt").write_text(traceback.format_exc(), encoding="utf-8")
            return 1

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox
    from manifold_studio.gui import MainWindow

    application = QApplication(sys.argv[:1])
    application.setApplicationName("Manifold Design Studio")
    application.setApplicationVersion(__version__)
    application.setOrganizationName("ManifoldStudio")
    application.setFont(QFont("Segoe UI", 10))
    application.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "app.ico")))

    def report_exception(kind, value, tb):
        logging.error("Unhandled exception", exc_info=(kind, value, tb))
        QMessageBox.critical(None, "Manifold Design Studio", str(value))

    sys.excepthook = report_exception
    try:
        window = MainWindow()
        if args.project:
            from manifold_studio.model import load_project

            project_path = args.project.resolve()
            if not window.set_project(load_project(project_path)):
                return 1
            window.project_path = project_path
            window.dirty = False
        if args.render_benchmark:
            from PySide6.QtCore import Qt
            from manifold_studio.render_benchmark import schedule_render_benchmark

            window.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
            window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        window.show()
        if args.workspace == "circuit":
            window.workspace_tabs.setCurrentIndex(1)
        if args.render_benchmark:
            schedule_render_benchmark(application, window, args.render_benchmark.resolve())
        if args.screenshot:
            target = args.screenshot.resolve()

            def capture():
                target.parent.mkdir(parents=True, exist_ok=True)
                snapshot = window.grab()
                canvas = window.viewport._gpu
                if canvas is not None and canvas.ready and canvas.isVisible():
                    # Native GL drawing can bypass QWidget's backing-store
                    # snapshot. Composite the final framebuffer, including Qt
                    # placement/selection overlays, into the window capture.
                    from PySide6.QtCore import QPoint, QRect
                    from PySide6.QtGui import QPainter
                    painter = QPainter(snapshot)
                    painter.drawImage(QRect(canvas.mapTo(window, QPoint()), canvas.size()), canvas.grabFramebuffer())
                    painter.end()
                succeeded = snapshot.save(str(target))
                if not succeeded:
                    logging.error("Could not save screenshot: %s", target)
                application.exit(0 if succeeded else 1)

            QTimer.singleShot(1600, capture)
        return application.exec()
    except Exception:
        logging.exception("Application startup failed")
        QMessageBox.critical(None, "Manifold Design Studio could not start", traceback.format_exc())
        return 1
