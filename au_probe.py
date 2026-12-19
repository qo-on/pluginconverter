"""Audio Unit ClassInfo transfer probe (macOS arm64 only).

CoreFoundation and AudioToolbox are loaded lazily inside worker children. The
parent only frames a JSON request and candidate processor state over stdio.
"""

from __future__ import annotations

import ctypes as C
from ctypes import POINTER, c_char_p, c_int32, c_long, c_uint32, c_ulong, c_void_p
import json
import os
from pathlib import Path
import platform as _platform
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import time

import probe_bundle


LIMIT = 64 * 1024 * 1024
_JUCE_MAGIC = b'JUCEPrivateData'
_CLASS_INFO = 0
_SCOPE_GLOBAL = 0
_PROPERTY_LIST_BINARY_V1_0 = 200
_PLATFORM_MESSAGE = 'Installed AU transfer requires macOS arm64'
_AU_TYPES = (b'aufx', b'aumf', b'aumu')


class AudioComponentDescription(C.Structure):
    _fields_ = [
        ('componentType', c_uint32),
        ('componentSubType', c_uint32),
        ('componentManufacturer', c_uint32),
        ('componentFlags', c_uint32),
        ('componentFlagsMask', c_uint32),
    ]


def capability() -> bool:
    return sys.platform == 'darwin' and _platform.machine().lower() == 'arm64'


