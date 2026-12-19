"""CLAP 1.x probe: load a local plugin, load saved state and read it back.

All native libraries are loaded inside timed worker children on Windows x64 or
macOS arm64. Callbacks are bounded and keep Python objects alive until the
plugin has been destroyed and the entry deinitialized.
"""

from __future__ import annotations

import ctypes as C
from ctypes import (CFUNCTYPE, POINTER, c_bool, c_char_p, c_double, c_int32, c_int64,
                    c_uint32, c_uint64, c_void_p)
import json
import os
from pathlib import Path
import platform as _platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import probe_bundle


LIMIT = 64 * 1024 * 1024
MAX_STRING = 4096
MAX_DESCRIPTORS = 1024
MAX_FEATURES = 64
MAX_CALLBACKS = 8
CLAP_VERSION = (1, 2, 0)
HOST_VERSION = b'1.0.0'
_PLATFORM_MESSAGE = 'Installed CLAP testing requires Windows x64 or macOS arm64'


class clap_version_t(C.Structure):
    _fields_ = [('major', c_uint32), ('minor', c_uint32), ('revision', c_uint32)]


ENTRY_INIT = CFUNCTYPE(c_bool, c_char_p)
ENTRY_DEINIT = CFUNCTYPE(None)
ENTRY_GET_FACTORY = CFUNCTYPE(c_void_p, c_char_p)


class clap_plugin_entry_t(C.Structure):
    _fields_ = [
        ('clap_version', clap_version_t),
        ('init', ENTRY_INIT),
        ('deinit', ENTRY_DEINIT),
        ('get_factory', ENTRY_GET_FACTORY),
    ]


class clap_plugin_t(C.Structure):
    pass


class clap_plugin_descriptor_t(C.Structure):
    pass


class clap_host_t(C.Structure):
    pass


class clap_plugin_factory_t(C.Structure):
    pass


class clap_plugin_state_t(C.Structure):
    pass


class clap_istream_t(C.Structure):
    pass


class clap_ostream_t(C.Structure):
    pass


STREAM_READ = CFUNCTYPE(c_int64, POINTER(clap_istream_t), c_void_p, c_uint64)
STREAM_WRITE = CFUNCTYPE(c_int64, POINTER(clap_ostream_t), c_void_p, c_uint64)
clap_istream_t._fields_ = [('ctx', c_void_p), ('read', STREAM_READ)]
clap_ostream_t._fields_ = [('ctx', c_void_p), ('write', STREAM_WRITE)]

PLUGIN_INIT = CFUNCTYPE(c_bool, POINTER(clap_plugin_t))
PLUGIN_DESTROY = CFUNCTYPE(None, POINTER(clap_plugin_t))
PLUGIN_ACTIVATE = CFUNCTYPE(c_bool, POINTER(clap_plugin_t), c_double, c_uint32, c_uint32)
PLUGIN_DEACTIVATE = CFUNCTYPE(None, POINTER(clap_plugin_t))
PLUGIN_START_PROCESSING = CFUNCTYPE(c_bool, POINTER(clap_plugin_t))
PLUGIN_STOP_PROCESSING = CFUNCTYPE(None, POINTER(clap_plugin_t))
PLUGIN_RESET = CFUNCTYPE(None, POINTER(clap_plugin_t))
PLUGIN_PROCESS = CFUNCTYPE(c_int32, POINTER(clap_plugin_t), c_void_p)
PLUGIN_GET_EXTENSION = CFUNCTYPE(c_void_p, POINTER(clap_plugin_t), c_char_p)
PLUGIN_ON_MAIN_THREAD = CFUNCTYPE(None, POINTER(clap_plugin_t))
clap_plugin_t._fields_ = [
    ('desc', POINTER(clap_plugin_descriptor_t)),
    ('plugin_data', c_void_p),
    ('init', PLUGIN_INIT),
    ('destroy', PLUGIN_DESTROY),
    ('activate', PLUGIN_ACTIVATE),
    ('deactivate', PLUGIN_DEACTIVATE),
    ('start_processing', PLUGIN_START_PROCESSING),
    ('stop_processing', PLUGIN_STOP_PROCESSING),
    ('reset', PLUGIN_RESET),
    ('process', PLUGIN_PROCESS),
    ('get_extension', PLUGIN_GET_EXTENSION),
    ('on_main_thread', PLUGIN_ON_MAIN_THREAD),
]

