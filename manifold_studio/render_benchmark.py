"""Repeatable native/frozen viewport checks without changing a saved design."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time
import traceback

import numpy as np
from PySide6.QtCore import QTimer

from . import __version__, geometry, model


def schedule_render_benchmark(application, window, directory: Path):
    directory.mkdir(parents=True, exist_ok=True)

    def run():
        report = {"version": __version__, "project": window.project.name,
                  "timing_method": "Camera update, event processing and synchronous framebuffer readback; includes readback overhead"}
        before = model.to_dict(window.project)
        full_volume = geometry.shape_volume(window.result.shape)
        viewport = window.viewport
        try:
            results = {}
            for mode in ("Solid", "X-ray", "Section"):
                started = time.perf_counter()
                window.display_mode.setCurrentText(mode)
                window._update_display()
                application.processEvents()
                prepare_ms = (time.perf_counter() - started) * 1000
                gpu = viewport._gpu

                def frame():
                    viewport._timer.stop()
                    viewport._render()
                    application.processEvents()
                    return gpu.grabFramebuffer() if gpu is not None and gpu.ready else viewport.grab().toImage()

                frame()
                initial_uploads = gpu.backend_info.get("uploads") if gpu is not None else None
                times = []
                for index in range(26):
                    start = time.perf_counter()
                    viewport.yaw += 0.018
                    viewport.elevation += 0.003 * (-1 if index % 2 else 1)
                    image = frame()
                    if index >= 4:
                        times.append((time.perf_counter() - start) * 1000)
                if gpu is not None and gpu.error:
                    raise RuntimeError(gpu.error)
                image.save(str(directory / (mode.lower().replace("-", "") + ".png")))
                final_uploads = gpu.backend_info.get("uploads") if gpu is not None else None
                if initial_uploads is not None and final_uploads != initial_uploads:
                    raise RuntimeError("Camera motion re-uploaded the unchanged geometry")
                results[mode] = {"median_ms": float(np.median(times)), "p95_ms": float(np.percentile(times, 95)),
                                 "display_preparation_ms": prepare_ms, "triangles": len(viewport.result.triangles),
                                 "uploads_before_orbit": initial_uploads, "uploads_after_orbit": final_uploads}
            assert model.to_dict(window.project) == before
            assert geometry.shape_volume(window.result.shape) == full_volume
            assert not window.dirty
            report.update(renderer=viewport.renderer_info, modes=results, project_unchanged=True,
                          full_solid_volume_mm3=full_volume, check_passed=True)
            (directory / "render-benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            if sys.stdout is not None:
                print(json.dumps(report, indent=2))
            window.close()
            application.exit(0)
        except Exception:
            report.update(check_passed=False, error=traceback.format_exc(), renderer=viewport.renderer_info)
            (directory / "render-benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            window.close()
            application.exit(1)

    QTimer.singleShot(700, run)