def strip_juce_vst3_trailer(data: bytes) -> bytes:
    """Remove a structurally valid JUCE 8 VST3 private trailer; else return data.

    The trailer is 8 zero bytes, ``size`` private bytes, an int64 little-endian
    ``size`` and the 15-byte ``JUCEPrivateData`` magic (8 + size + 8 + 15 bytes).
    Anything that does not validate, including other wrapper layouts, is
    returned unchanged so callers decide by round-trip equality.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError('Expected VST3 state bytes')
    data = bytes(data)
    minimum = 8 + 8 + len(_JUCE_MAGIC)
    if len(data) < minimum or not data.endswith(_JUCE_MAGIC):
        return data
    size, = struct.unpack_from('<Q', data, len(data) - 8 - len(_JUCE_MAGIC))
    if size > len(data) - minimum:
        return data
    start = len(data) - minimum - size
    if data[start:start + 8] != bytes(8):
        return data
    return data[:start]


def au_component_codes(identifier):
    """Split 'type:subtype:manufacturer' into three validated FourCC byte strings."""
    if not isinstance(identifier, str):
        raise ValueError('Expected an Audio Unit component identifier')
    parts = identifier.split(':')
    if len(parts) != 3:
        raise ValueError('Expected a type:subtype:manufacturer Audio Unit identifier')
    codes = []
    for part in parts:
        if len(part) != 4 or any(not 32 <= ord(char) <= 126 for char in part):
            raise ValueError('Invalid Audio Unit FourCC')
        codes.append(part.encode('ascii'))
    if codes[0] not in _AU_TYPES:
        raise ValueError('Unsupported Audio Unit type')
    return tuple(codes)


def au_role(identifier):
    type_code, _subtype, _manufacturer = au_component_codes(identifier)
    return 'Generators' if type_code == b'aumu' else 'Effects'


def au_kind(identifier):
    type_code, _subtype, _manufacturer = au_component_codes(identifier)
    return 10 if type_code == b'aumu' else 9


def _plist_dict(plist_bytes):
    if not isinstance(plist_bytes, (bytes, bytearray)) or not plist_bytes or len(plist_bytes) > LIMIT:
        raise ValueError('Expected Audio Unit property list bytes of at most 64 MiB')
    try:
        info = plistlib.loads(bytes(plist_bytes))
    except Exception as exc:
        raise ValueError('Invalid Audio Unit property list') from exc
    if not isinstance(info, dict):
        raise ValueError('Invalid Audio Unit property list')
    return info


def _payload_key(info):
    return 'jucePluginState' if 'jucePluginState' in info else 'data'


def extract_au_payload(plist_bytes):
    """Return (processor_state, key) using jucePluginState, else data."""
    info = _plist_dict(plist_bytes)
    key = _payload_key(info)
    payload = info.get(key)
    if not isinstance(payload, bytes) or not payload or len(payload) > LIMIT:
        raise ValueError('Missing Audio Unit processor state')
    return payload, key


def replace_au_payload(plist_bytes, candidate_bytes):
    """Return a binary property list with the processor state payload replaced."""
    info = _plist_dict(plist_bytes)
    if (not isinstance(candidate_bytes, bytes) or not candidate_bytes
            or len(candidate_bytes) > LIMIT):
        raise ValueError('Expected nonempty Audio Unit processor state of at most 64 MiB')
    key = _payload_key(info)
    replaced = dict(info)
    replaced[key] = candidate_bytes
    try:
        data = plistlib.dumps(replaced, fmt=plistlib.FMT_BINARY, sort_keys=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('Cannot serialize Audio Unit property list') from exc
    if len(data) > LIMIT:
        raise ValueError('Audio Unit property list exceeds 64 MiB')
    payload, check_key = extract_au_payload(data)
    if check_key != key or payload != candidate_bytes:
        raise ValueError('Replaced Audio Unit processor state did not round-trip')
    return data


def validate_au_class_info(plist_bytes, identifier=None):
    """Validate an AU class-info plist against the FL wrapper AU state rules."""
    info = _plist_dict(plist_bytes)
    if (info.get('version') not in (0, 1) or 'part' in info
            or info.get('bypass', False) or info.get('file-references')):
        raise ValueError('Unsupported Audio Unit class info')
    codes = []
    for field in ('type', 'subtype', 'manufacturer'):
        value = info.get(field)
        if type(value) is not int or not 0 < value < 2 ** 32:
            raise ValueError('Missing Audio Unit description')
        code = value.to_bytes(4, 'big')
        if any(char < 32 or char > 126 for char in code):
            raise ValueError('Invalid Audio Unit FourCC')
        codes.append(code)
    if codes[0] not in _AU_TYPES:
        raise ValueError('Unsupported Audio Unit type')
    if identifier is not None and tuple(codes) != au_component_codes(identifier):
        raise ValueError('Audio Unit class info does not match the selected component')
    key = _payload_key(info)
    payload = info.get(key)
    if not isinstance(payload, bytes) or not payload or len(payload) > LIMIT:
        raise ValueError('Missing Audio Unit processor state')
    return {
        'identifier': b':'.join(codes).decode('ascii'),
        'codes': tuple(codes),
        'payload': payload,
        'key': key,
    }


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


def _frameworks():
    """Load CoreFoundation/AudioToolbox with explicit prototypes (macOS only)."""
    cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    toolbox = C.CDLL('/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox')
    cf.CFDataCreate.restype = c_void_p
    cf.CFDataCreate.argtypes = [c_void_p, c_char_p, c_long]
    cf.CFDataGetBytePtr.restype = c_void_p
    cf.CFDataGetBytePtr.argtypes = [c_void_p]
    cf.CFDataGetLength.restype = c_long
    cf.CFDataGetLength.argtypes = [c_void_p]
    cf.CFRelease.restype = None
    cf.CFRelease.argtypes = [c_void_p]
    cf.CFGetTypeID.restype = c_ulong
    cf.CFGetTypeID.argtypes = [c_void_p]
    cf.CFDataGetTypeID.restype = c_ulong
    cf.CFDataGetTypeID.argtypes = []
    cf.CFPropertyListCreateWithData.restype = c_void_p
    cf.CFPropertyListCreateWithData.argtypes = [c_void_p, c_void_p, c_ulong, c_void_p, c_void_p]
    cf.CFPropertyListCreateData.restype = c_void_p
    cf.CFPropertyListCreateData.argtypes = [c_void_p, c_void_p, c_long, c_ulong, c_void_p]
    toolbox.AudioComponentFindNext.restype = c_void_p
    toolbox.AudioComponentFindNext.argtypes = [c_void_p, POINTER(AudioComponentDescription)]
    toolbox.AudioComponentInstanceNew.restype = c_int32
    toolbox.AudioComponentInstanceNew.argtypes = [c_void_p, POINTER(c_void_p)]
    toolbox.AudioUnitSetProperty.restype = c_int32
    toolbox.AudioUnitSetProperty.argtypes = [c_void_p, c_uint32, c_uint32, c_uint32, c_void_p, c_uint32]
    toolbox.AudioUnitGetProperty.restype = c_int32
    toolbox.AudioUnitGetProperty.argtypes = [c_void_p, c_uint32, c_uint32, c_uint32, c_void_p,
                                             POINTER(c_uint32)]
    toolbox.AudioUnitUninitialize.restype = c_int32
    toolbox.AudioUnitUninitialize.argtypes = [c_void_p]
    toolbox.AudioComponentInstanceDispose.restype = c_int32
    toolbox.AudioComponentInstanceDispose.argtypes = [c_void_p]
    # AudioComponentFindNext returns a registry handle borrowed from the
    # system component registry.  AudioToolbox exposes no release operation
    # for that handle; only instances created from it are disposed below.
    return cf, toolbox


def _plist_bytes_from_ref(cf, reference):
    if cf.CFGetTypeID(reference) == cf.CFDataGetTypeID():
        length = cf.CFDataGetLength(reference)
        if not 0 < length <= LIMIT:
            raise ValueError('Invalid Audio Unit ClassInfo data')
        pointer = cf.CFDataGetBytePtr(reference)
        if not pointer:
            raise ValueError('Invalid Audio Unit ClassInfo data')
        return C.string_at(pointer, length)
    data_ref = cf.CFPropertyListCreateData(None, reference, _PROPERTY_LIST_BINARY_V1_0, 0, None)
    if not data_ref:
        raise ValueError('Cannot serialize Audio Unit ClassInfo')
    try:
        length = cf.CFDataGetLength(data_ref)
        if not 0 < length <= LIMIT:
            raise ValueError('Invalid Audio Unit ClassInfo data')
        pointer = cf.CFDataGetBytePtr(data_ref)
        if not pointer:
            raise ValueError('Invalid Audio Unit ClassInfo data')
        return C.string_at(pointer, length)
    finally:
        cf.CFRelease(data_ref)


def _get_class_info(cf, toolbox, unit):
    value = c_void_p()
    size = c_uint32(C.sizeof(c_void_p))
    status = toolbox.AudioUnitGetProperty(unit, _CLASS_INFO, _SCOPE_GLOBAL, 0,
                                          C.byref(value), C.byref(size))
    if status or not value.value:
        raise ValueError(f'Audio Unit ClassInfo read failed (OSStatus {status})')
    try:
        if size.value != C.sizeof(c_void_p):
            raise ValueError('Unexpected Audio Unit ClassInfo size')
        return _plist_bytes_from_ref(cf, value.value)
    finally:
        cf.CFRelease(value)


def _set_class_info(cf, toolbox, unit, plist_bytes):
    data_ref = cf.CFDataCreate(None, bytes(plist_bytes), len(plist_bytes))
    if not data_ref:
        raise ValueError('Cannot create Audio Unit ClassInfo data')
    try:
        plist_ref = cf.CFPropertyListCreateWithData(None, data_ref, 0, None, None)
    finally:
        cf.CFRelease(data_ref)
    if not plist_ref:
        raise ValueError('Invalid Audio Unit ClassInfo property list')
    try:
        value = c_void_p(plist_ref)
        status = toolbox.AudioUnitSetProperty(unit, _CLASS_INFO, _SCOPE_GLOBAL, 0,
                                              C.byref(value), C.sizeof(c_void_p))
    finally:
        cf.CFRelease(plist_ref)
    if status:
        raise ValueError(f'Audio Unit rejected the saved state (OSStatus {status})')


def read_class_info(path, identifier):
    """Read the ClassInfo template plist from an installed component without modifying it."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    identifier = ':'.join(code.decode('ascii') for code in au_component_codes(identifier))
    path = probe_bundle.local_path(path, '.component')
    binary = probe_bundle.binary_for(path, 'AU', 'darwin')
    if binary is None:
        raise ValueError('Expected an installed local Audio Unit component')
    if not probe_bundle.check_arch(binary, 'arm64'):
        raise ValueError('Expected an installed local arm64 Audio Unit component')
    type_code, subtype_code, manufacturer_code = au_component_codes(identifier)
    description = AudioComponentDescription(
        int.from_bytes(type_code, 'big'), int.from_bytes(subtype_code, 'big'),
        int.from_bytes(manufacturer_code, 'big'), 0, 0)
    cf, toolbox = _frameworks()
    component = toolbox.AudioComponentFindNext(None, C.byref(description))
    if not component:
        raise ValueError('The installed Audio Unit component was not found')
    unit = c_void_p()
    status = toolbox.AudioComponentInstanceNew(component, C.byref(unit))
    if status or not unit.value:
        raise ValueError(f'Audio Unit instance creation failed (OSStatus {status})')
    try:
        plist = _get_class_info(cf, toolbox, unit)
    finally:
        toolbox.AudioUnitUninitialize(unit)
        toolbox.AudioComponentInstanceDispose(unit)
    final = validate_au_class_info(plist, identifier)
    return plist, {'payload_key': final['key'], 'payload_len': len(final['payload'])}