clap_plugin_descriptor_t._fields_ = [
    ('clap_version', clap_version_t),
    ('id', c_char_p),
    ('name', c_char_p),
    ('vendor', c_char_p),
    ('url', c_char_p),
    ('manual_url', c_char_p),
    ('support_url', c_char_p),
    ('version', c_char_p),
    ('description', c_char_p),
    ('features', POINTER(c_char_p)),
]

HOST_GET_EXTENSION = CFUNCTYPE(c_void_p, POINTER(clap_host_t), c_char_p)
HOST_REQUEST = CFUNCTYPE(None, POINTER(clap_host_t))
clap_host_t._fields_ = [
    ('clap_version', clap_version_t),
    ('host_data', c_void_p),
    ('name', c_char_p),
    ('vendor', c_char_p),
    ('url', c_char_p),
    ('version', c_char_p),
    ('get_extension', HOST_GET_EXTENSION),
    ('request_restart', HOST_REQUEST),
    ('request_process', HOST_REQUEST),
    ('request_callback', HOST_REQUEST),
]

FACTORY_COUNT = CFUNCTYPE(c_uint32, POINTER(clap_plugin_factory_t))
FACTORY_DESCRIPTOR = CFUNCTYPE(c_void_p, POINTER(clap_plugin_factory_t), c_uint32)
FACTORY_CREATE = CFUNCTYPE(c_void_p, POINTER(clap_plugin_factory_t), POINTER(clap_host_t), c_char_p)
clap_plugin_factory_t._fields_ = [
    ('get_plugin_count', FACTORY_COUNT),
    ('get_plugin_descriptor', FACTORY_DESCRIPTOR),
    ('create_plugin', FACTORY_CREATE),
]

STATE_SAVE = CFUNCTYPE(c_bool, POINTER(clap_plugin_t), POINTER(clap_ostream_t))
STATE_LOAD = CFUNCTYPE(c_bool, POINTER(clap_plugin_t), POINTER(clap_istream_t))
clap_plugin_state_t._fields_ = [('save', STATE_SAVE), ('load', STATE_LOAD)]


def capability() -> bool:
    """True on the platforms where a CLAP worker can be started."""
    if sys.platform == 'win32':
        return _platform.machine().lower() in ('amd64', 'x86_64')
    if sys.platform == 'darwin':
        return _platform.machine().lower() == 'arm64'
    return False


def version_text(version) -> str:
    return f'{version.major}.{version.minor}.{version.revision}'


def _has_pointer(function) -> bool:
    return function is not None and bool(C.cast(function, c_void_p).value)


def _write_frame(stream, data, limit=LIMIT):
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError('Expected frame bytes')
    if len(data) > limit:
        raise ValueError('Frame exceeds the state size limit')
    stream.write(struct.pack('<I', len(data)))
    stream.write(bytes(data))


def _read_frame(stream, limit=LIMIT) -> bytes:
    header = stream.read(4)
    if len(header) != 4:
        raise ValueError('Missing or truncated frame header')
    size, = struct.unpack('<I', header)
    if size > limit:
        raise ValueError('Frame exceeds the state size limit')
    data = stream.read(size)
    if len(data) != size:
        raise ValueError('Truncated frame')
    return data


def _state_diff(expected: bytes, actual: bytes):
    if expected == actual:
        return None
    common = 0
    for left, right in zip(expected, actual):
        if left != right:
            break
        common += 1
    return (f'first difference at byte {common}: expected {len(expected)} bytes, '
            f'returned {len(actual)} bytes')


class _HostState:
    def __init__(self):
        self.error = None
        self.callback_requested = False
        self.callback_count = 0
        self.restart_count = 0
        self.process_count = 0


def _read_text(raw, what, required=False):
    if raw is None:
        if required:
            raise ValueError(f'CLAP descriptor is missing its {what}')
        return None
    if len(raw) > MAX_STRING:
        raise ValueError(f'CLAP descriptor {what} is too long')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError(f'CLAP descriptor {what} is not valid UTF-8') from exc
    if required and not text:
        raise ValueError(f'CLAP descriptor is missing its {what}')
    return text


def _descriptor_features(pointer):
    features = []
    if not pointer:
        return features
    for index in range(MAX_FEATURES):
        raw = pointer[index]
        if raw is None:
            return features
        features.append(_read_text(raw, 'feature', required=True))
    raise ValueError('CLAP descriptor has too many features')


