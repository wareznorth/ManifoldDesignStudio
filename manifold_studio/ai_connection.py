"""Optional, bounded AI HTTP connections and per-user encrypted credentials.

No network access occurs on import or while loading preferences. The caller
starts each request explicitly and owns its worker thread and UI cancellation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import base64
import ctypes
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import socket
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__

MAX_REQUEST_BYTES = 1_000_000
MAX_RESPONSE_BYTES = 2_000_000
MAX_TEXT_CHARS = 150_000
MAX_LINE_BYTES = 128_000
MAX_SETTINGS_BYTES = 16_384


class AIConnectionError(ValueError):
    """A connection or credential problem safe to display without secrets."""


class RequestCancelled(AIConnectionError):
    pass


@dataclass
class AIConfig:
    provider: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-6.1-terra"
    timeout_seconds: float = 60

    def validate(self):
        if self.provider not in ("openai", "compatible"):
            raise AIConnectionError("Choose OpenAI or an OpenAI-compatible connection.")
        if not isinstance(self.base_url, str) or not self.base_url.strip() or len(self.base_url) > 2048:
            raise AIConnectionError("Enter an API base URL.")
        raw = self.base_url.strip()
        if any(ord(c) < 33 for c in raw) or "\\" in raw:
            raise AIConnectionError("The API URL contains unsupported characters.")
        try:
            parts = urlsplit(raw)
            host, port = parts.hostname, parts.port
            if (parts.scheme not in ("https", "http") or not host or
                    parts.username is not None or parts.password is not None or
                    parts.query or parts.fragment or "%" in host):
                raise ValueError()
            if parts.scheme == "http" and not _loopback(host):
                raise AIConnectionError("Remote API connections require HTTPS. HTTP is available only for a local server on localhost or a loopback address.")
            ascii_host = host.encode("idna").decode("ascii").lower()
            if any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-.:" for c in ascii_host):
                raise ValueError()
            if ":" in ascii_host:
                ipaddress.IPv6Address(ascii_host)
                ascii_host = "[" + ascii_host + "]"
            if port is not None and not 1 <= port <= 65535:
                raise ValueError()
            authority = ascii_host + (":" + str(port) if port is not None and port != (443 if parts.scheme == "https" else 80) else "")
            self.base_url = urlunsplit((parts.scheme, authority, parts.path.rstrip("/"), "", ""))
        except AIConnectionError:
            raise
        except (ValueError, UnicodeError):
            raise AIConnectionError("Enter a valid API base URL without a username, password, query, or fragment.") from None
        if not isinstance(self.model, str) or not self.model.strip() or len(self.model) > 160 or any(ord(c) < 32 for c in self.model):
            raise AIConnectionError("Enter a valid model ID.")
        self.model = self.model.strip()
        if (isinstance(self.timeout_seconds, bool) or not isinstance(self.timeout_seconds, (int, float)) or
                not math.isfinite(self.timeout_seconds) or not 5 <= self.timeout_seconds <= 180):
            raise AIConnectionError("The AI timeout must be between 5 and 180 seconds.")
        return self


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _official(config):
    parts = urlsplit(config.base_url)
    return config.provider == "openai" and parts.scheme == "https" and parts.hostname == "api.openai.com" and parts.port in (None, 443)


def _key_text(key):
    if not isinstance(key, str) or len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
        raise AIConnectionError("The API key contains unsupported characters.")
    return key


def _default_directory():
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / "AppData" / "Local") / "ManifoldStudio" / "ai"


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".ai-", suffix=".tmp", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError:
        raise AIConnectionError("AI preferences could not be saved. Check access to your local application-data folder.") from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_bounded(path, limit=MAX_SETTINGS_BYTES):
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise AIConnectionError("The saved AI preferences are too large. Configure the connection again.")
        return data
    except FileNotFoundError:
        return None
    except OSError:
        raise AIConnectionError("The saved AI preferences could not be read.") from None


def _scope(config):
    config.validate()
    return hashlib.sha256((config.provider + "\n" + config.base_url).encode("utf-8")).hexdigest()


def _protect(data, *, decrypt=False):
    if os.name != "nt":
        raise AIConnectionError("Remembering API keys requires Windows credential protection. Use a session key on this system.")
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), source_buffer)
    target = Blob()
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    # CRYPTPROTECT_UI_FORBIDDEN; scope is the current Windows user, never machine-wide.
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise AIConnectionError("Windows could not unlock the saved AI key. Enter the key again." if decrypt else "Windows could not protect the API key. Use a session key instead.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel.LocalFree(ctypes.cast(target.pbData, ctypes.c_void_p))


class AISettingsStore:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else _default_directory()

    def load(self):
        raw = _read_bounded(self.directory / "connection.json")
        if raw is None:
            return AIConfig()
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict) or set(data) != {"provider", "base_url", "model", "timeout_seconds"}:
                raise ValueError()
            return AIConfig(**data).validate()
        except (ValueError, TypeError, UnicodeError):
            raise AIConnectionError("The saved AI connection is invalid. Configure it again.") from None

    def save(self, config):
        config.validate()
        _atomic_write(self.directory / "connection.json", (json.dumps(asdict(config), indent=2) + "\n").encode("utf-8"))

    def has_saved_key(self, config):
        """Report this endpoint's saved envelope, excluding environment keys.

        The UI uses presence to preserve the user's Remember setting. Reading
        and decrypting the key remains get_key's separate responsibility.
        """
        try:
            return (self.directory / (_scope(config) + ".key")).is_file()
        except OSError:
            raise AIConnectionError("The saved AI key could not be checked.") from None

    def get_key(self, config):
        scope = _scope(config)
        raw = _read_bounded(self.directory / (scope + ".key"))
        if raw is not None:
            try:
                envelope = json.loads(raw.decode("utf-8"))
                if not isinstance(envelope, dict) or set(envelope) != {"format", "scope", "protected"} or envelope["format"] != "windows-dpapi-v1" or envelope["scope"] != scope:
                    raise ValueError()
                clear = _protect(base64.b64decode(envelope["protected"], validate=True), decrypt=True)
                payload = json.loads(clear.decode("utf-8"))
                if payload["scope"] != scope:
                    raise ValueError()
                return _key_text(payload["key"])
            except AIConnectionError:
                raise
            except (ValueError, KeyError, TypeError, UnicodeError):
                raise AIConnectionError("The saved AI key is invalid. Enter the key again.") from None
        if _official(config):
            return _key_text(os.environ.get("OPENAI_API_KEY", "").strip())
        return ""

    def save_key(self, config, key):
        scope = _scope(config)
        key = _key_text(key)
        if not key:
            raise AIConnectionError("Enter an API key before remembering it.")
        clear = json.dumps({"scope": scope, "key": key}).encode("utf-8")
        protected = _protect(clear)
        envelope = {"format": "windows-dpapi-v1", "scope": scope, "protected": base64.b64encode(protected).decode("ascii")}
        _atomic_write(self.directory / (scope + ".key"), json.dumps(envelope).encode("utf-8"))

    def forget_key(self, config):
        try:
            (self.directory / (_scope(config) + ".key")).unlink(missing_ok=True)
        except OSError:
            raise AIConnectionError("The saved API key could not be removed.") from None


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        raise AIConnectionError("The AI server redirected the request. Enter its final API base URL in Connection settings.")


def _cancelled(cancel):
    if cancel is not None and (cancel.is_set() if hasattr(cancel, "is_set") else cancel()):
        raise RequestCancelled("AI request stopped.")


def _request(config, key, messages, json_mode):
    if not isinstance(messages, (list, tuple)) or not 1 <= len(messages) <= 100:
        raise AIConnectionError("The AI conversation is too large. Start a new conversation.")
    clean = []
    for message in messages:
        if (not isinstance(message, dict) or message.get("role") not in ("system", "developer", "user", "assistant") or
                not isinstance(message.get("content"), str)):
            raise AIConnectionError("The AI conversation contains an unsupported message.")
        clean.append({"role": message["role"], "content": message["content"]})
    if config.provider == "openai":
        payload = {"model": config.model, "input": clean, "stream": True, "store": False, "max_output_tokens": 8000}
        if _official(config) and config.model.startswith("gpt-6"):
            payload["reasoning"] = {"effort": "low"}
        if json_mode:
            payload["text"] = {"format": {"type": "json_object"}}
        suffix = "/responses"
    else:
        payload = {"model": config.model, "messages": clean, "stream": True, "max_tokens": 8000}
        suffix = "/chat/completions"
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(data) > MAX_REQUEST_BYTES:
        raise AIConnectionError("The AI request is too large. Reduce the conversation or project context.")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream, application/json", "User-Agent": f"ManifoldDesignStudio/{__version__}", "Accept-Encoding": "identity"}
    if key:
        headers["Authorization"] = "Bearer " + key
    return Request(config.base_url + suffix, data=data, headers=headers, method="POST")


def _response_text(data, provider):
    if not isinstance(data, dict):
        raise AIConnectionError("The AI server returned an invalid response.")
    if provider == "openai":
        if data.get("status") not in (None, "completed"):
            raise AIConnectionError("The AI response was incomplete. Try a shorter request.")
        pieces = []
        for item in data.get("output", []):
            for content in item.get("content", []) if isinstance(item, dict) else []:
                if content.get("type") == "refusal":
                    raise AIConnectionError("The AI provider declined this request. Rephrase it and try again.")
                if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                    pieces.append(content["text"])
        return "".join(pieces)
    choices = data.get("choices", [])
    if not choices or not isinstance(choices[0], dict):
        raise AIConnectionError("The AI server returned an invalid response.")
    choice = choices[0]
    message = choice.get("message", {})
    if choice.get("finish_reason") not in (None, "stop") or message.get("refusal"):
        raise AIConnectionError("The AI response was incomplete or declined. Try a shorter request.")
    value = message.get("content", "")
    if not isinstance(value, str):
        raise AIConnectionError("The AI server returned unsupported response content.")
    return value


def stream_response(config, api_key, messages, *, on_delta=None, cancel=None, json_mode=False):
    """Return complete text and optionally emit deltas; never retry a paid request.

    A cancelled caller discards partial output. Network reads have a finite
    timeout, and request duration is checked between events. All error messages
    intentionally omit server bodies, credentials, and request content.
    """
    config.validate()
    key = _key_text(api_key)
    if config.provider == "openai" and not key:
        raise AIConnectionError("Enter an OpenAI API key in Connection settings.")
    _cancelled(cancel)
    request = _request(config, key, messages, json_mode)
    deadline = time.monotonic() + config.timeout_seconds
    pieces, text_size, received, finished = [], 0, 0, False

    def check():
        _cancelled(cancel)
        if time.monotonic() > deadline:
            raise AIConnectionError("The AI request timed out. Try again or increase the connection timeout.")

    def emit(delta):
        nonlocal text_size
        if not isinstance(delta, str):
            raise AIConnectionError("The AI server returned invalid text.")
        text_size += len(delta)
        if text_size > MAX_TEXT_CHARS:
            raise AIConnectionError("The AI response is too large. Try a shorter request.")
        pieces.append(delta)
        if on_delta is not None:
            on_delta(delta)

    def consume(raw, event_name):
        nonlocal finished
        if raw == "[DONE]":
            if config.provider == "compatible":
                finished = True
            return
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError):
            raise AIConnectionError("The AI server returned malformed streaming data.") from None
        if not isinstance(event, dict):
            raise AIConnectionError("The AI server returned malformed streaming data.")
        if config.provider == "openai":
            kind = event.get("type", event_name)
            if kind == "response.output_text.delta":
                emit(event.get("delta"))
            elif kind in ("error", "response.failed", "response.incomplete", "response.refusal.delta", "response.refusal.done"):
                raise AIConnectionError("The AI response failed, was incomplete, or was declined. Try a shorter request.")
            elif kind == "response.completed":
                response = event.get("response", {})
                if not isinstance(response, dict) or response.get("status") != "completed" or response.get("error"):
                    raise AIConnectionError("The AI response was incomplete. Try a shorter request.")
                completed_text = _response_text(response, "openai")
                if not pieces and completed_text:
                    emit(completed_text)
                finished = True
        else:
            if "error" in event:
                raise AIConnectionError("The AI server could not complete the request.")
            choices = event.get("choices", [])
            if choices:
                choice = choices[0]
                delta = choice.get("delta", {})
                if delta.get("refusal") or choice.get("finish_reason") not in (None, "stop"):
                    raise AIConnectionError("The AI response was incomplete or declined. Try a shorter request.")
                if delta.get("content") is not None:
                    emit(delta["content"])
                if choice.get("finish_reason") == "stop":
                    finished = True

    try:
        with build_opener(_NoRedirects()).open(request, timeout=config.timeout_seconds) as response:
            check()
            if response.getcode() != 200:
                raise AIConnectionError("The AI server returned an unexpected HTTP status.")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type == "application/json":
                data = response.read(MAX_RESPONSE_BYTES + 1)
                check()
                if len(data) > MAX_RESPONSE_BYTES:
                    raise AIConnectionError("The AI response is too large.")
                emit(_response_text(json.loads(data.decode("utf-8")), config.provider))
                finished = True
            else:
                event_lines, event_name = [], ""
                while not finished:
                    check()
                    line = response.readline(MAX_LINE_BYTES + 1)
                    received += len(line)
                    if received > MAX_RESPONSE_BYTES or len(line) > MAX_LINE_BYTES:
                        raise AIConnectionError("The AI response is too large.")
                    check()
                    if not line:
                        if event_lines:
                            consume("\n".join(event_lines), event_name)
                        break
                    decoded = line.decode("utf-8").rstrip("\r\n")
                    if not decoded:
                        if event_lines:
                            consume("\n".join(event_lines), event_name)
                        event_lines, event_name = [], ""
                    elif decoded.startswith("data:"):
                        event_lines.append(decoded[5:].lstrip(" "))
                    elif decoded.startswith("event:"):
                        event_name = decoded[6:].strip()
                if not finished:
                    raise AIConnectionError("The AI connection ended before its response was complete. Try again.")
    except (AIConnectionError, RequestCancelled):
        raise
    except HTTPError as exc:
        if exc.code in (401, 403):
            message = "The AI server rejected the API key or model access. Check Connection settings."
        elif exc.code == 429:
            message = "The AI provider's rate or usage limit was reached. Check your API account or try again later."
        elif 300 <= exc.code < 400:
            message = "The AI server redirected the request. Enter its final API base URL in Connection settings."
        else:
            message = "The AI server could not complete the request. Check the model ID and API base URL."
        exc.close()
        raise AIConnectionError(message) from None
    except (TimeoutError, socket.timeout):
        _cancelled(cancel)
        raise AIConnectionError("The AI request timed out. Try again or increase the connection timeout.") from None
    except (URLError, OSError):
        _cancelled(cancel)
        raise AIConnectionError("Could not connect to the AI server. Check the address, network, and TLS certificate.") from None
    except (ValueError, UnicodeError, KeyError, TypeError, AttributeError):
        raise AIConnectionError("The AI server returned an invalid response.") from None
    check()
    text = "".join(pieces)
    if not text.strip():
        raise AIConnectionError("The AI server returned no text. Check the model and try again.")
    return text
