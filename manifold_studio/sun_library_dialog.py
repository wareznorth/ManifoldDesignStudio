"""Download an explicitly named Sun STEP file into a user's local library."""
from __future__ import annotations

from pathlib import Path
import threading

from PySide6.QtCore import QObject, QSettings, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QVBoxLayout,
)

from . import sun_downloads
from .gui import label


class DownloadWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, code, directory, cancel_event):
        super().__init__()
        self.code, self.directory, self.cancel_event = code, directory, cancel_event

    @Slot()
    def run(self):
        try:
            result = sun_downloads.download_model(
                self.code, self.directory,
                progress=lambda received, total: self.progress.emit(received, total or 0),
                cancel=self.cancel_event.is_set,
            )
            self.completed.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))


class SunLibraryDialog(QDialog):
    def __init__(self, parent=None, directory=None, *, remember=True):
        super().__init__(parent)
        self.setObjectName("sunLibraryDialog")
        self.setWindowTitle("Sun cavity library — Manifold Design Studio")
        self.resize(760, 600)
        self.setMinimumSize(640, 480)
        self.selected_path = None
        self._thread = self._worker = None
        self._cancel_event = threading.Event()
        self._close_when_finished = False
        self._remember = remember
        # Preserve saved library locations from earlier application names.
        self._settings = QSettings("ManifoldStudio", "ManifoldStudio") if remember else None
        stored = self._settings.value("SunLibraryDirectory", "") if self._settings else ""
        self.directory = Path(stored or directory or sun_downloads.default_download_directory()).expanduser().resolve()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(23, 22, 23, 20)
        outer.setSpacing(12)
        outer.addWidget(label("Sun cavity models", "brand"))
        hint = label("Enter a cavity designation to download its STEP model from Sun. Downloaded files stay in your local library.", "muted")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        code_row = QHBoxLayout()
        code_row.addWidget(QLabel("Cavity"))
        self.code_input = QLineEdit("T-10A")
        self.code_input.setObjectName("sunCavityCode")
        self.code_input.setPlaceholderText("For example, T-10A")
        self.code_input.setMaxLength(48)
        code_row.addWidget(self.code_input, 1)
        self.download_button = QPushButton("Download STEP")
        self.download_button.setObjectName("downloadSunModel")
        self.download_button.clicked.connect(self.start_download)
        code_row.addWidget(self.download_button)
        outer.addLayout(code_row)
        self.url_label = label("", "muted")
        self.url_label.setWordWrap(True)
        outer.addWidget(self.url_label)
        self.code_input.textChanged.connect(self.update_url)
        folder_row = QHBoxLayout()
        self.folder_input = QLineEdit(str(self.directory))
        self.folder_input.setReadOnly(True)
        self.folder_input.setObjectName("sunLibraryFolder")
        self.folder_input.setToolTip(str(self.directory))
        folder_row.addWidget(self.folder_input, 1)
        self.folder_button = QPushButton("Choose folder…")
        self.folder_button.setObjectName("chooseSunFolder")
        self.folder_button.clicked.connect(self.choose_folder)
        folder_row.addWidget(self.folder_button)
        outer.addLayout(folder_row)
        self.progress = QProgressBar()
        self.progress.setObjectName("sunDownloadProgress")
        self.progress.setRange(0, 100)
        self.progress.hide()
        outer.addWidget(self.progress)
        self.status_label = label("", "muted")
        self.status_label.setObjectName("sunDownloadStatus")
        self.status_label.setWordWrap(True)
        outer.addWidget(self.status_label)
        self.table = QTableWidget(0, 2)
        self.table.setObjectName("sunLocalModels")
        self.table.setHorizontalHeaderLabels(["LOCAL MODEL", "SIZE"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.update_open_state)
        self.table.cellDoubleClicked.connect(lambda *_: self.accept_selected())
        outer.addWidget(self.table, 1)
        note = label("A designation is checked only when you request it; this is not a complete catalog. Open a local model to review its geometry and entry datum before placement.", "muted")
        note.setWordWrap(True)
        outer.addWidget(note)
        buttons = QHBoxLayout()
        self.cancel_button = QPushButton("Cancel download")
        self.cancel_button.clicked.connect(self.cancel_download)
        self.cancel_button.hide()
        buttons.addWidget(self.cancel_button)
        buttons.addStretch()
        self.open_button = QPushButton("Open for placement")
        self.open_button.setObjectName("openSunModel")
        self.open_button.clicked.connect(self.accept_selected)
        buttons.addWidget(self.open_button)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        outer.addLayout(buttons)
        self.refresh_files()
        self.update_url()

    def update_url(self, *_):
        try:
            self.url_label.setText(sun_downloads.url_for_code(self.code_input.text()))
        except sun_downloads.DownloadError:
            self.url_label.setText("Enter a cavity designation, such as T-10A.")

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose a local Sun library folder", str(self.directory))
        if folder:
            self.directory = Path(folder).resolve()
            self.folder_input.setText(str(self.directory))
            self.folder_input.setToolTip(str(self.directory))
            if self._settings:
                self._settings.setValue("SunLibraryDirectory", str(self.directory))
            self.refresh_files()

    def refresh_files(self, selected=None):
        try:
            files = sorted((path for path in self.directory.iterdir() if path.is_file() and path.suffix.casefold() in (".step", ".stp")), key=lambda path: path.name.casefold()) if self.directory.is_dir() else []
        except OSError as exc:
            self.status_label.setText(str(exc))
            files = []
        available = []
        for path in files:
            try:
                available.append((path, path.stat().st_size))
            except OSError:
                continue
        self.table.setRowCount(len(available))
        selection = 0
        for row, (path, size) in enumerate(available):
            item = QTableWidgetItem(path.stem)
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(str(path))
            self.table.setItem(row, 0, item)
            self.table.setItem(row, 1, QTableWidgetItem(f"{size / 1024:,.1f} KB"))
            if selected is not None and path.resolve() == Path(selected).resolve():
                selection = row
        if available:
            self.table.selectRow(selection)
        self.update_open_state()

    def update_open_state(self):
        busy = self._thread is not None
        self.open_button.setEnabled(not busy and self.table.currentRow() >= 0)

    def _set_busy(self, busy):
        self.code_input.setEnabled(not busy)
        self.download_button.setEnabled(not busy)
        self.folder_button.setEnabled(not busy)
        self.table.setEnabled(not busy)
        self.progress.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.update_open_state()

    def start_download(self):
        if self._thread is not None:
            return
        try:
            code = sun_downloads.normalize_cavity_code(self.code_input.text())
        except sun_downloads.DownloadError as exc:
            self.status_label.setText(str(exc))
            return
        self.code_input.setText(code)
        self._cancel_event.clear()
        self._close_when_finished = False
        self._thread = QThread(self)
        self._worker = DownloadWorker(code, self.directory, self._cancel_event)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.download_progress)
        self._worker.completed.connect(self.download_completed)
        self._worker.failed.connect(self.download_failed)
        self._worker.completed.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self.thread_finished)
        self._thread.finished.connect(self._thread.deleteLater)
        self.status_label.setText(f"Downloading {code} from Sun…")
        self.progress.setRange(0, 0)
        self._set_busy(True)
        self._thread.start()

    @Slot(int, int)
    def download_progress(self, received, total):
        if total:
            self.progress.setRange(0, 100)
            self.progress.setValue(min(100, int(received * 100 / total)))

    @Slot(object)
    def download_completed(self, result):
        action = "Using local copy" if result.cached else "Downloaded"
        self.status_label.setText(f"{action}: {result.code} · {result.size_bytes / 1024:,.1f} KB. Select Open for placement to review it.")
        self.status_label.setToolTip(f"{result.url}\nSHA-256: {result.sha256}")
        self.refresh_files(result.path)

    @Slot(str)
    def download_failed(self, message):
        self.status_label.setText(message)

    @Slot()
    def thread_finished(self):
        self._thread = self._worker = None
        self._set_busy(False)
        if self._close_when_finished:
            super().reject()

    def cancel_download(self):
        self._cancel_event.set()
        self.status_label.setText("Stopping download…")

    def accept_selected(self):
        if self._thread is not None:
            return
        item = self.table.item(self.table.currentRow(), 0)
        if item is not None:
            path = Path(item.data(Qt.ItemDataRole.UserRole))
            if not path.is_file():
                self.status_label.setText("The selected local file is missing. Choose another model.")
                self.refresh_files()
                return
            self.selected_path = path
            super().accept()

    def reject(self):
        if self._thread is not None:
            self._close_when_finished = True
            self.cancel_download()
            return
        super().reject()

    def closeEvent(self, event):
        if self._thread is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
