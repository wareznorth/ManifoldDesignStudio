"""AI protocol and credential checks use only synthetic local HTTP servers."""
import base64
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from types import SimpleNamespace

import pytest

from manifold_studio import ai_connection as ai


def event(data, name=None):
    return ((f"event: {name}\n" if name else "") + "data: " + (data if isinstance(data, str) else json.dumps(data)) + "\n\n").encode()


def completed(text=""):
    return {"type": "response.completed", "response": {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]}}


@pytest.fixture
def server():
    state = {"body": b"", "status": 200, "content_type": "text/event-stream", "requests": [], "headers": {}}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers.get("Content-Length", 0))
            state["requests"].append((self.path, dict(self.headers), json.loads(self.rfile.read(size))))
            self.send_response(state["status"])
            self.send_header("Content-Type", state["content_type"])
            for key, value in state["headers"].items():
                self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(state["body"])
            except (BrokenPipeError, ConnectionResetError):
                pass
        def log_message(self, *args):
            pass
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state["url"] = f"http://127.0.0.1:{http.server_port}/v1"
    yield state
    http.shutdown()
    http.server_close()
    thread.join(timeout=2)


@pytest.mark.parametrize("url", ["http://example.com/v1", "http://192.168.1.4/v1", "http://localhost.example.com/v1", "https://user:secret@api.openai.com/v1", "https://api.openai.com/v1?key=secret", "https://api.openai.com/v1#key", "https://api.openai.com\\evil/v1", "ftp://example.com/v1", "https://api.openai.com:99999/v1", "https://api.openai.com/%\nkey"])
def test_unsafe_urls_are_rejected_without_a_request(url):
    with pytest.raises(ai.AIConnectionError):
        ai.AIConfig(base_url=url).validate()


@pytest.mark.parametrize("url,expected", [(" https://API.OPENAI.COM:443/v1/ ", "https://api.openai.com/v1"), ("http://localhost:1234/v1/", "http://localhost:1234/v1"), ("http://127.0.0.2/v1", "http://127.0.0.2/v1"), ("http://[::1]:1234/v1", "http://[::1]:1234/v1")])
def test_url_canonicalization_and_local_http(url, expected):
    assert ai.AIConfig(base_url=url).validate().base_url == expected


@pytest.mark.parametrize("field,value", [("provider", "unknown"), ("model", ""), ("model", "gpt\nsecret"), ("timeout_seconds", 0), ("timeout_seconds", float("inf")), ("timeout_seconds", True)])
def test_invalid_connection_settings(field, value):
    config = ai.AIConfig()
    setattr(config, field, value)
    with pytest.raises(ai.AIConnectionError):
        config.validate()


def test_openai_stream_translates_deltas_and_requires_completed_event(server):
    server["body"] = (b": keep-alive\n\n" + event({"type": "response.output_text.delta", "delta": "Pump "}) +
                      event({"type": "response.output_text.delta", "delta": "P1"}) + event(completed("Pump P1")))
    parts = []
    config = ai.AIConfig(base_url=server["url"])
    assert ai.stream_response(config, "synthetic-test-key", [{"role": "user", "content": "Explain"}], on_delta=parts.append, json_mode=True) == "Pump P1"
    assert parts == ["Pump ", "P1"]
    path, headers, body = server["requests"][0]
    assert path == "/v1/responses"
    assert headers["Authorization"] == "Bearer synthetic-test-key"
    assert body["store"] is False and body["stream"] is True
    assert body["text"]["format"]["type"] == "json_object"
    assert body["input"] == [{"role": "user", "content": "Explain"}]


def test_chat_stream_supports_local_server_without_key(server):
    server["body"] = (event({"choices": [{"delta": {"content": "Valve "}, "finish_reason": None}]}) +
                      event({"choices": [{"delta": {"content": "A"}, "finish_reason": None}]}) +
                      event({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + event("[DONE]"))
    config = ai.AIConfig(provider="compatible", base_url=server["url"], model="local-model")
    assert ai.stream_response(config, "", [{"role": "user", "content": "Explain"}]) == "Valve A"
    path, headers, body = server["requests"][0]
    assert path == "/v1/chat/completions" and "Authorization" not in headers
    assert body["messages"][0]["content"] == "Explain"
    assert "store" not in body and "reasoning" not in body


def test_openai_final_message_fallback_does_not_duplicate_streamed_content(server):
    server["body"] = event(completed("Complete text"))
    assert ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}]) == "Complete text"


@pytest.mark.parametrize("body", [event({"type": "response.output_text.delta", "delta": "Partial"}),
    event({"type": "response.output_text.delta", "delta": "Partial"}) + event({"type": "response.incomplete", "response": {"status": "incomplete"}}),
    event({"type": "response.refusal.delta", "delta": "private provider body"}),
    event({"type": "response.failed", "response": {"error": {"message": "private provider body"}}}),
    event({"type": "response.completed", "response": {"status": "incomplete"}}),
    event({"type": "response.completed"}),
    event("malformed json"),
    event(completed("")),
    ])
def test_incomplete_refused_empty_and_malformed_streams_never_return_partial_text(server, body):
    server["body"] = body
    with pytest.raises(ai.AIConnectionError) as caught:
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}])
    assert "private provider body" not in str(caught.value)


