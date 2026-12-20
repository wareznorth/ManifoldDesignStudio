"""Official model acquisition is tested entirely with synthetic HTTP responses."""

from datetime import datetime
import hashlib
import json
import multiprocessing
from pathlib import Path
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from manifold_studio import sun_downloads as downloads


STEP_BYTES = (b"ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION(('Synthetic test only'),'2;1');\nENDSEC;\n"
              b"DATA;\n#1=CARTESIAN_POINT('',(0.,0.,0.));\nENDSEC;\nEND-ISO-10303-21;\n")


def artifact_names(directory):
    # A permanent lock inode is expected even when a transfer is cancelled.
    return sorted(path.name for path in directory.iterdir() if path.name != downloads.LOCK_NAME)


class FakeResponse:
    def __init__(self, data=STEP_BYTES, *, headers=None, url=None, chunk_size=31, status=200, on_read=None):
        self.data, self.offset = data, 0
        self.headers = {"Content-Type": "application/octet-stream", "Content-Length": str(len(data))}
        if headers is not None:
            self.headers.update(headers)
            self.headers = {key: value for key, value in self.headers.items() if value is not None}
        self.url = url or downloads.url_for_code("T-10A")
        self.chunk_size, self.status, self.closed, self.on_read = chunk_size, status, False, on_read

    def geturl(self):
        return self.url

    def read1(self, size):
        if self.on_read:
            self.on_read()
        end = min(len(self.data), self.offset + min(size, self.chunk_size))
        part, self.offset = self.data[self.offset:end], end
        return part

    read = read1

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True


@pytest.fixture
def fake_network(monkeypatch):
    calls, responses = [], []
    def install(**options):
        def open_response(url):
            calls.append(url)
            response = FakeResponse(**{"url": url, **options})
            responses.append(response)
            return response
        monkeypatch.setattr(downloads, "_open_response", open_response)
        return calls, responses
    return install


@pytest.mark.parametrize("raw,code", [("t-10a", "T-10A"), (" T-162DP-INSERTABLE ", "T-162DP-INSERTABLE"),
                                    ("SC-10-04", "SC-10-04"), ("T-382A", "T-382A")])
def test_designations_normalize_into_a_fixed_official_https_url(raw, code):
    assert downloads.normalize_cavity_code(raw) == code
    assert downloads.url_for_code(raw) == "https://cmsimages.sunhydraulics.com/CavityDownloads/CavityFiles/" + code + ".stp"


@pytest.mark.parametrize("raw", [None, "", "../T-10A", "T-10A.stp", "T-10A?token=x", "T-10A#fragment",
                               "https://example.com/T-10A", "T-10A/T-11A", "T-10A\\..", "T-10A%2f..", "T-*", "T-10A\nHTTP-X"])
def test_paths_urls_queries_and_wildcards_cannot_become_model_requests(raw):
    with pytest.raises(downloads.DownloadError):
        downloads.normalize_cavity_code(raw)


