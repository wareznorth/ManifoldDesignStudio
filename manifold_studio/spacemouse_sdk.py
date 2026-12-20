"""Own ctypes adapter for the official 3Dconnexion SDK 4 Navigation Library.

The ABI was checked against the installed official Navigation3D XML/interop
metadata. No SDK implementation, header, sample, or binary is bundled here.
The driver-installed System32/TDxNavLib.dll supplies navigation and profiles.
"""
from __future__ import annotations

import ctypes as C
from dataclasses import dataclass
from enum import IntEnum
import math
import os
from pathlib import Path
import threading
from typing import Any, Callable


SDK_ATTRIBUTION = (
    "3D input device development tools and related technology are provided under "
    "license from 3Dconnexion. © 3Dconnexion 1992 - 2021. All rights reserved."
)


class ValueType(IntEnum):
    AUTO = -2
    UNKNOWN = -1
    VOID_POINTER = 0
    BOOL = 1
    INT = 2
    FLOAT = 3
    DOUBLE = 4
    POINT = 5
    VECTOR = 6
    MATRIX = 7
    STRING = 8
    ACTION_NODES = 9
    PLANE = 10
    BOX = 11
    FRUSTUM = 12
    CSTR = 13
    IMAGE_ARRAY = 14


NO_ERROR = 0
ERROR_NOT_IMPLEMENTED = 0x80040028
ERROR_INVALID_OPERATION = 0x80040001
ERROR_INVALID_DATA = 0x80040016
ERROR_NO_DATA = 0x80040078
OPTIONS_COLUMN_VECTORS = 2


class SDKError(RuntimeError):
    pass


class SDKUnavailable(SDKError):
    pass


@dataclass(frozen=True)
class SDKValue:
    type: ValueType
    value: Any


@dataclass(frozen=True)
class AccessorSpec:
    name: str
    type: ValueType
    get: Callable[[], Any] | None = None
    set: Callable[[Any], Any] | None = None


class NativeArray(C.Structure):
    _fields_ = [("pointer", C.c_void_p), ("length", C.c_size_t)]


class ValueUnion(C.Union):
    _fields_ = [("boolean", C.c_uint32), ("integer", C.c_int32),
                ("single", C.c_float), ("double", C.c_double),
                ("point", C.c_double * 3), ("vector", C.c_double * 3),
                ("matrix", C.c_double * 16), ("plane", C.c_double * 4),
                ("box", C.c_double * 6), ("frustum", C.c_double * 6),
                ("array", NativeArray), ("pointer", C.c_void_p)]


class NativeValue(C.Structure):
    _fields_ = [("type", C.c_int32), ("data", ValueUnion)]


class CreateOptions(C.Structure):
    _fields_ = [("size", C.c_uint32), ("multi_threaded", C.c_uint32), ("options", C.c_int32)]


PropertyCallback = C.CFUNCTYPE(C.c_uint32, C.c_uint64, C.c_char_p, C.POINTER(NativeValue))


class NativeAccessor(C.Structure):
    _fields_ = [("name", C.c_char_p), ("get", PropertyCallback),
                ("set", PropertyCallback), ("param", C.c_uint64)]


_SESSIONS: dict[int, "NavigationSession"] = {}
_ARRAY_FIELDS = {ValueType.POINT: ("point", 3), ValueType.VECTOR: ("vector", 3),
                 ValueType.MATRIX: ("matrix", 16), ValueType.PLANE: ("plane", 4),
                 ValueType.BOX: ("box", 6), ValueType.FRUSTUM: ("frustum", 6)}


def _text(value: str) -> bytes:
    if not isinstance(value, str) or not value or "\0" in value:
        raise SDKError("SDK names must be nonempty text without a NUL character.")
    encoded = value.encode("utf-8")
    if len(encoded) > 4096:
        raise SDKError("SDK text exceeds the supported size.")
    return encoded