def _descriptor_values(descriptor):
    raw_id = descriptor.id
    if raw_id is None:
        raise ValueError('CLAP descriptor is missing its id')
    if len(raw_id) > MAX_STRING:
        raise ValueError('CLAP descriptor id is too long')
    try:
        identifier = raw_id.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('CLAP descriptor id is not valid UTF-8') from exc
    if not identifier:
        raise ValueError('CLAP descriptor is missing its id')
    return {
        'id': identifier,
        'id_bytes': raw_id,
        'name': _read_text(descriptor.name, 'name'),
        'vendor': _read_text(descriptor.vendor, 'vendor'),
        'version': _read_text(descriptor.version, 'version'),
        'description': _read_text(descriptor.description, 'description'),
        'url': _read_text(descriptor.url, 'url'),
        'manual_url': _read_text(descriptor.manual_url, 'manual_url'),
        'support_url': _read_text(descriptor.support_url, 'support_url'),
        'features': _descriptor_features(descriptor.features),
    }


def _iter_descriptors(factory):
    count_function = factory.contents.get_plugin_count
    if not _has_pointer(count_function):
        raise ValueError('Missing CLAP factory get_plugin_count export')
    count = int(count_function(factory))
    if count > MAX_DESCRIPTORS:
        raise ValueError('The installed CLAP advertises too many plugins')
    descriptor_function = factory.contents.get_plugin_descriptor
    if not _has_pointer(descriptor_function):
        raise ValueError('Missing CLAP factory get_plugin_descriptor export')
    for index in range(count):
        address = descriptor_function(factory, index)
        if address:
            yield C.cast(address, POINTER(clap_plugin_descriptor_t))


