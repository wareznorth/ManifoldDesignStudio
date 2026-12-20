"""Official Navigation Library ABI, typed accessors, and safe session lifetime."""
import ctypes as C
import gc
import math
import threading

import pytest

from manifold_studio import spacemouse_sdk as sdk


IDENTITY = tuple(1.0 if i % 5 == 0 else 0.0 for i in range(16))


class FakeSDK:
    path = "Installed driver/TDxNavLib.dll"

    def __init__(self):
        self.create_count = self.close_count = 0
        self.create_result = self.close_result = self.read_result = self.write_result = 0
        self.accessors = None
        self.created_options = None
        self.writes = []

    def create(self, handle, name, accessors, count, options):
        self.create_count += 1
        self.name = name
        self.accessors = accessors
        self.count = count
        self.created_options = options
        handle.value = 0x123456789ABC if self.create_result == 0 else 0
        return self.create_result

    def close(self, handle):
        self.close_count += 1
        self.closed_handle = handle
        return self.close_result

    def read(self, handle, name, value):
        value.type = sdk.ValueType.BOOL
        value.data.boolean = 1
        return self.read_result

    def write(self, handle, name, value):
        self.writes.append((handle, name, sdk.decode_value(value)))
        return self.write_result


@pytest.fixture
def session_factory():
    sessions = []

    def make(specs=None, api=None):
        api = api or FakeSDK()
        session = sdk.NavigationSession("Manifold Design Studio", specs or [
            sdk.AccessorSpec("view.affine", sdk.ValueType.MATRIX, get=lambda: IDENTITY)], api=api)
        sessions.append((session, api))
        return session, api

    yield make
    for session, api in sessions:
        api.close_result = api.write_result = 0
        session.close()


def test_native_types_match_the_official_installed_interop_abi():
    assert C.sizeof(sdk.NativeValue) == 136
    assert sdk.NativeValue.data.offset == 8
    assert C.sizeof(sdk.CreateOptions) == 12
    assert sdk.CreateOptions.multi_threaded.offset == 4
    assert C.sizeof(sdk.NativeAccessor) == (32 if C.sizeof(C.c_void_p) == 8 else 24)
    assert sdk.NativeAccessor.param.offset == (24 if C.sizeof(C.c_void_p) == 8 else 16)
    assert int(sdk.ValueType.MATRIX) == 7
    assert int(sdk.ValueType.BOX) == 11


@pytest.mark.parametrize("kind,value", [
    (sdk.ValueType.BOOL, True), (sdk.ValueType.BOOL, False), (sdk.ValueType.INT, -42),
    (sdk.ValueType.FLOAT, 1.5), (sdk.ValueType.DOUBLE, -2.75),
    (sdk.ValueType.POINT, (1, 2, 3)), (sdk.ValueType.VECTOR, (-1, 0, 0.5)),
    (sdk.ValueType.MATRIX, IDENTITY), (sdk.ValueType.PLANE, (0, 0, 1, -3)),
    (sdk.ValueType.BOX, (-1, -2, -3, 4, 5, 6)),
    (sdk.ValueType.FRUSTUM, (-1, 1, -2, 2, 0.1, 100)),
])
def test_typed_values_roundtrip_without_transpose_or_coordinate_conversion(kind, value):
    native = sdk.NativeValue()
    sdk._fill_value(native, sdk.SDKValue(kind, value), lambda _: None)
    result = sdk.decode_value(native)
    assert result.type == kind
    assert result.value == value


@pytest.mark.parametrize("kind,value", [
    (sdk.ValueType.BOOL, "true"), (sdk.ValueType.INT, True), (sdk.ValueType.INT, 1 << 40),
    (sdk.ValueType.DOUBLE, float("nan")), (sdk.ValueType.FLOAT, 1e300),
    (sdk.ValueType.POINT, (1, 2)), (sdk.ValueType.BOX, (0, 0, 0, 1, 1, float("inf"))),
    (sdk.ValueType.MATRIX, (0,) * 17), (sdk.ValueType.CSTR, "command"),
    (sdk.ValueType.STRING, "command"),
    (sdk.ValueType.ACTION_NODES, 123),
])
def test_invalid_or_unsupported_native_values_are_rejected(kind, value):
    with pytest.raises((sdk.SDKError, ValueError)):
        sdk._fill_value(sdk.NativeValue(), sdk.SDKValue(kind, value), lambda _: None)


def test_open_sets_caller_name_main_thread_mode_and_pins_callbacks(session_factory):
    session, api = session_factory()
    assert session.open()
    assert session.opened and session.handle == 0x123456789ABC
    assert api.name == b"Manifold Design Studio"
    assert api.count == 1
    assert api.created_options.size == 12 and api.created_options.multi_threaded == 0
    assert api.created_options.options == 0
    assert bool(api.accessors[0].get) and not bool(api.accessors[0].set)
    gc.collect()
    value = sdk.NativeValue()
    assert api.accessors[0].get(0, b"view.affine", C.byref(value)) == sdk.NO_ERROR
    assert sdk.decode_value(value).value == IDENTITY
    assert session.open() and api.create_count == 1


def test_read_write_and_focus_use_official_properties_and_types(session_factory):
    session, api = session_factory()
    assert session.open()
    assert session.read("device.present") == sdk.SDKValue(sdk.ValueType.BOOL, True)
    assert session.set_focus(True)
    assert api.writes[-1][1:] == (b"focus", sdk.SDKValue(sdk.ValueType.BOOL, True))
    session.write("frame.time", sdk.SDKValue(sdk.ValueType.DOUBLE, 123.25))
    assert api.writes[-1][1:] == (b"frame.time", sdk.SDKValue(sdk.ValueType.DOUBLE, 123.25))