def transfer_class_info(path, identifier, candidate):
    """Worker-side AU ClassInfo template round-trip; returns (final_plist, info)."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    if not isinstance(candidate, bytes) or not 0 < len(candidate) <= LIMIT:
        raise ValueError('Expected nonempty Audio Unit processor state of at most 64 MiB')
    identifier = ':'.join(code.decode('ascii') for code in au_component_codes(identifier))
    path = probe_bundle.local_path(path, '.component')
    binary = probe_bundle.binary_for(path, 'AU', 'darwin')
    if binary is None:
        raise ValueError('Expected an installed local Audio Unit component')
    if not probe_bundle.check_arch(binary, 'arm64'):
        raise ValueError('Expected an installed local arm64 Audio Unit component')
    type_code, subtype_code, manufacturer_code = au_component_codes(identifier)
    description = AudioComponentDescription(
        int.from_bytes(type_code, 'big'), int.from_bytes(subtype_code, 'big'),
        int.from_bytes(manufacturer_code, 'big'), 0, 0)
    cf, toolbox = _frameworks()
    component = toolbox.AudioComponentFindNext(None, C.byref(description))
    if not component:
        raise ValueError('The installed Audio Unit component was not found')
    unit = c_void_p()
    status = toolbox.AudioComponentInstanceNew(component, C.byref(unit))
    if status or not unit.value:
        raise ValueError(f'Audio Unit instance creation failed (OSStatus {status})')
    try:
        template_plist = _get_class_info(cf, toolbox, unit)
        template_payload, template_key = extract_au_payload(template_plist)
        replacement = replace_au_payload(template_plist, candidate)
        _set_class_info(cf, toolbox, unit, replacement)
        final_plist = _get_class_info(cf, toolbox, unit)
    finally:
        toolbox.AudioUnitUninitialize(unit)
        toolbox.AudioComponentInstanceDispose(unit)
    final = validate_au_class_info(final_plist, identifier)
    info = {
        'template_key': template_key,
        'template_len': len(template_payload),
        'payload_len': len(final['payload']),
        'exact_match': final['payload'] == candidate and final['key'] == template_key,
    }
    return final_plist, info


def au_worker(stdin=None, stdout=None, stderr=None):
    """Worker entry point: framed JSON request + candidate payload in, plist out."""
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout.buffer if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    try:
        request = json.loads(_read_frame(stdin).decode('utf-8'))
        if not isinstance(request, dict):
            raise ValueError('Invalid AU worker request')
        path = request.get('path')
        identifier = request.get('identifier')
        state_len = request.get('state_len')
        if (not isinstance(path, str) or not path or '\0' in path
                or not isinstance(identifier, str) or not identifier or '\0' in identifier
                or not isinstance(state_len, int) or isinstance(state_len, bool)
                or not 0 < state_len <= LIMIT):
            raise ValueError('Invalid AU worker request')
        payload = _read_frame(stdin)
        if len(payload) != state_len:
            raise ValueError('AU worker state length does not match the request')
    except (OSError, ValueError, struct.error) as error:
        print(error, file=stderr)
        return 2

    started = time.monotonic()
    try:
        final_plist, info = transfer_class_info(path, identifier, payload)
    except Exception as exc:
        response = {
            'ok': False, 'identifier': identifier, 'template_key': None, 'template_len': None,
            'payload_len': None, 'exact_match': False, 'error': str(exc),
            'elapsed_ms': int((time.monotonic() - started) * 1000),
        }
        _write_frame(stdout, json.dumps(response, ensure_ascii=False).encode('utf-8'))
        return 0
    exact = info.get('exact_match') is True
    response = {
        'ok': True,
        'identifier': identifier,
        'template_key': info.get('template_key'),
        'template_len': info.get('template_len'),
        'payload_len': info.get('payload_len'),
        'exact_match': exact,
        'error': None,
        'elapsed_ms': int((time.monotonic() - started) * 1000),
    }
    _write_frame(stdout, json.dumps(response, ensure_ascii=False).encode('utf-8'))
    _write_frame(stdout, final_plist)
    return 0


def _worker_command():
    if not getattr(sys, 'frozen', False):
        return [sys.executable, '-E', '-B', '-S', str(Path(sys.argv[0]).resolve()), '--au-worker']
    return [sys.executable, '--au-worker']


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


def round_trip(path, identifier, candidate, timeout=20):
    """Run the AU ClassInfo round-trip in a timed worker and return the verified plist."""
    if not capability():
        raise ValueError(_PLATFORM_MESSAGE)
    path = probe_bundle.local_path(path, '.component')
    au_component_codes(identifier)
    if not isinstance(candidate, bytes) or not 0 < len(candidate) <= LIMIT:
        raise ValueError('Expected nonempty Audio Unit processor state of at most 64 MiB')
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 600:
        raise ValueError('Invalid AU worker timeout')

    command = _worker_command()
    # Plain files instead of tempfile.TemporaryFile: delete-on-close handles can
    # block in restricted Windows sandboxes when the worker needs inheritable stdio.
    try:
        work = _create_workspace('pc-au-')
    except OSError as exc:
        raise ValueError('Installed AU failed to load or rejected the saved state '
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
            raise ValueError('Installed AU failed to load or rejected the saved state '
                             f'(worker workspace error: {exc})') from exc
        try:
            _write_frame(request, json.dumps({'path': str(path), 'identifier': identifier,
                                              'state_len': len(candidate)}).encode('utf-8'))
            _write_frame(request, candidate)
            request.seek(0)
            env = dict(os.environ, TEMP=work, TMP=work, TMPDIR=work)
            try:
                code = _run_worker(command, stdin=request, stdout=response, env=env, cwd=work,
                                   timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                raise ValueError('Installed AU timed out') from exc
            except OSError as exc:
                raise ValueError('Installed AU failed to load or rejected the saved state '
                                 f'(worker launch error: {exc})') from exc
            if code:
                raise ValueError('Installed AU failed to load or rejected the saved state '
                                 f'(worker exit {code})')
            response.seek(0)
            try:
                report = json.loads(_read_frame(response).decode('utf-8'))
            except (OSError, ValueError, struct.error) as exc:
                raise ValueError('Unexpected AU response') from exc
            if not isinstance(report, dict) or type(report.get('ok')) is not bool:
                raise ValueError('Unexpected AU response')
            if not report['ok']:
                message = report.get('error')
                if not isinstance(message, str) or not message:
                    raise ValueError('Installed AU failed')
                raise ValueError(message)
            if report.get('identifier') != identifier:
                raise ValueError('Unexpected AU response')
            template_key = report.get('template_key')
            if template_key not in ('jucePluginState', 'data'):
                raise ValueError('Unexpected AU response')
            template_len = report.get('template_len')
            payload_len = report.get('payload_len')
            if (type(template_len) is not int or not 0 < template_len <= LIMIT
                    or type(payload_len) is not int or not 0 < payload_len <= LIMIT):
                raise ValueError('Unexpected AU response')
            try:
                plist = _read_frame(response)
            except (OSError, ValueError, struct.error) as exc:
                raise ValueError('Unexpected AU response') from exc
            if response.read(1):
                raise ValueError('Unexpected AU response')
            if type(report.get('exact_match')) is not bool:
                raise ValueError('Unexpected AU response')
            if not report['exact_match']:
                raise ValueError('Installed AU did not return the exact state that was loaded')
            try:
                validated = validate_au_class_info(plist, identifier)
            except ValueError as exc:
                raise ValueError('Unexpected AU response') from exc
            if (validated['key'] != template_key
                    or len(validated['payload']) != payload_len
                    or validated['payload'] != candidate):
                raise ValueError('Installed AU did not return the exact state that was loaded')
            return plist
        finally:
            request.close()
            response.close()
    finally:
        _remove_workspace(work)