@pytest.mark.parametrize("finish", ["length", "content_filter", "tool_calls"])
def test_chat_incomplete_or_unsupported_completions_cannot_become_proposals(server, finish):
    server["body"] = event({"choices": [{"delta": {"content": "partial"}, "finish_reason": finish}]})
    with pytest.raises(ai.AIConnectionError):
        ai.stream_response(ai.AIConfig(provider="compatible", base_url=server["url"]), "", [{"role": "user", "content": "test"}])


def test_json_response_fallback(server):
    server["content_type"] = "application/json"
    server["body"] = json.dumps(completed("hello")["response"]).encode()
    assert ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}]) == "hello"


def test_cancelled_stream_discards_partial_result_and_closes(server):
    server["body"] = event({"type": "response.output_text.delta", "delta": "partial"}) + event(completed("partial"))
    cancel = threading.Event()
    with pytest.raises(ai.RequestCancelled):
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}], on_delta=lambda _: cancel.set(), cancel=cancel)
    assert len(server["requests"]) == 1


def test_cancel_before_request_does_not_contact_server(server):
    with pytest.raises(ai.RequestCancelled):
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}], cancel=lambda: True)
    assert not server["requests"]


def test_redirect_is_not_followed_or_allowed_to_forward_authorization(server):
    server["status"] = 307
    server["headers"] = {"Location": server["url"] + "/secret-recipient"}
    with pytest.raises(ai.AIConnectionError, match="redirect"):
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}])
    assert len(server["requests"]) == 1


@pytest.mark.parametrize("status,match", [(401, "key"), (403, "key"), (429, "limit"), (500, "could not")])
def test_error_messages_omit_sensitive_provider_body_and_do_not_retry(server, status, match):
    server["status"] = status
    server["body"] = b'{"error":{"message":"private-key-and-project-content"}}'
    with pytest.raises(ai.AIConnectionError, match=match) as caught:
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "private question"}])
    assert "private" not in str(caught.value) and "test-key" not in str(caught.value)
    assert len(server["requests"]) == 1


def test_bounded_requests_and_responses(server, monkeypatch):
    monkeypatch.setattr(ai, "MAX_REQUEST_BYTES", 100)
    with pytest.raises(ai.AIConnectionError, match="too large"):
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "x" * 500}])
    assert not server["requests"]
    monkeypatch.setattr(ai, "MAX_REQUEST_BYTES", 1_000_000)
    monkeypatch.setattr(ai, "MAX_RESPONSE_BYTES", 50)
    server["body"] = event({"type": "response.output_text.delta", "delta": "x" * 100})
    with pytest.raises(ai.AIConnectionError, match="too large"):
        ai.stream_response(ai.AIConfig(base_url=server["url"]), "test-key", [{"role": "user", "content": "test"}])


def test_settings_are_opt_in_metadata_only_and_do_not_create_files_on_load(tmp_path):
    store = ai.AISettingsStore(tmp_path / "ai")
    assert store.load() == ai.AIConfig()
    assert not store.directory.exists()
    config = ai.AIConfig(provider="compatible", base_url="http://localhost:1234/v1/", model="a-model")
    store.save(config)
    assert store.load() == config
    assert set(json.loads((store.directory / "connection.json").read_text())) == {"provider", "base_url", "model", "timeout_seconds"}


def test_environment_key_is_never_reused_for_custom_endpoint_or_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    store = ai.AISettingsStore(tmp_path)
    assert store.get_key(ai.AIConfig()) == "synthetic-environment-key"
    assert store.get_key(ai.AIConfig(base_url="https://custom.example/v1")) == ""
    assert store.get_key(ai.AIConfig(provider="compatible")) == ""
    assert store.get_key(ai.AIConfig(base_url="https://api.openai.com:8443/v1")) == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI credential round trip")
def test_windows_protected_key_roundtrip_is_scoped_and_never_saved_in_plaintext(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = ai.AISettingsStore(tmp_path)
    config = ai.AIConfig()
    secret = "synthetic-windows-key-only"
    assert not store.has_saved_key(config)
    store.save_key(config, secret)
    assert store.has_saved_key(config)
    assert not store.has_saved_key(ai.AIConfig(provider="compatible"))
    assert not store.has_saved_key(ai.AIConfig(base_url="https://custom.example/v1"))
    assert store.get_key(config) == secret
    assert store.get_key(ai.AIConfig(provider="compatible")) == ""
    assert store.get_key(ai.AIConfig(base_url="https://custom.example/v1")) == ""
    assert all(secret.encode() not in file.read_bytes() for file in tmp_path.iterdir())
    store.forget_key(config)
    assert not store.has_saved_key(config)
    assert store.get_key(config) == ""


def test_other_systems_have_no_plaintext_key_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, "os", SimpleNamespace(name="posix"))
    with pytest.raises(ai.AIConnectionError, match="Windows"):
        ai.AISettingsStore(tmp_path).save_key(ai.AIConfig(), "synthetic-key")
    assert not list(tmp_path.iterdir())


def test_failed_atomic_settings_write_preserves_previous_file(tmp_path, monkeypatch):
    store = ai.AISettingsStore(tmp_path)
    config = ai.AIConfig()
    store.save(config)
    before = (tmp_path / "connection.json").read_bytes()
    monkeypatch.setattr(ai.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("synthetic")))
    with pytest.raises(ai.AIConnectionError):
        store.save(ai.AIConfig(model="changed"))
    assert (tmp_path / "connection.json").read_bytes() == before
    assert list(tmp_path.iterdir()) == [tmp_path / "connection.json"]
