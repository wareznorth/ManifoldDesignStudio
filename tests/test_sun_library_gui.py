"""The local download panel keeps networking off the GUI thread."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import hashlib
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from manifold_studio import sun_downloads
from manifold_studio.sun_library_dialog import SunLibraryDialog


@pytest.fixture(scope="session")
def sun_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


@pytest.fixture
def sun_dialog(sun_app, tmp_path):
    parent = QWidget()
    dialog = SunLibraryDialog(parent, directory=tmp_path, remember=False)
    dialog.show()
    sun_app.processEvents()
    yield dialog
    dialog._cancel_event.set()
    wait_finished(dialog)
    dialog.reject()
    dialog.deleteLater()
    parent.deleteLater()
    sun_app.processEvents()


def wait_finished(dialog):
    # Use a real nested Qt event loop, matching the production modal dialog.
    # On this Windows/PySide build QTest.qWait hangs in the worker completion
    # regression; the nested event loop matches production event dispatch.
    if dialog._thread is not None:
        loop = QEventLoop()
        poll = QTimer()
        poll.setInterval(5)
        poll.timeout.connect(lambda: loop.quit() if dialog._thread is None else None)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        poll.start()
        deadline.start(3000)
        loop.exec()
        poll.stop()
        deadline.stop()
    assert dialog._thread is None


def result_for(code, directory):
    path = Path(directory) / (code + ".stp")
    path.write_bytes(b"ISO-10303-21;\nEND-ISO-10303-21;\n")
    return sun_downloads.DownloadResult(code, str(path), sun_downloads.url_for_code(code),
        hashlib.sha256(path.read_bytes()).hexdigest(), "2026-01-01T00:00:00+00:00", False, path.stat().st_size)


def test_download_is_background_and_selects_local_result(sun_dialog, monkeypatch):
    dialog = sun_dialog
    main_thread = threading.get_ident()
    worker_threads = []
    def fake_download(code, directory, *, progress, cancel):
        worker_threads.append(threading.get_ident())
        for value in range(6):
            assert not cancel()
            progress(value, 6)
            time.sleep(0.025)
        return result_for(code, directory)
    monkeypatch.setattr(sun_downloads, "download_model", fake_download)
    beats = []
    timer = QTimer(dialog)
    timer.setInterval(10)
    timer.timeout.connect(lambda: beats.append(1))
    timer.start()
    dialog.code_input.setText("t-999a")
    dialog.start_download()
    assert not dialog.download_button.isEnabled() and not dialog.open_button.isEnabled()
    wait_finished(dialog)
    timer.stop()
    assert worker_threads and worker_threads[0] != main_thread
    assert len(beats) >= 3
    assert dialog.table.rowCount() == 1 and dialog.open_button.isEnabled()
    assert "T-999A" in dialog.status_label.text()
    dialog.accept_selected()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_path.name == "T-999A.stp"


def test_download_error_keeps_existing_local_models(sun_dialog, monkeypatch):
    dialog = sun_dialog
    existing = dialog.directory / "T-999B.stp"
    existing.write_bytes(b"user's existing model")
    dialog.refresh_files()
    def fail(*args, **kwargs):
        raise sun_downloads.DownloadError("HTTP 404: requested model not found")
    monkeypatch.setattr(sun_downloads, "download_model", fail)
    dialog.start_download()
    wait_finished(dialog)
    assert "404" in dialog.status_label.text()
    assert existing.read_bytes() == b"user's existing model"
    assert dialog.download_button.isEnabled() and dialog.open_button.isEnabled()


def test_close_during_download_waits_for_worker_then_rejects(sun_dialog, monkeypatch):
    dialog = sun_dialog
    release = threading.Event()
    def blocking(code, directory, *, progress, cancel):
        assert release.wait(2)
        if cancel():
            raise sun_downloads.DownloadCancelled("Model download cancelled.")
        return result_for(code, directory)
    monkeypatch.setattr(sun_downloads, "download_model", blocking)
    dialog.start_download()
    QTest.qWait(20)
    dialog.reject()
    assert dialog._thread is not None and dialog._cancel_event.is_set()
    assert dialog.isVisible()
    release.set()
    wait_finished(dialog)
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert not dialog.isVisible()
    assert not list(dialog.directory.glob("*.stp"))


def test_invalid_designation_does_not_start_network(sun_dialog, monkeypatch):
    dialog = sun_dialog
    monkeypatch.setattr(sun_downloads, "download_model", lambda *args, **kwargs: pytest.fail("invalid input reached network"))
    dialog.code_input.setText("../../other")
    dialog.start_download()
    assert dialog._thread is None
    assert dialog.status_label.text()


def test_local_selection_requires_file_and_does_not_download(sun_dialog, monkeypatch):
    dialog = sun_dialog
    monkeypatch.setattr(sun_downloads, "download_model", lambda *args, **kwargs: pytest.fail("local selection reached network"))
    path = dialog.directory / "T-999C.stp"
    path.write_bytes(b"local supplied model")
    dialog.refresh_files()
    path.unlink()
    dialog.accept_selected()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.selected_path is None
    assert "missing" in dialog.status_label.text().lower()