def _numbers(value, count):
    try:
        result = tuple(float(item) for item in value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise SDKError("SDK geometry must be a finite numeric sequence.") from exc
    if len(result) != count or not all(math.isfinite(item) for item in result):
        raise SDKError(f"SDK geometry requires {count} finite values.")
    return result


def decode_value(native: NativeValue) -> SDKValue:
    try:
        kind = ValueType(native.type)
    except ValueError as exc:
        raise SDKError("Unsupported SDK value type.") from exc
    if kind == ValueType.BOOL:
        value = bool(native.data.boolean)
    elif kind == ValueType.INT:
        value = int(native.data.integer)
    elif kind == ValueType.FLOAT:
        value = float(native.data.single)
    elif kind == ValueType.DOUBLE:
        value = float(native.data.double)
    elif kind in _ARRAY_FIELDS:
        field, size = _ARRAY_FIELDS[kind]
        value = tuple(getattr(native.data, field))
        _numbers(value, size)
    else:
        raise SDKError(f"SDK value {kind.name} is not supported by this application adapter.")
    if isinstance(value, float) and not math.isfinite(value):
        raise SDKError("SDK scalar must be finite.")
    return SDKValue(kind, value)


def _fill_value(native: NativeValue, value: SDKValue, pin: Callable[[bytes], int]):
    kind = ValueType(value.type)
    raw = value.value
    native.type = int(kind)
    if kind == ValueType.BOOL:
        if type(raw) is not bool:
            raise SDKError("SDK Boolean values must be true or false.")
        native.data.boolean = int(raw)
    elif kind == ValueType.INT:
        if type(raw) is not int or not -(1 << 31) <= raw < 1 << 31:
            raise SDKError("SDK integers must fit signed 32-bit values.")
        native.data.integer = raw
    elif kind in (ValueType.FLOAT, ValueType.DOUBLE):
        number = float(raw)
        if not math.isfinite(number):
            raise SDKError("SDK scalar must be finite.")
        if kind == ValueType.FLOAT:
            native.data.single = number
            if not math.isfinite(native.data.single):
                raise SDKError("SDK float overflows its native type.")
        else:
            native.data.double = number
    elif kind in _ARRAY_FIELDS:
        field, count = _ARRAY_FIELDS[kind]
        target = getattr(native.data, field)
        for index, item in enumerate(_numbers(raw, count)):
            target[index] = item
    else:
        raise SDKError(f"Cannot publish unsupported SDK value {kind.name}.")


class _NativeAPI:
    def __init__(self, path: str | Path | None = None):
        if os.name != "nt":
            raise SDKUnavailable("3Dconnexion SDK navigation currently requires Windows.")
        path = Path(path) if path is not None else Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/TDxNavLib.dll"
        if not path.is_absolute() or not path.is_file():
            raise SDKUnavailable("Install 3DxWare with its Navigation Library (TDxNavLib.dll).")
        self.path = str(path.resolve())
        try:
            # Only the explicit driver path and system dependencies are searched.
            self.library = C.CDLL(self.path, winmode=0x100 | 0x800)
            signatures = {
                "NlCreate": ([C.POINTER(C.c_uint64), C.c_char_p, C.POINTER(NativeAccessor), C.c_uint32, C.POINTER(CreateOptions)], C.c_int32),
                "NlClose": ([C.c_uint64], C.c_int32),
                "NlReadValue": ([C.c_uint64, C.c_char_p, C.POINTER(NativeValue)], C.c_int32),
                "NlWriteValue": ([C.c_uint64, C.c_char_p, C.POINTER(NativeValue)], C.c_int32),
            }
            for name, (arguments, result) in signatures.items():
                function = getattr(self.library, name)
                function.argtypes, function.restype = arguments, result
        except (OSError, AttributeError) as exc:
            raise SDKUnavailable(f"Could not load the installed 3Dconnexion Navigation Library: {exc}") from exc

    def create(self, handle, name, accessors, count, options):
        return self.library.NlCreate(C.byref(handle), name, accessors, count, C.byref(options))

    def close(self, handle):
        return self.library.NlClose(handle)

    def read(self, handle, name, value):
        return self.library.NlReadValue(handle, name, C.byref(value))

    def write(self, handle, name, value):
        return self.library.NlWriteValue(handle, name, C.byref(value))


class NavigationSession:
    """Single-threaded official SDK connection to typed camera/property accessors.

    Matrices are passed without transposition in the SDK's default column-major
    array order: right, up, eye, then position. The caller supplies and accepts
    the actual camera-to-world transformation.
    """
    def __init__(self, name: str, accessors: list[AccessorSpec], *, api=None,
                 library_path=None, options: int = 0):
        self.name = name
        self.accessors = tuple(accessors)
        names = [spec.name for spec in self.accessors]
        if len(names) != len(set(names)) or not 1 <= len(names) <= 256:
            raise SDKError("SDK accessor names must be unique, with at most 256 properties.")
        for spec in self.accessors:
            _text(spec.name)
            ValueType(spec.type)
            if spec.get is None and spec.set is None:
                raise SDKError("Each SDK property needs a getter or setter.")
        _text(name)
        self._api, self._library_path = api, library_path
        self._options = int(options)
        self._handle = 0
        self._thread = None
        self._callbacks = []
        self._names = []
        self._native_accessors = None
        self._strings = {}
        self.status = "3Dconnexion SDK navigation has not started."
        self.last_error = ""

    @property
    def opened(self):
        return bool(self._handle)

    @property
    def handle(self):
        return self._handle

    @property
    def library_path(self):
        return getattr(self._api, "path", None)

    def _pin(self, payload):
        if payload not in self._strings:
            if len(self._strings) >= 256:
                raise SDKError("SDK string storage is full for this session.")
            self._strings[payload] = C.create_string_buffer(payload)
        return C.addressof(self._strings[payload])

    def _callback(self, spec: AccessorSpec, write: bool):
        def callback(param, name, value):
            if threading.get_ident() != self._thread:
                self.last_error = "SDK callback arrived on an unexpected thread."
                return ERROR_INVALID_OPERATION
            try:
                if not value or not name or name.decode("utf-8") != spec.name:
                    return ERROR_INVALID_DATA
                if write:
                    decoded = decode_value(value.contents)
                    if decoded.type != spec.type:
                        return ERROR_INVALID_DATA
                    outcome = spec.set(decoded.value)
                    return ERROR_NO_DATA if outcome is False else NO_ERROR
                result = spec.get()
                if result is None:
                    return ERROR_NO_DATA
                result = result if isinstance(result, SDKValue) else SDKValue(spec.type, result)
                if result.type != spec.type:
                    return ERROR_INVALID_DATA
                _fill_value(value.contents, result, self._pin)
                return NO_ERROR
            except Exception as exc:
                # Python exceptions must never unwind through the SDK callback.
                self.last_error = str(exc)
                return ERROR_INVALID_DATA
        return PropertyCallback(callback)

    def open(self) -> bool:
        if self.opened:
            return True
        try:
            self._thread = threading.get_ident()
            self._api = self._api if self._api is not None else _NativeAPI(self._library_path)
            native = []
            self._callbacks.clear()
            self._names.clear()
            for spec in self.accessors:
                name = _text(spec.name)
                self._names.append(name)
                getter = self._callback(spec, False) if spec.get is not None else PropertyCallback()
                setter = self._callback(spec, True) if spec.set is not None else PropertyCallback()
                self._callbacks.extend((getter, setter))
                native.append(NativeAccessor(name, getter, setter, 0))
            self._native_accessors = (NativeAccessor * len(native))(*native)
            options = CreateOptions(C.sizeof(CreateOptions), 0, self._options)
            handle = C.c_uint64(0)
            result = self._api.create(handle, _text(self.name), self._native_accessors, len(native), options)
            if result != 0 or not handle.value:
                raise SDKError(f"Navigation Library connection failed (0x{result & 0xFFFFFFFF:08X}).")
            self._handle = int(handle.value)
            _SESSIONS[id(self)] = self  # Callback pointers remain alive until NlClose.
            self.last_error = ""
            self.status = "Connected through the 3Dconnexion Navigation Library SDK."
            return True
        except (SDKError, OSError, ValueError) as exc:
            self.last_error = str(exc)
            self.status = "3Dconnexion SDK unavailable: " + str(exc)
            return False

    def _check_thread(self):
        if not self.opened:
            raise SDKError("The 3Dconnexion SDK session is not open.")
        if threading.get_ident() != self._thread:
            raise SDKError("The single-threaded SDK session must be used on its owning thread.")

    def read(self, property_name: str) -> SDKValue:
        self._check_thread()
        value = NativeValue()
        value.type = int(ValueType.AUTO)
        result = self._api.read(self._handle, _text(property_name), value)
        if result != 0:
            raise SDKError(f"Could not read SDK property {property_name} (0x{result & 0xFFFFFFFF:08X}).")
        return decode_value(value)

    def write(self, property_name: str, value: SDKValue) -> None:
        self._check_thread()
        native = NativeValue()
        _fill_value(native, value, self._pin)
        result = self._api.write(self._handle, _text(property_name), native)
        if result != 0:
            raise SDKError(f"Could not write SDK property {property_name} (0x{result & 0xFFFFFFFF:08X}).")

    def set_focus(self, active: bool) -> bool:
        try:
            self.write("focus", SDKValue(ValueType.BOOL, bool(active)))
            return True
        except SDKError as exc:
            self.last_error = str(exc)
            return False

    def close(self) -> bool:
        if not self.opened:
            return True
        try:
            self._check_thread()
            self.set_focus(False)
            result = self._api.close(self._handle)
            if result != 0:
                raise SDKError(f"Could not close SDK session (0x{result & 0xFFFFFFFF:08X}).")
        except (SDKError, OSError) as exc:
            self.last_error = str(exc)
            return False  # Retain callback pointers if the SDK did not close.
        self._handle = 0
        _SESSIONS.pop(id(self), None)
        self._native_accessors = None
        self._callbacks.clear()
        self._names.clear()
        self._strings.clear()
        self.status = "3Dconnexion SDK navigation is stopped."
        return True
