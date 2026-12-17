"""Local VST3 state check on Windows x64 or macOS arm64. Run a trusted plugin in a timed child only."""

import ctypes as C
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
import platform
import sys
import sysconfig
from uuid import UUID

import probe_bundle


_LIMIT = 64 * 1024 * 1024
_MAX_PARAMS = 65536
_UNKNOWN = UUID('00000000-0000-0000-C000-000000000046').bytes_le
_STREAM = UUID('C3BF6EA2-3099-4752-9B6B-F9901EE33E9B').bytes_le
_HOST = UUID('58E595CC-DB2D-4969-8B6A-AF8C36A664E5').bytes_le
_COMPONENT = UUID('E831FF31-F2D5-4301-928E-BBEE25697802').bytes_le
_CONTROLLER = UUID('DCD7BBE3-7742-448D-A874-AACC979C759E').bytes_le
_CONNECTION = UUID('70A4156F-6E6E-4026-9891-48BFAA60D8D1').bytes_le
_NO_INTERFACE = -2147467262  # E_NOINTERFACE
_NOT_IMPLEMENTED = -2147467263  # E_NOTIMPL
_PTR, _INT, _LONG = C.c_void_p, C.c_int32, C.c_int64
_OUT_PTR, _OUT_INT, _OUT_LONG = C.POINTER(_PTR), C.POINTER(_INT), C.POINTER(_LONG)


def _call(instance, slot, types=(), *args):
    # Windows AMD64 has one native calling convention, including COM methods.
    vtable = C.cast(instance, C.POINTER(C.POINTER(_PTR))).contents
    method = C.CFUNCTYPE(_INT, _PTR, *types)(vtable[slot])
    return method(instance, *args)


def _check(result, operation):
    if result != 0:
        raise ValueError(f'VST3 {operation} failed (0x{result & 0xffffffff:08X})')


class _Interface:
    def __init__(self, iid, methods):
        self.iid = iid
        self.refs = 1
        self.error = None
        # Keep the Python callbacks and vtable alive through plugin termination.
        self.callbacks = [self._callback(*spec) for spec in (
            (self._query, _PTR, _OUT_PTR), (self._add_ref,), (self._release,), *methods)]
        self.table = (_PTR * len(self.callbacks))(*(C.cast(cb, _PTR) for cb in self.callbacks))
        self.pointer = C.pointer(C.cast(self.table, _PTR))

    def _callback(self, method, *types):
        @C.CFUNCTYPE(_INT, _PTR, *types)
        def invoke(this, *args):
            try:
                return method(*args)
            except Exception as exc:
                self.error = str(exc)
                return 1
        return invoke

    def _query(self, iid, out):
        out[0] = None
        if C.string_at(iid, 16) not in (self.iid, _UNKNOWN):
            return _NO_INTERFACE
        out[0] = C.cast(self.pointer, _PTR)
        self._add_ref()
        return 0

    def _add_ref(self):
        self.refs += 1
        return self.refs

    def _release(self):
        self.refs -= 1
        return self.refs


class _Host(_Interface):
    def __init__(self):
        super().__init__(_HOST, [(self._name, _PTR), (self._create, _PTR, _PTR, _OUT_PTR)])

    def _name(self, dest):
        name = 'pluginconverter\0'.encode('utf-16le')
        C.memmove(dest, name, len(name))
        return 0

    def _create(self, cid, iid, dest):
        dest[0] = None
        return _NO_INTERFACE


class _Stream(_Interface):
    def __init__(self, data=None):
        self.data = BytesIO(data or b'')
        self.read_only = data is not None
        super().__init__(_STREAM, [(self._read, _PTR, _INT, _OUT_INT),
                                  (self._write, _PTR, _INT, _OUT_INT),
                                  (self._seek, _LONG, _INT, _OUT_LONG), (self._tell, _OUT_LONG)])

    def _read(self, dest, size, count):
        if count:
            count[0] = 0
        if not 0 <= size <= _LIMIT or (size and not dest):
            raise ValueError('Invalid VST3 stream read')
        data = self.data.read(size)
        if data:
            C.memmove(dest, data, len(data))
        if count:
            count[0] = len(data)
        return 0 if data or not size else 1

    def _write(self, source, size, count):
        if count:
            count[0] = 0
        if self.read_only or not 0 <= size <= _LIMIT - self.data.tell() or (size and not source):
            raise ValueError('Invalid or oversized VST3 stream write')
        if size:
            self.data.write(C.string_at(source, size))
        if count:
            count[0] = size
        return 0

    def _seek(self, offset, origin, result):
        if origin not in (0, 1, 2):
            raise ValueError('Invalid VST3 stream seek mode')
        pos = (0, self.data.tell(), len(self.data.getbuffer()))[origin] + offset
        if not 0 <= pos <= _LIMIT:
            raise ValueError('VST3 stream seek outside size limit')
        self.data.seek(pos)
        if result:
            result[0] = pos
        return 0

    def _tell(self, result):
        result[0] = self.data.tell()
        return 0