def test_default_library_is_writable_user_data_not_application_resources(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert downloads.default_download_directory() == tmp_path / "ManifoldStudio/user-libraries/sun"
    assert not (tmp_path / "ManifoldStudio").exists()


def test_success_is_atomic_and_records_hash_url_time_and_progress(tmp_path, fake_network):
    calls, responses = fake_network()
    progress = []
    result = downloads.download_model("t-10a", tmp_path, progress=lambda received, total: progress.append((received, total)))
    assert calls == [downloads.url_for_code("T-10A")]
    assert responses[0].closed
    assert Path(result.path).read_bytes() == STEP_BYTES
    assert result.sha256 == hashlib.sha256(STEP_BYTES).hexdigest()
    assert result.code == result.name == "T-10A"
    assert not result.cached and not result.adopted_existing
    assert result.size_bytes == len(STEP_BYTES)
    assert datetime.fromisoformat(result.download_time).utcoffset().total_seconds() == 0
    manifest = json.loads((tmp_path / downloads.MANIFEST_NAME).read_text(encoding="utf-8"))
    record = manifest["models"]["T-10A"]
    assert record["sha256"] == result.sha256
    assert record["url"] == result.url
    assert record["filename"] == "T-10A.stp"
    assert progress[0] == (0, len(STEP_BYTES))
    assert progress[-1] == (len(STEP_BYTES), len(STEP_BYTES))
    assert [received for received, _ in progress] == sorted(received for received, _ in progress)
    assert set(artifact_names(tmp_path)) == {"T-10A.stp", downloads.MANIFEST_NAME}


def test_verified_cache_reuses_bytes_without_any_network(tmp_path, fake_network, monkeypatch):
    fake_network()
    first = downloads.download_model("T-10A", tmp_path)
    before = Path(first.path).stat().st_mtime_ns
    monkeypatch.setattr(downloads, "_open_response", lambda *args: pytest.fail("A verified cache must not contact the server"))
    second = downloads.download_model("T-10A", tmp_path)
    assert second.cached
    assert second.sha256 == first.sha256
    assert second.download_time == first.download_time
    assert Path(second.path).stat().st_mtime_ns == before


def test_existing_raw_model_is_adopted_only_after_matching_official_bytes(tmp_path, fake_network, monkeypatch):
    raw = tmp_path / "T-10A.stp"
    raw.write_bytes(STEP_BYTES)
    before = raw.stat().st_mtime_ns
    fake_network()
    monkeypatch.setattr(downloads.os, "link", lambda *args: pytest.fail("An adopted user model must never be rewritten"))
    result = downloads.download_model("T-10A", tmp_path)
    assert result.cached and result.adopted_existing
    assert raw.read_bytes() == STEP_BYTES
    assert raw.stat().st_mtime_ns == before
    record = json.loads((tmp_path / downloads.MANIFEST_NAME).read_text())["models"]["T-10A"]
    assert record["verified_existing"] is True


def test_different_existing_raw_model_is_never_clobbered(tmp_path, fake_network):
    different = STEP_BYTES.replace(b"Synthetic test only", b"Existing user model")
    raw = tmp_path / "T-10A.stp"
    raw.write_bytes(different)
    before = raw.stat().st_mtime_ns
    fake_network()
    with pytest.raises(downloads.DownloadError, match="different model already exists"):
        downloads.download_model("T-10A", tmp_path)
    assert raw.read_bytes() == different
    assert raw.stat().st_mtime_ns == before
    assert artifact_names(tmp_path) == ["T-10A.stp"]


def test_changed_cache_or_corrupt_provenance_fails_without_network_or_overwrite(tmp_path, fake_network, monkeypatch):
    fake_network()
    result = downloads.download_model("T-10A", tmp_path)
    path = Path(result.path)
    path.write_bytes(STEP_BYTES + b"\n")
    monkeypatch.setattr(downloads, "_open_response", lambda *args: pytest.fail("A changed cache requires local review, not a silent replacement"))
    with pytest.raises(downloads.DownloadError, match="recorded SHA256"):
        downloads.download_model("T-10A", tmp_path)
    assert path.read_bytes() == STEP_BYTES + b"\n"
    path.write_bytes(STEP_BYTES)
    manifest_path = tmp_path / downloads.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text())
    manifest["models"]["T-10A"]["url"] = "https://example.com/T-10A.stp"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(downloads.DownloadError, match="provenance is inconsistent"):
        downloads.download_model("T-10A", tmp_path)
    assert path.read_bytes() == STEP_BYTES


@pytest.mark.parametrize("data,headers,reason", [
    (b"<html>Not found</html>", {"Content-Type": "text/html"}, "error document"),
    (b"<html>Not found</html>", {}, "not a complete STEP"),
    (STEP_BYTES.replace(b"END-ISO-10303-21;", b""), {}, "not a complete STEP"),
    (STEP_BYTES, {"Content-Length": str(len(STEP_BYTES) + 7)}, "incomplete"),
    (STEP_BYTES, {"Content-Length": "abc"}, "invalid model size"),
    (STEP_BYTES, {"Content-Length": "0"}, "size exceeds"),
    (STEP_BYTES, {"Content-Encoding": "gzip"}, "compressed content"),
])
def test_bad_or_partial_responses_never_leave_a_model_or_manifest(tmp_path, fake_network, data, headers, reason):
    _, responses = fake_network(data=data, headers=headers)
    with pytest.raises(downloads.DownloadError, match=reason):
        downloads.download_model("T-10A", tmp_path)
    assert responses[0].closed
    assert artifact_names(tmp_path) == []


def test_size_limit_applies_to_header_and_unknown_length_stream(tmp_path, fake_network, monkeypatch):
    monkeypatch.setattr(downloads, "MAX_MODEL_BYTES", 100)
    fake_network(data=STEP_BYTES)
    with pytest.raises(downloads.DownloadError, match="size exceeds"):
        downloads.download_model("T-10A", tmp_path)
    fake_network(data=STEP_BYTES, headers={"Content-Length": None})
    with pytest.raises(downloads.DownloadError, match="exceeds its declared size or the download limit"):
        downloads.download_model("T-10A", tmp_path)
    assert artifact_names(tmp_path) == []