def test_getter_and_setter_dispatch_preserve_raw_matrix_components(session_factory):
    received = []
    matrix = tuple(float(i) for i in range(16))
    session, api = session_factory([sdk.AccessorSpec("view.affine", sdk.ValueType.MATRIX,
        get=lambda: sdk.SDKValue(sdk.ValueType.MATRIX, matrix), set=received.append)])
    assert session.open()
    value = sdk.NativeValue()
    assert api.accessors[0].get(0, b"view.affine", C.byref(value)) == 0
    assert tuple(value.data.matrix) == matrix
    assert api.accessors[0].set(0, b"view.affine", C.byref(value)) == 0
    assert received == [matrix]


def test_wrong_property_and_value_type_never_reach_camera_writer(session_factory):
    received = []
    session, api = session_factory([sdk.AccessorSpec("view.affine", sdk.ValueType.MATRIX,
        get=lambda: IDENTITY, set=received.append)])
    assert session.open()
    value = sdk.NativeValue()
    value.type = sdk.ValueType.DOUBLE
    value.data.double = 4
    assert api.accessors[0].set(0, b"view.affine", C.byref(value)) == sdk.ERROR_INVALID_DATA
    assert api.accessors[0].get(0, b"another.property", C.byref(value)) == sdk.ERROR_INVALID_DATA
    assert not received


def test_none_and_exceptions_return_sdk_errors_instead_of_unwinding(session_factory):
    def broken():
        raise RuntimeError("fixture getter failed")
    session, api = session_factory([
        sdk.AccessorSpec("view.target", sdk.ValueType.POINT, get=lambda: None),
        sdk.AccessorSpec("view.affine", sdk.ValueType.MATRIX, get=broken)])
    assert session.open()
    value = sdk.NativeValue()
    assert api.accessors[0].get(0, b"view.target", C.byref(value)) == sdk.ERROR_NO_DATA
    assert api.accessors[1].get(0, b"view.affine", C.byref(value)) == sdk.ERROR_INVALID_DATA
    assert "fixture getter failed" in session.last_error


@pytest.mark.parametrize("kind", [sdk.ValueType.STRING, sdk.ValueType.CSTR])
def test_unverified_string_layout_is_rejected_before_dereferencing_native_memory(kind):
    value = sdk.NativeValue()
    value.type = kind
    value.data.pointer = 1
    with pytest.raises(sdk.SDKError, match="not supported"):
        sdk.decode_value(value)


def test_callbacks_on_an_unexpected_thread_do_not_call_ui_readers(session_factory):
    calls = []
    session, api = session_factory([sdk.AccessorSpec("view.rotatable", sdk.ValueType.BOOL,
        get=lambda: calls.append(True) or True)])
    assert session.open()
    results = []
    def worker():
        value = sdk.NativeValue()
        results.append(api.accessors[0].get(0, b"view.rotatable", C.byref(value)))
    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert results == [sdk.ERROR_INVALID_OPERATION] and calls == []


def test_close_releases_sdk_before_dropping_callback_references(session_factory):
    session, api = session_factory()
    assert session.open()
    handle = session.handle
    assert session.close()
    assert not session.opened and not session._callbacks
    assert api.closed_handle == handle
    assert api.writes[-1][1:] == (b"focus", sdk.SDKValue(sdk.ValueType.BOOL, False))
    assert id(session) not in sdk._SESSIONS
    assert session.close() and api.close_count == 1


def test_failed_close_retains_native_callback_storage_until_success(session_factory):
    session, api = session_factory()
    assert session.open()
    api.close_result = -1
    assert not session.close()
    assert session.opened and session._callbacks and sdk._SESSIONS[id(session)] is session
    api.close_result = 0
    assert session.close()


def test_failed_open_read_and_write_have_clear_errors(session_factory):
    session, api = session_factory()
    api.create_result = 22
    assert not session.open() and not session.opened
    assert "0x00000016" in session.last_error
    api.create_result = 0
    assert session.open()
    api.read_result = api.write_result = 13
    with pytest.raises(sdk.SDKError, match="device.present"):
        session.read("device.present")
    assert not session.set_focus(True)
    assert "focus" in session.last_error


def test_missing_driver_is_graceful(monkeypatch):
    def unavailable(*args):
        raise sdk.SDKUnavailable("driver not installed")
    monkeypatch.setattr(sdk, "_NativeAPI", unavailable)
    session = sdk.NavigationSession("Manifold Design Studio", [
        sdk.AccessorSpec("view.rotatable", sdk.ValueType.BOOL, get=lambda: True)])
    assert not session.open()
    assert "driver not installed" in session.status
    assert session.close()


def test_duplicate_properties_and_empty_accessors_are_rejected():
    with pytest.raises(sdk.SDKError):
        sdk.NavigationSession("Manifold Design Studio", [])
    property = sdk.AccessorSpec("focus", sdk.ValueType.BOOL, get=lambda: True)
    with pytest.raises(sdk.SDKError):
        sdk.NavigationSession("Manifold Design Studio", [property, property])
    with pytest.raises(sdk.SDKError):
        sdk.NavigationSession("Manifold Design Studio", [sdk.AccessorSpec("focus", sdk.ValueType.BOOL)])