def capability() -> bool:
    """True on the platforms where a local VST3 worker can be started."""
    if sys.platform == 'win32':
        try:
            return sysconfig.get_platform() == 'win-amd64'
        except Exception:
            return False
    if sys.platform == 'darwin':
        return platform.machine().lower() == 'arm64'
    return False


def _windows_binary(path):
    if not isinstance(path, str) or '\0' in path:
        raise ValueError('Invalid VST3 path')
    plugin = Path(path)
    if (not plugin.is_absolute() or plugin.anchor.startswith('\\\\') or '..' in plugin.parts
            or plugin.suffix.lower() != '.vst3' or ':' in path[2:]
            or C.windll.kernel32.GetDriveTypeW(plugin.anchor) not in (2, 3, 6)):
        raise ValueError('Expected an absolute local VST3 path')
    if plugin.is_dir():
        plugin = plugin / 'Contents' / 'x86_64-win' / plugin.name
    plugin = plugin.resolve(strict=True)
    if (plugin.anchor.startswith('\\\\') or plugin.suffix.lower() != '.vst3'
            or C.windll.kernel32.GetDriveTypeW(plugin.anchor) not in (2, 3, 6) or not plugin.is_file()):
        raise ValueError('Expected an installed local Windows x64 VST3 binary')
    return plugin


def _macos_binary(path):
    if not isinstance(path, str) or '\0' in path:
        raise ValueError('Invalid VST3 path')
    plugin = Path(path)
    if (not plugin.is_absolute() or plugin.anchor.startswith('\\\\') or '..' in plugin.parts
            or plugin.suffix.lower() != '.vst3'):
        raise ValueError('Expected an absolute local VST3 path')
    binary = probe_bundle.binary_for(plugin, 'VST3', 'macos')
    if binary is None:
        raise ValueError('Expected an installed local macOS arm64 VST3 binary')
    try:
        arm64 = probe_bundle.check_arch(binary, 'arm64')
    except ValueError as exc:
        raise ValueError('Expected an installed local macOS arm64 VST3 binary') from exc
    if not arm64:
        raise ValueError('Expected an installed local macOS arm64 VST3 binary')
    return binary


def _binary(path):
    if sys.platform == 'win32':
        return _windows_binary(path)
    if sys.platform == 'darwin':
        return _macos_binary(path)
    raise ValueError('Local VST3 validation requires Windows x64 or macOS arm64')


def _check_class(factory, cid):
    count = _call(factory, 4)  # IPluginFactory::countClasses
    if not 0 < count <= 65536:
        raise ValueError('Invalid VST3 factory class count')
    for index in range(count):
        # PClassInfo contains a TUID, cardinality, 32-byte category and 64-byte name.
        info = C.create_string_buffer(116)
        _check(_call(factory, 5, (_INT, _PTR), index, info), f'getClassInfo({index})')
        if info[:16] == cid and info[20:52].split(b'\0', 1)[0] == b'Audio Module Class':
            return
    raise ValueError('The installed VST3 does not advertise this audio class ID')


def _parameters(editor):
    count = _call(editor, 8)  # IEditController::getParameterCount
    if not 0 <= count <= _MAX_PARAMS:
        raise ValueError('Invalid VST3 parameter count')
    ids = []
    for index in range(count):
        # ParameterInfo starts with a uint32 ID followed by three String128s and metadata.
        info = C.create_string_buffer(792)
        _check(_call(editor, 9, (_INT, _PTR), index, info), f'getParameterInfo({index})')
        ids.append(int.from_bytes(info[:4], 'little'))
    if len(set(ids)) != count or 0xffffffff in ids:
        raise ValueError('Duplicate or invalid VST3 parameter IDs')
    return ids