def test_unknown_length_response_reports_progress_and_completes(tmp_path, fake_network):
    fake_network(headers={"Content-Length": None})
    progress = []
    result = downloads.download_model("T-10A", tmp_path, progress=lambda received, total: progress.append((received, total)))
    assert progress[0] == (0, None)
    assert progress[-1] == (result.size_bytes, result.size_bytes)


def test_cancellation_before_start_or_during_stream_leaves_no_partial_files(tmp_path, fake_network):
    unopened = tmp_path / "not-created"
    with pytest.raises(downloads.DownloadCancelled):
        downloads.download_model("T-10A", unopened, cancel=lambda: True)
    assert not unopened.exists()
    fake_network()
    state = {"cancel": False}
    def progress(received, total):
        if received >= 31:
            state["cancel"] = True
    with pytest.raises(downloads.DownloadCancelled):
        downloads.download_model("T-10A", tmp_path, progress=progress, cancel=lambda: state["cancel"])
    assert artifact_names(tmp_path) == []


@pytest.mark.parametrize("url", ["http://cmsimages.sunhydraulics.com/file.stp", "https://example.com/file.stp",
                               "https://cmsimages.sunhydraulics.com:8443/file.stp", "https://user:secret@cmsimages.sunhydraulics.com/file.stp"])
def test_redirects_cannot_leave_the_official_https_origin(url):
    handler = downloads._OfficialRedirectHandler()
    with pytest.raises(downloads.DownloadError, match="official HTTPS host"):
        handler.redirect_request(Request(downloads.url_for_code("T-10A")), None, 302, "Found", {}, url)


def test_same_host_https_redirect_is_allowed_but_final_response_origin_is_checked(tmp_path, fake_network):
    handler = downloads._OfficialRedirectHandler()
    redirected = downloads.url_for_code("T-10A") + "?version=1"
    request = handler.redirect_request(Request(downloads.url_for_code("T-10A")), None, 302, "Found", {}, redirected)
    assert request.full_url == redirected
    fake_network(url="https://example.com/model.stp")
    with pytest.raises(downloads.DownloadError, match="official HTTPS host"):
        downloads.download_model("T-10A", tmp_path)
    assert artifact_names(tmp_path) == []


@pytest.mark.parametrize("status,reason", [(404, "No official STEP model"), (403, "denied access"), (500, "HTTP 500")])
def test_http_errors_are_explicit_and_make_exactly_one_attempt(tmp_path, monkeypatch, status, reason):
    calls = []
    def failure(url):
        calls.append(url)
        raise HTTPError(url, status, "Synthetic response", {}, None)
    monkeypatch.setattr(downloads, "_open_response", failure)
    with pytest.raises(downloads.DownloadError, match=reason):
        downloads.download_model("T-10A", tmp_path)
    assert len(calls) == 1
    assert artifact_names(tmp_path) == []


def test_network_and_overall_timeouts_leave_no_partial_models(tmp_path, fake_network, monkeypatch):
    def offline(*args):
        raise URLError("Synthetic connection timeout")
    monkeypatch.setattr(downloads, "_open_response", offline)
    with pytest.raises(downloads.DownloadError, match="Unable to download"):
        downloads.download_model("T-10A", tmp_path)
    clock = [0.0]
    monkeypatch.setattr(downloads.time, "monotonic", lambda: clock[0])
    def advance():
        clock[0] += downloads.MAX_DOWNLOAD_SECONDS + 1
    fake_network(on_read=advance)
    with pytest.raises(downloads.DownloadError, match="total time limit"):
        downloads.download_model("T-10A", tmp_path)
    assert artifact_names(tmp_path) == []


def test_manifest_failure_rolls_back_only_its_new_model_and_preserves_other_downloads(tmp_path, fake_network, monkeypatch):
    fake_network()
    prior = downloads.download_model("T-10A", tmp_path)
    manifest = (tmp_path / downloads.MANIFEST_NAME).read_bytes()
    def disk_full(*args):
        raise OSError("Synthetic disk full")
    monkeypatch.setattr(downloads, "_store_manifest", disk_full)
    with pytest.raises(downloads.DownloadError, match="Unable to store"):
        downloads.download_model("T-11A", tmp_path)
    assert Path(prior.path).read_bytes() == STEP_BYTES
    assert (tmp_path / downloads.MANIFEST_NAME).read_bytes() == manifest
    assert set(artifact_names(tmp_path)) == {"T-10A.stp", downloads.MANIFEST_NAME}