def _load_entry(path):
    """Load the CLAP shared object and return (library, entry, plugin_path)."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    path = probe_bundle.local_path(path, '.clap')
    macos = sys.platform == 'darwin'
    binary = probe_bundle.binary_for(path, 'CLAP', 'macos' if macos else 'win32')
    if binary is None:
        raise ValueError('Expected an installed local CLAP binary')
    if macos and not probe_bundle.check_arch(binary, 'arm64'):
        raise ValueError('Expected an installed local arm64 CLAP binary')
    try:
        library = C.CDLL(str(binary)) if macos else C.WinDLL(str(binary), winmode=0x100 | 0x800)
    except OSError as exc:
        raise ValueError(f'Cannot load the local CLAP: {exc}') from exc
    try:
        entry = clap_plugin_entry_t.in_dll(library, 'clap_entry')
    except (ValueError, OSError) as exc:
        raise ValueError('The local CLAP has no clap_entry export') from exc
    if entry.clap_version.major != 1:
        raise ValueError(f'Unsupported CLAP entry version {version_text(entry.clap_version)}')
    # On Windows the host passes the DLL path; on macOS it passes the .clap bundle.
    plugin_path = path if macos else binary
    return library, entry, plugin_path


def _initialize_entry(entry, plugin_path):
    init = entry.init
    if not _has_pointer(init):
        raise ValueError('Missing CLAP entry init export')
    if not init(str(plugin_path).encode('utf-8')):
        raise ValueError('CLAP entry init failed')


def _open_factory(entry):
    get_factory = entry.get_factory
    if not _has_pointer(get_factory):
        raise ValueError('Missing CLAP entry get_factory export')
    address = get_factory(b'clap.plugin-factory')
    if not address:
        raise ValueError('The installed CLAP does not provide a plugin factory')
    return C.cast(address, POINTER(clap_plugin_factory_t))


def _deinitialize(entry):
    deinit = entry.deinit
    if _has_pointer(deinit):
        deinit()


def _make_host(state):
    @HOST_GET_EXTENSION
    def get_extension(host, extension_id):
        return None

    @HOST_REQUEST
    def request_restart(host):
        state.restart_count += 1

    @HOST_REQUEST
    def request_process(host):
        state.process_count += 1

    @HOST_REQUEST
    def request_callback(host):
        state.callback_requested = True
        state.callback_count += 1

    host = clap_host_t()
    host.clap_version = clap_version_t(*CLAP_VERSION)
    host.host_data = None
    host.name = b'pluginconverter'
    host.vendor = b'pluginconverter'
    host.url = b'https://github.com/qo-on/pluginconverter'
    host.version = HOST_VERSION
    host.get_extension = get_extension
    host.request_restart = request_restart
    host.request_process = request_process
    host.request_callback = request_callback
    return host, [host, get_extension, request_restart, request_process, request_callback]


def _drain_callbacks(plugin, plugin_pointer, state):
    on_main_thread = plugin.on_main_thread
    for _ in range(MAX_CALLBACKS):
        if not state.callback_requested:
            return
        state.callback_requested = False
        if not _has_pointer(on_main_thread):
            raise ValueError('CLAP requested a main-thread callback without on_main_thread')
        on_main_thread(plugin_pointer)


class _ByteReader:
    def __init__(self, data):
        self.data = data
        self.position = 0

    def read(self, buffer, size):
        if size > LIMIT:
            raise ValueError('CLAP state read exceeds 64 MiB')
        count = min(size, len(self.data) - self.position)
        if count:
            if not buffer:
                raise ValueError('CLAP state read buffer is NULL')
            C.memmove(buffer, self.data[self.position:self.position + count], count)
        self.position += count
        return count


class _ByteWriter:
    def __init__(self, limit=LIMIT):
        self.data = bytearray()
        self.limit = limit

    def write(self, buffer, size):
        if size > self.limit - len(self.data):
            raise ValueError('CLAP state write exceeds 64 MiB')
        if size:
            if not buffer:
                raise ValueError('CLAP state write buffer is NULL')
            self.data.extend(C.string_at(buffer, size))
        return size


def probe(path, plugin_id, state):
    """Load a local CLAP plugin, load state and return (saved_state, info)."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    if not isinstance(plugin_id, str) or not plugin_id or len(plugin_id) > MAX_STRING or '\0' in plugin_id:
        raise ValueError('Expected a non-empty CLAP plugin ID')
    if not isinstance(state, (bytes, bytearray)) or len(state) > LIMIT:
        raise ValueError('Expected CLAP state of at most 64 MiB')
    state = bytes(state)

    library, entry, plugin_path = _load_entry(path)
    entry_version = version_text(entry.clap_version)
    host_state = _HostState()
    host, keepalive = _make_host(host_state)
    initialized = False
    plugin_pointer = None
    plugin = None
    try:
        _initialize_entry(entry, plugin_path)
        initialized = True
        factory = _open_factory(entry)
        keepalive.append(factory)

        wanted = plugin_id.encode('utf-8')
        exact = None
        folded = None
        for descriptor_pointer in _iter_descriptors(factory):
            descriptor = descriptor_pointer.contents
            values = _descriptor_values(descriptor)
            if values['id_bytes'] == wanted:
                exact = (descriptor_pointer, values)
                break
            if folded is None and values['id_bytes'].lower() == wanted.lower():
                folded = (descriptor_pointer, values)
        chosen = exact or folded
        if chosen is None:
            raise ValueError('The installed CLAP does not advertise this plugin ID')
        descriptor_pointer, values = chosen
        keepalive.append(descriptor_pointer)
        for key in ('name', 'vendor', 'version'):
            if not values[key]:
                raise ValueError(f'CLAP descriptor is missing its {key}')

        create = factory.contents.create_plugin
        if not _has_pointer(create):
            raise ValueError('Missing CLAP factory create_plugin export')
        address = create(factory, C.byref(host), values['id_bytes'])
        if not address:
            raise ValueError('CLAP create_plugin failed')
        plugin_pointer = C.cast(address, POINTER(clap_plugin_t))
        plugin = plugin_pointer.contents
        keepalive.append(plugin_pointer)
        init_plugin = plugin.init
        if not _has_pointer(init_plugin):
            raise ValueError('Missing CLAP plugin init export')
        if not init_plugin(plugin_pointer):
            raise ValueError('CLAP plugin init failed')
        _drain_callbacks(plugin, plugin_pointer, host_state)

        get_extension = plugin.get_extension
        if not _has_pointer(get_extension):
            raise ValueError('Missing CLAP plugin get_extension export')
        state_address = get_extension(plugin_pointer, b'clap.state')
        if not state_address:
            raise ValueError('The installed CLAP does not support clap.state')
        state_extension_pointer = C.cast(state_address, POINTER(clap_plugin_state_t))
        state_extension = state_extension_pointer.contents
        keepalive.append(state_extension_pointer)

        reader = _ByteReader(state)

        @STREAM_READ
        def read_callback(stream, buffer, size):
            try:
                return reader.read(buffer, int(size))
            except Exception as exc:
                host_state.error = f'CLAP state read failed: {exc}'
                return -1

        istream = clap_istream_t()
        istream.ctx = None
        istream.read = read_callback
        keepalive.extend((reader, read_callback, istream))
        load = state_extension.load
        if not _has_pointer(load):
            raise ValueError('CLAP state extension cannot load state')
        if not load(plugin_pointer, C.byref(istream)):
            detail = host_state.error or 'the plugin rejected the state'
            raise ValueError(f'CLAP rejected the saved state: {detail}')
        if host_state.error:
            raise ValueError(f'CLAP rejected the saved state: {host_state.error}')
        _drain_callbacks(plugin, plugin_pointer, host_state)

        writer = _ByteWriter(LIMIT)

        @STREAM_WRITE
        def write_callback(stream, buffer, size):
            try:
                return writer.write(buffer, int(size))
            except Exception as exc:
                host_state.error = f'CLAP state write failed: {exc}'
                return -1

        ostream = clap_ostream_t()
        ostream.ctx = None
        ostream.write = write_callback
        keepalive.extend((writer, write_callback, ostream))
        save = state_extension.save
        if not _has_pointer(save):
            raise ValueError('CLAP state extension cannot save state')
        if not save(plugin_pointer, C.byref(ostream)):
            detail = host_state.error or 'the plugin rejected the state'
            raise ValueError(f'CLAP did not return saved state: {detail}')
        if host_state.error:
            raise ValueError(f'CLAP did not return saved state: {host_state.error}')
        saved = bytes(writer.data)
        info = {
            'plugin_id': values['id'],
            'name': values['name'],
            'vendor': values['vendor'],
            'version': values['version'],
            'entry_version': entry_version,
            'state_in_len': len(state),
            'state_out_len': len(saved),
        }
        return saved, info
    finally:
        primary_error = sys.exc_info()[0] is not None
        cleanup_error = None
        if plugin_pointer is not None:
            try:
                destroy = plugin_pointer.contents.destroy
                if _has_pointer(destroy):
                    destroy(plugin_pointer)
            except Exception as exc:
                cleanup_error = exc
        if initialized:
            try:
                _deinitialize(entry)
            except Exception as exc:
                if cleanup_error is None:
                    cleanup_error = exc
        if cleanup_error is not None and not primary_error:
            raise ValueError(f'CLAP cleanup failed: {cleanup_error}')


