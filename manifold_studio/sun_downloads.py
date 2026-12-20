"""Download a user-requested Sun STEP file into a private local library.

Only the fixed official HTTPS host is contacted. Files and provenance stay in
the user's writable library, never in application resources. This module checks
STEP framing; the import workflow separately validates its exact CAD solid.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__


OFFICIAL_HOST = "cmsimages.sunhydraulics.com"
OFFICIAL_BASE_URL = f"https://{OFFICIAL_HOST}/CavityDownloads/CavityFiles/"
MANIFEST_NAME = "download-manifest.json"
LOCK_NAME = ".sun-downloads.lock"
MANIFEST_LOCK_TIMEOUT_SECONDS = 10.0
MAX_MODEL_BYTES = 25_000_000
SOCKET_TIMEOUT_SECONDS = 20
MAX_DOWNLOAD_SECONDS = 60
_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9]{0,7}-[A-Z0-9]{1,12}(?:-[A-Z0-9]{1,12}){0,2}\Z")
_MANIFEST_LOCK = threading.RLock()


class DownloadError(ValueError):
    """The requested model could not be safely stored in the local library."""


class DownloadCancelled(DownloadError):
    pass


@dataclass(frozen=True)
class DownloadResult:
    code: str
    path: str
    url: str
    sha256: str
    download_time: str
    cached: bool
    size_bytes: int
    adopted_existing: bool = False

    @property
    def name(self) -> str:
        return self.code


def normalize_cavity_code(value: str) -> str:
    if not isinstance(value, str):
        raise DownloadError("Enter a cavity designation such as T-10A.")
    code = value.strip().upper()
    if not _CODE_PATTERN.fullmatch(code):
        raise DownloadError("Enter a cavity designation such as T-10A, using letters, digits and hyphens. URLs, paths and filename extensions are not accepted.")
    return code


def url_for_code(code: str) -> str:
    return OFFICIAL_BASE_URL + normalize_cavity_code(code) + ".stp"


def default_download_directory() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    directory = Path(base) if base else Path.home() / "AppData" / "Local"
    return directory.expanduser().resolve() / "ManifoldStudio" / "user-libraries" / "sun"


def _check_official_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        valid = (parts.scheme.casefold() == "https" and parts.hostname == OFFICIAL_HOST and
                 parts.port in (None, 443) and parts.username is None and parts.password is None and not parts.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise DownloadError("The official server redirected to an unsupported address. Only its official HTTPS host is allowed.")


class _OfficialRedirectHandler(HTTPRedirectHandler):
    max_repeats = 1
    max_redirections = 3

    def redirect_request(self, request, response, code, message, headers, new_url):
        _check_official_url(new_url)
        return super().redirect_request(request, response, code, message, headers, new_url)


def _open_response(url: str):
    _check_official_url(url)
    request = Request(url, headers={"User-Agent": f"ManifoldDesignStudio/{__version__}",
                                    "Accept": "application/step,model/step,application/octet-stream,text/plain",
                                    "Accept-Encoding": "identity"})
    return build_opener(_OfficialRedirectHandler()).open(request, timeout=SOCKET_TIMEOUT_SECONDS)


def _cancelled(cancel: Callable[[], bool] | None) -> None:
    if cancel is not None and cancel():
        raise DownloadCancelled("Model download cancelled.")


@contextmanager
def _manifest_commit_lock(directory: Path, cancel=None, *, timeout_seconds=None):
    """Serialize the manifest transaction across threads and application copies.

    Keep the lock file permanently: unlinking it would let a new process lock
    a different inode while an existing process still waits on the old one.
    The lock is held only for local checks/commit, never during network I/O.
    """
    timeout = MANIFEST_LOCK_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    deadline = time.monotonic() + timeout
    thread_locked, file_locked, stream = False, False, None
    try:
        while not thread_locked:
            _cancelled(cancel)
            if time.monotonic() >= deadline:
                raise DownloadError("The local model library is being updated by another download. The lock wait timed out; try again after it finishes.")
            thread_locked = _MANIFEST_LOCK.acquire(timeout=min(0.05, max(0.0, deadline - time.monotonic())))
        try:
            descriptor = os.open(directory / LOCK_NAME, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            stream = os.fdopen(descriptor, "r+b", buffering=0)
        except OSError as exc:
            raise DownloadError(f"Cannot open the local library transaction lock: {exc}") from exc
        while not file_locked:
            _cancelled(cancel)
            if time.monotonic() >= deadline:
                raise DownloadError("The local model library is being updated by another application. The lock wait timed out; try again after it finishes.")
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    # Windows allows a byte-range lock beyond EOF. Initialize
                    # the marker byte only after acquisition to avoid a write
                    # race when two application copies first create this file.
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                file_locked = True
                if os.fstat(stream.fileno()).st_size == 0:
                    stream.write(b"\0")
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise DownloadError(f"Cannot lock the local model library: {exc}") from exc
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        _cancelled(cancel)
        yield
    finally:
        if stream is not None:
            try:
                if file_locked:
                    try:
                        stream.seek(0)
                        if os.name == "nt":
                            import msvcrt
                            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass  # Closing the handle also releases its OS lock.
            finally:
                stream.close()
        if thread_locked:
            _MANIFEST_LOCK.release()


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_step(path: Path) -> int:
    size = path.stat().st_size
    if size <= 0 or size > MAX_MODEL_BYTES:
        raise DownloadError(f"The STEP file must contain data and be at most {MAX_MODEL_BYTES // 1_000_000} MB.")
    with path.open("rb") as stream:
        beginning = stream.read(1024)
        stream.seek(max(0, size - 4096))
        ending = stream.read()
    if beginning.startswith(b"\xef\xbb\xbf"):
        beginning = beginning[3:]
    if not beginning.lstrip().startswith(b"ISO-10303-21;") or not ending.rstrip().endswith(b"END-ISO-10303-21;"):
        raise DownloadError("The server response is not a complete STEP file. An HTML error page or incomplete download was not saved as a model.")
    return size


def _load_manifest(directory: Path) -> dict:
    path = directory / MANIFEST_NAME
    if not path.exists():
        return {"schema_version": 1, "models": {}}
    try:
        if path.stat().st_size > 2_000_000:
            raise DownloadError("The local download manifest exceeds the supported size.")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1 or not isinstance(data.get("models"), dict):
            raise DownloadError("The local download manifest has an unsupported format.")
        return data
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DownloadError(f"Cannot read the local download provenance: {exc}") from exc


def _validate_record(record, code: str, url: str) -> dict:
    if (not isinstance(record, dict) or record.get("code") != code or record.get("filename") != code + ".stp" or
            record.get("url") != url or not isinstance(record.get("sha256"), str) or
            not re.fullmatch(r"[a-fA-F0-9]{64}", record["sha256"]) or
            type(record.get("size_bytes")) is not int or not 0 < record["size_bytes"] <= MAX_MODEL_BYTES):
        raise DownloadError("The existing model's local provenance is inconsistent; it was not overwritten. Open the local copy or choose another folder.")
    try:
        recorded = datetime.fromisoformat(record["download_time"])
        if recorded.tzinfo is None:
            raise ValueError("missing UTC offset")
    except (KeyError, TypeError, ValueError) as exc:
        raise DownloadError("The existing model's download time is invalid; its provenance was not replaced.") from exc
    return record


def _store_manifest(directory: Path, data: dict) -> None:
    descriptor, name = tempfile.mkstemp(prefix=".download-manifest-", suffix=".tmp", dir=directory)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(directory / MANIFEST_NAME)
    finally:
        temporary.unlink(missing_ok=True)


def _result(record: dict, directory: Path, *, cached: bool, adopted_existing: bool = False) -> DownloadResult:
    return DownloadResult(record["code"], str(directory / record["filename"]), record["url"], record["sha256"],
                          record["download_time"], cached, record["size_bytes"], adopted_existing)


def download_model(code: str, destination_dir: str | Path | None = None, *,
                   progress: Callable[[int, int | None], None] | None = None,
                   cancel: Callable[[], bool] | None = None) -> DownloadResult:
    """Fetch one explicitly requested official model, with no retries or clobber.

    progress receives (bytes_received, expected_bytes_or_None). cancel is polled
    before and during transfer. The caller should run this function in a worker
    thread. A matching local cache needs no network request. An existing raw file
    is adopted only after an official download has identical bytes.
    """
    code = normalize_cavity_code(code)
    url = url_for_code(code)
    _cancelled(cancel)
    directory = (Path(destination_dir) if destination_dir is not None else default_download_directory()).expanduser().resolve()
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DownloadError(f"Cannot create the local model folder: {exc}") from exc
    destination = directory / (code + ".stp")
    with _manifest_commit_lock(directory, cancel):
        manifest = _load_manifest(directory)
        record = manifest["models"].get(code)
        if record is not None:
            _validate_record(record, code, url)
            if destination.exists():
                if not destination.is_file() or _validate_step(destination) != record["size_bytes"] or _hash(destination).casefold() != record["sha256"].casefold():
                    raise DownloadError("The existing local model differs from its recorded SHA256; it was not overwritten. Open the local copy or choose another folder.")
                _cancelled(cancel)
                if progress:
                    progress(record["size_bytes"], record["size_bytes"])
                return _result(record, directory, cached=True)
        elif destination.exists():
            if not destination.is_file():
                raise DownloadError("The requested local model path is already a directory; choose another folder.")
            _validate_step(destination)
    try:
        descriptor, filename = tempfile.mkstemp(prefix=f".{code}-", suffix=".download", dir=directory)
    except OSError as exc:
        raise DownloadError(f"Cannot create a temporary model file in the local folder: {exc}") from exc
    temporary = Path(filename)
    created_destination = False
    provenance_committed = False
    try:
        with os.fdopen(descriptor, "wb") as output:
            deadline = time.monotonic() + MAX_DOWNLOAD_SECONDS
            received = 0
            _cancelled(cancel)
            with _open_response(url) as response:
                _check_official_url(response.geturl())
                status = getattr(response, "status", 200)
                if status != 200:
                    raise DownloadError(f"The official server returned HTTP {status}; no model was saved.")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().casefold()
                if content_type in ("text/html", "application/xhtml+xml", "application/json", "text/xml", "application/xml"):
                    raise DownloadError("The official server returned an error document instead of a STEP model.")
                encoding = response.headers.get("Content-Encoding", "identity").strip().casefold()
                if encoding not in ("", "identity"):
                    raise DownloadError("The server returned unsupported compressed content instead of the requested STEP bytes.")
                header = response.headers.get("Content-Length")
                expected = None
                if header is not None:
                    try:
                        expected = int(header)
                    except (TypeError, ValueError) as exc:
                        raise DownloadError("The server returned an invalid model size.") from exc
                    if not 0 < expected <= MAX_MODEL_BYTES:
                        raise DownloadError(f"The server's model size exceeds the {MAX_MODEL_BYTES // 1_000_000} MB limit or is empty.")
                if progress:
                    progress(0, expected)
                # read1 returns available bytes rather than waiting to fill a
                # large buffer, allowing cancellation and the overall deadline
                # to be checked even when a server sends data slowly.
                read = getattr(response, "read1", response.read)
                while True:
                    _cancelled(cancel)
                    if time.monotonic() > deadline:
                        raise DownloadError("The model download exceeded its total time limit; no model was saved.")
                    chunk = read(65536)
                    if time.monotonic() > deadline:
                        raise DownloadError("The model download exceeded its total time limit; no model was saved.")
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > MAX_MODEL_BYTES or (expected is not None and received > expected):
                        raise DownloadError("The received model exceeds its declared size or the download limit.")
                    output.write(chunk)
                    if progress:
                        progress(received, expected)
                if expected is not None and received != expected:
                    raise DownloadError("The model download was incomplete; no partial model was saved.")
                output.flush()
                os.fsync(output.fileno())
        _cancelled(cancel)
        size = _validate_step(temporary)
        digest = _hash(temporary)
        downloaded = datetime.now(timezone.utc).isoformat(timespec="seconds")
        new_record = {"code": code, "filename": destination.name, "url": url, "sha256": digest,
                      "download_time": downloaded, "size_bytes": size}
        with _manifest_commit_lock(directory, cancel):
            _cancelled(cancel)
            # Reload so another completed download's entry is retained.
            manifest = _load_manifest(directory)
            prior = manifest["models"].get(code)
            if prior is not None:
                _validate_record(prior, code, url)
                if prior["sha256"].casefold() != digest:
                    raise DownloadError("The downloaded model differs from the recorded official SHA256. Existing files and provenance were not replaced.")
            try:
                adopted_existing = destination.exists()
                if adopted_existing:
                    if not destination.is_file() or _hash(destination) != digest:
                        raise DownloadError("A different model already exists at this path; it was not overwritten. Open the local copy or choose another folder.")
                else:
                    # Linking a completed same-directory temporary file is atomic
                    # and fails if the destination exists, unlike os.replace.
                    try:
                        os.link(temporary, destination)
                    except FileExistsError as exc:
                        raise DownloadError("A model appeared at this destination during download; it was not overwritten. Retry after reviewing the local copy.") from exc
                    except OSError as exc:
                        raise DownloadError("The model could not be committed atomically on this filesystem; choose a local writable folder.") from exc
                    created_destination = True
                manifest["models"][code] = new_record
                new_record["verified_existing"] = adopted_existing
                _store_manifest(directory, manifest)
                provenance_committed = True
            except BaseException:
                # Roll back before releasing the cross-process lock: a second
                # application must not adopt this file while its metadata is
                # failing and then have the first application delete it.
                if created_destination and not provenance_committed and destination.exists() and destination.samefile(temporary):
                    destination.unlink()
                    created_destination = False
                raise
        if progress:
            progress(size, size)
        return _result(new_record, directory, cached=adopted_existing, adopted_existing=adopted_existing)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status == 404:
            raise DownloadError(f"No official STEP model was found for {code} (HTTP 404).") from exc
        if status in (401, 403):
            raise DownloadError(f"The official server denied access to {code} (HTTP {status}); no retry was made.") from exc
        raise DownloadError(f"The official server returned HTTP {status}; no model was saved.") from exc
    except (URLError, TimeoutError, socket.timeout) as exc:
        raise DownloadError(f"Unable to download {code} from the official server: {exc}") from exc
    except OSError as exc:
        raise DownloadError(f"Unable to store the local model: {exc}") from exc
    finally:
        # Final-model rollback is performed inside the transaction lock above.
        # Outside it, remove only this call's private temporary filename.
        temporary.unlink(missing_ok=True)