def test_missing_cached_file_cannot_silently_adopt_changed_published_geometry(tmp_path, fake_network):
    fake_network()
    prior = downloads.download_model("T-10A", tmp_path)
    Path(prior.path).unlink()
    old_manifest = (tmp_path / downloads.MANIFEST_NAME).read_bytes()
    fake_network(data=STEP_BYTES.replace(b"Synthetic test only", b"Changed remote data"))
    with pytest.raises(downloads.DownloadError, match="differs from the recorded official SHA256"):
        downloads.download_model("T-10A", tmp_path)
    assert not Path(prior.path).exists()
    assert (tmp_path / downloads.MANIFEST_NAME).read_bytes() == old_manifest


def _concurrent_download_process(code, directory, barrier, output):
    """Spawn-safe worker: synchronize before commit, never inside its lock."""
    body = STEP_BYTES.replace(b"Synthetic test only", code.encode("ascii"))
    class Response(FakeResponse):
        def read1(self, size):
            chunk = super().read1(size)
            if not chunk:
                barrier.wait(timeout=10)
            return chunk
        read = read1
    downloads._open_response = lambda url: Response(data=body, url=url)
    store = downloads._store_manifest
    def slow_store(directory, data):
        # Simulate a slow disk after each process has loaded its manifest.
        # Without an OS transaction lock both stale snapshots overwrite each
        # other; with it the second process cannot load until the first commits.
        time.sleep(0.25)
        store(directory, data)
    downloads._store_manifest = slow_store
    try:
        result = downloads.download_model(code, directory)
        output.put({"code": code, "ok": True, "sha256": result.sha256})
    except BaseException as exc:
        output.put({"code": code, "ok": False, "error": repr(exc)})


def _hold_manifest_lock_process(directory, ready, release):
    with downloads._manifest_commit_lock(Path(directory), timeout_seconds=5):
        ready.set()
        release.wait(timeout=10)


def test_independent_application_processes_keep_both_models_and_provenance(tmp_path):
    context = multiprocessing.get_context("spawn")
    barrier, output = context.Barrier(2), context.Queue()
    codes = ("T-TESTA", "T-TESTB")
    processes = [context.Process(target=_concurrent_download_process, args=(code, str(tmp_path), barrier, output)) for code in codes]
    try:
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=15)
        assert not any(process.is_alive() for process in processes), "Concurrent commits did not finish"
        results = [output.get(timeout=3) for _ in processes]
        assert all(result["ok"] for result in results), results
        assert all(process.exitcode == 0 for process in processes)
        manifest = json.loads((tmp_path / downloads.MANIFEST_NAME).read_text(encoding="utf-8"))
        assert set(manifest["models"]) == set(codes)
        for code in codes:
            expected = STEP_BYTES.replace(b"Synthetic test only", code.encode("ascii"))
            assert (tmp_path / (code + ".stp")).read_bytes() == expected
            assert manifest["models"][code]["sha256"] == hashlib.sha256(expected).hexdigest()
        assert set(artifact_names(tmp_path)) == {downloads.MANIFEST_NAME, "T-TESTA.stp", "T-TESTB.stp"}
        assert (tmp_path / downloads.LOCK_NAME).is_file()
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join(timeout=3)
        output.close()
        output.join_thread()


def test_another_process_lock_has_bounded_wait_and_can_be_cancelled(tmp_path, monkeypatch):
    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    process = context.Process(target=_hold_manifest_lock_process, args=(str(tmp_path), ready, release))
    process.start()
    try:
        assert ready.wait(timeout=5), "Lock-holder process did not start"
        monkeypatch.setattr(downloads, "_open_response", lambda *args: pytest.fail("No network call should start while the local library is locked"))
        monkeypatch.setattr(downloads, "MANIFEST_LOCK_TIMEOUT_SECONDS", 0.12)
        with pytest.raises(downloads.DownloadError, match="lock wait timed out"):
            downloads.download_model("T-10A", tmp_path)
        monkeypatch.setattr(downloads, "MANIFEST_LOCK_TIMEOUT_SECONDS", 5.0)
        cancelled = threading.Event()
        timer = threading.Timer(0.12, cancelled.set)
        timer.start()
        began = time.monotonic()
        try:
            with pytest.raises(downloads.DownloadCancelled):
                downloads.download_model("T-10A", tmp_path, cancel=cancelled.is_set)
            assert time.monotonic() - began < 2
        finally:
            timer.cancel()
            timer.join(timeout=2)
        assert artifact_names(tmp_path) == []
    finally:
        release.set()
        process.join(timeout=5)
        if process.is_alive():
            process.terminate()
            process.join(timeout=3)
    # Cancellation/timeout released this process's own handles too.
    with downloads._manifest_commit_lock(tmp_path, timeout_seconds=1):
        assert (tmp_path / downloads.LOCK_NAME).is_file()