def descriptors(path):
    """Return descriptors advertised by an installed CLAP without creating plugins."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    library, entry, plugin_path = _load_entry(path)
    initialized = False
    try:
        _initialize_entry(entry, plugin_path)
        initialized = True
        factory = _open_factory(entry)
        result = []
        descriptor_pointers = []
        for descriptor_pointer in _iter_descriptors(factory):
            descriptor_pointers.append(descriptor_pointer)
            values = _descriptor_values(descriptor_pointer.contents)
            del values['id_bytes']
            result.append(values)
        return result
    finally:
        if initialized:
            _deinitialize(entry)


def clap_worker(stdin=None, stdout=None, stderr=None):
    """Worker entry point: framed JSON request + state in, framed JSON + state out."""
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout.buffer if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    try:
        request = json.loads(_read_frame(stdin).decode('utf-8'))
        if not isinstance(request, dict):
            raise ValueError('Invalid CLAP worker request')
        path = request.get('path')
        plugin_id = request.get('plugin_id')
        state_len = request.get('state_len')
        if (not isinstance(path, str) or not path or '\0' in path
                or not isinstance(plugin_id, str) or not plugin_id or '\0' in plugin_id
                or not isinstance(state_len, int) or isinstance(state_len, bool)
                or not 0 <= state_len <= LIMIT):
            raise ValueError('Invalid CLAP worker request')
        state = _read_frame(stdin)
        if len(state) != state_len:
            raise ValueError('CLAP worker state length does not match the request')
    except (OSError, ValueError, struct.error) as error:
        print(error, file=stderr)
        return 2

    started = time.monotonic()
    try:
        saved, info = probe(path, plugin_id, state)
    except Exception as exc:
        response = {
            'ok': False, 'plugin_id': plugin_id, 'name': None, 'vendor': None, 'version': None,
            'entry_version': None, 'state_in_len': len(state), 'state_out_len': None,
            'exact_match': False, 'diff': None, 'error': str(exc),
            'elapsed_ms': int((time.monotonic() - started) * 1000),
        }
        _write_frame(stdout, json.dumps(response, ensure_ascii=False).encode('utf-8'))
        return 0
    exact = saved == state
    response = {
        'ok': True,
        'plugin_id': info['plugin_id'],
        'name': info['name'],
        'vendor': info['vendor'],
        'version': info['version'],
        'entry_version': info['entry_version'],
        'state_in_len': info['state_in_len'],
        'state_out_len': info['state_out_len'],
        'exact_match': exact,
        'diff': None if exact else _state_diff(state, saved),
        'error': None,
        'elapsed_ms': int((time.monotonic() - started) * 1000),
    }
    _write_frame(stdout, json.dumps(response, ensure_ascii=False).encode('utf-8'))
    _write_frame(stdout, saved)
    return 0


def _worker_command():
    if not getattr(sys, 'frozen', False):
        return [sys.executable, '-E', '-B', '-S', str(Path(sys.argv[0]).resolve()), '--clap-worker']
    return [sys.executable, '--clap-worker']


def _run_worker(command, *, stdin, stdout, env, cwd, timeout):
    try:
        from worker_desktop import run_isolated
    except ImportError:
        run_isolated = None
    if run_isolated is not None:
        return int(run_isolated(command, stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL,
                                env=env, cwd=cwd, timeout=timeout))
    result = subprocess.run(command, stdin=stdin, stdout=stdout, stderr=subprocess.DEVNULL,
                            env=env, cwd=cwd, timeout=timeout)
    return result.returncode


def _create_workspace(prefix):
    """Return a private directory for one worker run (raises OSError on failure)."""
    return tempfile.mkdtemp(prefix=prefix)


def _remove_workspace(path):
    shutil.rmtree(path, ignore_errors=True)


def clap_readback(binary_path, identifier, state, timeout=20):
    """Load state into an installed CLAP in a timed worker and return its readback."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    path = probe_bundle.local_path(binary_path, '.clap')
    if (not isinstance(identifier, str) or not identifier or len(identifier) > MAX_STRING
            or '\0' in identifier):
        raise ValueError('Expected a non-empty CLAP plugin ID')
    if not isinstance(state, bytes) or not 0 < len(state) <= LIMIT:
        raise ValueError('Expected nonempty CLAP state of at most 64 MiB')
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 600:
        raise ValueError('Invalid CLAP worker timeout')

    command = _worker_command()
    # Request and response are plain files in the worker directory. tempfile's
    # delete-on-close files (O_TEMPORARY) can block for minutes in restricted
    # Windows sandboxes, and the worker needs inheritable stdio handles anyway.
    try:
        work = _create_workspace('pc-clap-')
    except OSError as exc:
        raise ValueError('Installed CLAP failed to load or rejected the saved state '
                         f'(worker workspace error: {exc})') from exc
    try:
        try:
            request = open(os.path.join(work, 'request.bin'), 'w+b', buffering=0)
            try:
                response = open(os.path.join(work, 'response.bin'), 'w+b', buffering=0)
            except OSError:
                request.close()
                raise
        except OSError as exc:
            raise ValueError('Installed CLAP failed to load or rejected the saved state '
                             f'(worker workspace error: {exc})') from exc
        try:
            _write_frame(request, json.dumps({'path': str(path), 'plugin_id': identifier,
                                              'state_len': len(state)}).encode('utf-8'))
            _write_frame(request, state)
            request.seek(0)
            env = dict(os.environ, TEMP=work, TMP=work, TMPDIR=work)
            try:
                code = _run_worker(command, stdin=request, stdout=response, env=env, cwd=work,
                                   timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise ValueError('Installed CLAP timed out') from exc
            except OSError as exc:
                raise ValueError('Installed CLAP failed to load or rejected the saved state '
                                 f'(worker launch error: {exc})') from exc
            if code:
                raise ValueError('Installed CLAP failed to load or rejected the saved state '
                                 f'(worker exit {code})')
            response.seek(0)
            try:
                raw_report = _read_frame(response)
                report = json.loads(raw_report.decode('utf-8'))
            except (OSError, ValueError, struct.error) as exc:
                raise ValueError('Unexpected CLAP response') from exc
            if not isinstance(report, dict) or type(report.get('ok')) is not bool:
                raise ValueError('Unexpected CLAP response')
            if not report['ok']:
                message = report.get('error')
                if not isinstance(message, str) or not message:
                    raise ValueError('Installed CLAP failed')
                raise ValueError(message)
            try:
                saved = _read_frame(response)
            except (OSError, ValueError, struct.error) as exc:
                raise ValueError('Unexpected CLAP response') from exc
            if response.read(1):
                raise ValueError('Unexpected CLAP response')
            if type(report.get('state_out_len')) is not int or report['state_out_len'] != len(saved):
                raise ValueError('Unexpected CLAP response')
            return saved
        finally:
            request.close()
            response.close()
    finally:
        _remove_workspace(work)