def _round_trip(dll, cid, component, controller):
    host = _Host()
    streams = []
    with ExitStack() as cleanup:
        if hasattr(dll, 'InitDll'):
            dll.InitDll.restype = C.c_bool
            if not dll.InitDll():
                raise ValueError('VST3 InitDll failed')
            if hasattr(dll, 'ExitDll'):
                cleanup.callback(dll.ExitDll)
        if not hasattr(dll, 'GetPluginFactory'):
            raise ValueError('Missing VST3 GetPluginFactory export')
        dll.GetPluginFactory.restype = _PTR
        factory = dll.GetPluginFactory()
        if not factory:
            raise ValueError('VST3 returned no factory')
        cleanup.callback(_call, factory, 2)
        _check_class(factory, cid)

        def create(class_id, interface, name):
            instance = _PTR()
            _check(_call(factory, 6, (_PTR, _PTR, _OUT_PTR), class_id, interface, C.byref(instance)),
                   f'createInstance({name})')
            if not instance:
                raise ValueError(f'Missing VST3 {name}')
            cleanup.callback(_call, instance, 2)  # release after terminate
            _check(_call(instance, 3, (_PTR,), host.pointer), f'{name}.initialize')
            cleanup.callback(_call, instance, 4)
            return instance

        def state(instance, slot, operation, data=None, optional=False):
            stream = _Stream(data)
            streams.append(stream)
            result = _call(instance, slot, (_PTR,), stream.pointer)
            if stream.error is not None:
                raise ValueError(f'{operation}: {stream.error}')
            if optional and result in (1, _NOT_IMPLEMENTED):
                return b''
            _check(result, operation)
            return stream.data.getvalue()

        processor = create(cid, _COMPONENT, 'IComponent')
        editor = _PTR()
        result = _call(processor, 0, (_PTR, _OUT_PTR), _CONTROLLER, C.byref(editor))
        if result == 0 and editor:
            cleanup.callback(_call, editor, 2)  # Combined instances are initialized only once.
        else:
            editor_id = C.create_string_buffer(16)
            _check(_call(processor, 5, (_PTR,), editor_id), 'getControllerClassId')
            editor = create(editor_id, _CONTROLLER, 'IEditController')
            # Some controllers expose their parameters only after the host connects both sides.
            points = []
            for instance in (processor, editor):
                point = _PTR()
                if _call(instance, 0, (_PTR, _OUT_PTR), _CONNECTION, C.byref(point)) == 0 and point:
                    cleanup.callback(_call, point, 2)
                    points.append(point)
            if len(points) == 2:
                for left, right in (points, points[::-1]):
                    if _call(left, 3, (_PTR,), right) == 0:
                        cleanup.callback(_call, left, 4, (_PTR,), right)

        state(processor, 12, 'IComponent.setState', component)
        state(editor, 5, 'IEditController.setComponentState', component, optional=True)
        if controller:
            state(editor, 6, 'IEditController.setState', controller)
        readback = state(processor, 13, 'IComponent.getState')
        if not readback:
            raise ValueError('VST3 returned empty component state')
        controls = state(editor, 7, 'IEditController.getState', optional=not controller)
        if controller and not controls:
            raise ValueError('VST3 returned empty controller state')
        return readback, controls, _parameters(editor)


def probe(path: str, cid: str, component: bytes, controller: bytes = b'') -> tuple[bytes, bytes, list[int]]:
    """Load a trusted local class once. The parent must compare the returned state bytes."""
    if not capability():
        raise ValueError('Local VST3 validation requires Windows x64 or macOS arm64')
    if not isinstance(cid, str) or not (identity := UUID(cid)).int:
        raise ValueError('Expected a nonzero VST3 class ID')
    if (not isinstance(component, bytes) or not 0 < len(component) <= _LIMIT
            or not isinstance(controller, bytes) or len(controller) > _LIMIT):
        raise ValueError('Expected nonempty component state and at most 64 MiB per VST3 stream')
    try:
        binary = _binary(path)
        if sys.platform != 'darwin':
            dll = C.WinDLL(str(binary), winmode=0x100 | 0x800)  # Plugin directory and System32.
            return _round_trip(dll, identity.bytes_le, component, controller)
        # macOS arm64: the vtable slots are unchanged under LP64.
        dll = C.CDLL(str(binary))
        bundle_entry = getattr(dll, 'bundleEntry', None)
        entered = False
        if bundle_entry is not None:
            try:
                bundle_entry.restype = C.c_bool
                bundle_entry.argtypes = [C.c_void_p]
                # Best effort: ctypes has no CFBundleRef for the plugin's own bundle.
                bundle_entry(None)
                entered = True
            except OSError:
                entered = False
        try:
            return _round_trip(dll, identity.bytes_le, component, controller)
        finally:
            bundle_exit = getattr(dll, 'bundleExit', None)
            if entered and bundle_exit is not None:
                try:
                    bundle_exit.restype = C.c_bool
                    bundle_exit.argtypes = []
                    bundle_exit()
                except OSError:
                    pass
    except OSError as exc:
        raise ValueError(f'Cannot load or query the local VST3: {exc}') from exc
