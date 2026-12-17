"""Translate saved processor state and verify the destination VST3 readback."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from uuid import UUID
from xml.etree import ElementTree

import vst3_preset


LIMIT = 64 * 1024 * 1024
JUCE_TRAILER = bytes(16) + b'JUCEPrivateData'
_BYPASS_OFF = b'JUCEPrivateData\0\x01\x01Bypass\0\x01\x01\x03\0'
JUCE_BYPASS_TRAILER = bytes(8) + _BYPASS_OFF + struct.pack('<Q', len(_BYPASS_OFF)) + b'JUCEPrivateData'
AUTO_TUNE_CID = '56535441-5438-3141-7574-6F2D54756E65'


def _read_payload(stream):
    header = stream.read(4)
    if len(header) != 4:
        raise ValueError('Missing VST3 response')
    size = int.from_bytes(header, 'little')
    if size > LIMIT:
        raise ValueError('VST3 response exceeds 64 MiB')
    data = stream.read(size)
    if len(data) != size:
        raise ValueError('Truncated VST3 response')
    return data


def _write_payload(stream, *payloads):
    for data in payloads:
        if len(data) > LIMIT:
            raise ValueError('State exceeds 64 MiB')
        stream.write(struct.pack('<I', len(data)))
        stream.write(data)


def worker():
    from vst3_probe import probe
    try:
        stream = sys.stdin.buffer
        path, cid = json.loads(_read_payload(stream))
        comp, cont, ids = probe(path, cid, _read_payload(stream), _read_payload(stream))
        _write_payload(sys.stdout.buffer, comp, cont, struct.pack(f'<{len(ids)}I', *ids))
        return 0
    except (OSError, ValueError, RuntimeError, struct.error) as error:
        print(error, file=sys.stderr)
        return 2


def _worker_command():
    if not getattr(sys, 'frozen', False):
        return [sys.executable, '-E', '-B', '-S', str(Path(sys.argv[0]).resolve()), '--vst3-worker']
    return [sys.executable, '--vst3-worker']


def _run_worker_process(command, request, response, env, work, timeout=20):
    """Start a timed worker process; frozen Windows builds use a private desktop."""
    frozen_windows = sys.platform == 'win32' and getattr(sys, 'frozen', False)
    run_isolated = None
    if frozen_windows:
        try:
            from worker_desktop import run_isolated
        except ImportError:
            run_isolated = None
    try:
        if run_isolated is not None:
            return run_isolated(command, stdin=request, stdout=response, stderr=subprocess.DEVNULL,
                                env=env, cwd=work, timeout=timeout)
        creationflags = 0x08000000 if sys.platform == 'win32' else 0
        completed = subprocess.run(command, stdin=request, stdout=response, stderr=subprocess.DEVNULL,
                                   env=env, cwd=work, timeout=timeout, creationflags=creationflags)
        return completed.returncode
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Installed VST3 timed out') from exc
    except (OSError, RuntimeError) as exc:
        raise ValueError(f'Cannot start the installed plugin worker: {exc}') from exc


def readback(path, cid, component, controller):
    import vst3_probe
    if not vst3_probe.capability():
        raise ValueError('Installed VST3 testing requires Windows x64 or macOS arm64')
    command = _worker_command()
    # Antares can fail TLS initialization when the inherited Windows temp path is unwritable.
    with (tempfile.TemporaryDirectory(prefix='pc-vst3-') as work,
          tempfile.TemporaryFile(dir=work) as request, tempfile.TemporaryFile(dir=work) as response):
        _write_payload(request, json.dumps([path, cid]).encode(), component, controller)
        request.seek(0)
        env = dict(os.environ, TEMP=work, TMP=work, TMPDIR=work)
        code = _run_worker_process(command, request, response, env, work, timeout=20)
        if code:
            raise ValueError(f'Installed VST3 failed to load or rejected the saved state (worker exit {code})')
        response.seek(0)
        comp, cont, ids = (_read_payload(response) for _ in range(3))
        if response.read(1) or len(ids) % 4 or len(ids) > 65536 * 4:
            raise ValueError('Unexpected VST3 response')
        return comp, cont, list(struct.unpack(f'<{len(ids)//4}I', ids))


def processor_data(source):
    if source.format == 'CLAP':
        state = source.fields[53]
        if not state.startswith(bytes(4)):
            raise ValueError('Unsupported FL CLAP state header')
        data = state[4:]
    elif source.format == 'AU':
        from flp_events import au_state
        data = au_state(source.fields[53])[2]
    else:
        raise ValueError('Expected a CLAP or Audio Unit instance')
    if not data or len(data) > LIMIT:
        raise ValueError('Empty or oversized processor state')
    return data


def has_vst3_preset(data):
    """Return whether processor bytes begin with a VST3 preset container marker."""
    return isinstance(data, bytes) and data[:4] == b'VST3'


def parse_vst3_preset(data, expected_cid=None):
    """Parse a bounded VST3 preset with component, optional controller and Info metadata."""
    if not has_vst3_preset(data) or len(data) < 56 or len(data) > LIMIT:
        raise ValueError('Invalid or oversized VST3 preset container')
    magic, version, raw_cid, directory = struct.unpack_from('<4sI32sQ', data)
    if magic != b'VST3' or version != 1 or not re.fullmatch(rb'[0-9A-Fa-f]{32}', raw_cid):
        raise ValueError('Invalid VST3 preset header')
    try:
        cid = UUID(raw_cid.decode('ascii'))
        if expected_cid is not None and UUID(str(expected_cid)) != cid:
            raise ValueError('VST3 preset class ID does not match the selected instance')
    except (UnicodeDecodeError, AttributeError, TypeError) as exc:
        raise ValueError('Invalid VST3 preset class ID') from exc
    if not cid.int:
        raise ValueError('VST3 preset class ID must not be zero')
    if directory < 48 or directory > len(data) - 8 or directory + 8 > LIMIT:
        raise ValueError('VST3 preset directory is outside the container')
    if data[directory:directory + 4] != b'List':
        raise ValueError('Missing VST3 preset chunk directory')
    count, = struct.unpack_from('<I', data, directory + 4)
    if not 1 <= count <= 3 or directory + 8 + count * 20 != len(data):
        raise ValueError('Invalid VST3 preset chunk directory length')

    chunks = {}
    ranges = []
    empty_controller_offset = None
    for index in range(count):
        kind, offset, size = struct.unpack_from('<4sQQ', data, directory + 8 + index * 20)
        if kind not in (b'Comp', b'Cont', b'Info') or kind in chunks:
            raise ValueError('Unknown or duplicate VST3 preset chunk')
        if offset < 48 or offset > directory or size > directory - offset:
            raise ValueError('VST3 preset chunk exceeds its data bounds')
        chunks[kind] = data[offset:offset + size]
        if size:
            ranges.append((offset, offset + size))
        elif kind == b'Cont':
            empty_controller_offset = offset
        else:
            raise ValueError('Empty VST3 component or metadata chunk')
    if b'Comp' not in chunks:
        raise ValueError('VST3 preset is missing its component state')

    # Every byte outside the header and directory must belong to an allowed chunk.
    cursor = 48
    boundaries = {48}
    for start, end in sorted(ranges):
        if start != cursor:
            raise ValueError('VST3 preset contains overlapping or unlisted data')
        cursor = end
        boundaries.add(cursor)
    if cursor != directory:
        raise ValueError('VST3 preset contains unlisted data before its directory')
    if empty_controller_offset is not None and empty_controller_offset not in boundaries:
        raise ValueError('Empty VST3 controller has an invalid offset')

    metadata = {}
    metadata_types = {}
    if b'Info' in chunks:
        raw = chunks[b'Info']
        if b'<!' in raw:
            raise ValueError('VST3 preset metadata cannot contain declarations')
        try:
            parser = ElementTree.XMLParser(target=ElementTree.TreeBuilder(insert_comments=True, insert_pis=True))
            root = ElementTree.fromstring(raw, parser=parser)
        except (ElementTree.ParseError, ValueError, LookupError) as exc:
            raise ValueError('Invalid VST3 preset metadata XML') from exc
        if root.tag != 'MetaInfo' or (root.text and root.text.strip()):
            raise ValueError('Unexpected VST3 preset metadata root')
        for attribute in root:
            if (attribute.tag != 'Attribute' or set(attribute.attrib) != {'id', 'type', 'value'}
                    or not attribute.attrib['id'] or attribute.attrib['id'] in metadata
                    or not attribute.attrib['type'] or len(attribute) or attribute.text
                    or (attribute.tail and attribute.tail.strip())):
                raise ValueError('Invalid VST3 preset metadata attribute')
            metadata[attribute.attrib['id']] = attribute.attrib['value']
            metadata_types[attribute.attrib['id']] = attribute.attrib['type']

    return {'cid': cid.hex.upper(), 'component': chunks[b'Comp'],
            'controller': chunks.get(b'Cont', b''), 'metadata': metadata,
            'metadata_types': metadata_types}


def _streams(data):
    if data.startswith(b'FFBS'):
        if len(data) < 16 or data[4:8] != struct.pack('<I', 1):
            raise ValueError('Unsupported FabFilter state version')
        end = 12 + 4 * int.from_bytes(data[8:12], 'little')
        if end <= 12 or end + 12 > len(data) or data[end:end+1] != b'F':
            raise ValueError('Unrecognized FabFilter state sections')
        return data[:end] + b'FFpr\x01' + bytes(7), data[end:] + b'FFed' + bytes(8)
    return data, b''


def transfer(source, target, path):
    if (source.version != 12 or target.format != 'VST3' or source.role != target.role
            or source.fields[50][4:] != bytes(12) or target.fields[50][4:] != bytes(12)):
        raise ValueError('Incompatible wrapper type or flags')
    if set(source.fields) - {1, 2, 30, 31, 32, 50, 51, 52, 53, 54, 55, 56, 57, 58}:
        raise ValueError('Unknown wrapper fields prevent conversion')
    data = processor_data(source)
    embedded = has_vst3_preset(data)
    if embedded:
        preset = parse_vst3_preset(data, target.identifier)
        component, controller = preset['component'], preset['controller']
    else:
        component, controller = _streams(data)
    comp, cont, ids = readback(path, target.identifier, component, controller)
    if embedded:
        if comp != component or cont != controller:
            raise ValueError('VST3 did not return the exact embedded component and controller streams')
    elif controller:
        if comp != component or cont != controller or comp[:-12] + cont[:-12] != data:
            raise ValueError('VST3 did not return both original state sections')
    elif comp != data and comp != data + JUCE_TRAILER and comp != data + JUCE_BYPASS_TRAILER:
        raise ValueError('VST3 did not return the original processor state')
    if not ids or len(ids) != len(set(ids)) or 0xffffffff in ids:
        raise ValueError('Invalid VST3 parameter IDs')
    fields = {k: v for k, v in source.fields.items() if k < 50}
    fields.update((k, target.fields[k]) for k in (50, 52, 54, 55, 56))
    fields[55] = path.encode('utf-8')
    fields[53] = vst3_preset.state_bytes(comp, cont, ids)
    return fields, {'processor_sha256': sha256(data).hexdigest(), 'target_cid': target.identifier,
                    'parameter_count': len(ids), 'verification': 'installed_vst3_state_readback'}


def auto_tune_state(source):
    """Validate the self-contained JUCE session data from the AT81 Audio Unit."""
    if (source.format != 'AU' or source.identifier != 'aumf:AT81:VST ' or source.fields[54] != b'Auto-Tune Pro'
            or source.fields[50] != struct.pack('<4I', 9, 0, 0, 0)
            or set(source.fields) - {1, 2, 30, 31, 32, 50, 51, 52, 53, 54, 55, 56}):
        raise ValueError('Unsupported Auto-Tune Pro Audio Unit')
    data = processor_data(source)
    if (data[:4] != b'VC2!' or len(data) != 9 + int.from_bytes(data[4:8], 'little') or data[-1:] != b'\0'
            or not data[8:].startswith(b'<?xml') or b'<!' in data):
        raise ValueError('Unsupported Auto-Tune Pro JUCE state')
    try:
        root = ElementTree.fromstring(data[8:-1].decode('utf-8'))
    except ElementTree.ParseError as exc:
        raise ValueError('Invalid Auto-Tune Pro preset XML') from exc
    versions = [chunk.get('ChunkVersion') for chunk in root]
    if (root.tag != 'SessionChunkData' or versions not in (['10.0.0'], ['10.0.0', '11.0.0'])
            or any(c.tag != 'ChunkForVersion' or len(c.findall('Parameters')) != 1
                   or not c.find('Parameters').get('ParamsData') for c in root)):
        raise ValueError('Unsupported Auto-Tune Pro session version or parameter data')
    return data


def embed_auto_tune(source, stub, path):
    data = auto_tune_state(source)
    if stub.identifier != AUTO_TUNE_CID or stub.role != 'Effects':
        raise ValueError('Expected the AT81 VST3 effect')
    fields = {k: v for k, v in source.fields.items() if k < 50}
    fields.update((k, stub.fields[k]) for k in (50, 52, 54, 55, 56))
    fields[55] = path.encode('utf-8')
    # This VST3 class stores its versioned XML inside a JUCE component with 113 FL parameter IDs.
    fields[53] = vst3_preset.state_bytes(data + JUCE_TRAILER, b'', range(113))
    return fields, {'processor_sha256': sha256(data).hexdigest(), 'target_cid': stub.identifier,
                    'parameter_count': 113, 'verification': 'embedded_only',
                    'warning': 'Full AU processor data embedded. Installed versions can ignore newer settings.'}


PRO_Q_CID = 'ED57BD72-5C60-467E-A64D-D2F400758B6F'


def _check_pro_q_controller(data):
    if not data.startswith(b'FQ4p\x03\0\0\0'):
        raise ValueError('Unsupported Pro-Q 4 controller version')
    cursor = 8

    def word():
        nonlocal cursor
        if cursor + 4 > len(data):
            raise ValueError('Truncated Pro-Q 4 controller')
        value, = struct.unpack_from('<I', data, cursor)
        cursor += 4
        return value

    def string():
        nonlocal cursor
        size = word()
        if size > len(data) - cursor:
            raise ValueError('Truncated Pro-Q 4 string')
        data[cursor:cursor + size].decode('utf-8')
        cursor += size

    string()  # Preset name
    word()
    word()
    string()  # Preserve the source track label, which the VST3 may rename on load.
    if word() != 0 or data[cursor:cursor + 4] != b'CuSV':
        raise ValueError('Missing Pro-Q 4 metadata')
    cursor += 4
    if word() != 1:
        raise ValueError('Unsupported Pro-Q 4 metadata version')
    count = word()
    if count > (len(data) - cursor) // 8:
        raise ValueError('Invalid Pro-Q 4 metadata count')
    for _ in range(count):
        string()
        string()
    if cursor != len(data):
        raise ValueError('Unexpected trailing Pro-Q 4 data')


def pro_q_fields(wrapper, target_path):
    """Convert the 600-value Pro-Q 4 CLAP layout without loading a plugin."""
    from math import isfinite
    from uuid import UUID

    fields = wrapper.fields
    if (wrapper.version != 12 or wrapper.format != 'CLAP' or wrapper.identifier != 'com.FabFilter.Pro-Q.4'
            or fields.get(58) != b'com.FabFilter.Pro-Q.4' or fields.get(54) != b'Pro-Q 4'
            or fields.get(56) != b'FabFilter' or fields.get(50) != struct.pack('<4I', 11, 0, 0, 0)
            or 51 in fields or 52 in fields or 53 not in fields):
        raise ValueError('Expected the Pro-Q 4 CLAP effect wrapper')
    if not target_path.lower().endswith('.vst3') or '\0' in target_path:
        raise ValueError('Expected a local Pro-Q 4 VST3 path')
    data = processor_data(wrapper)
    if not data.startswith(struct.pack('<4sII', b'FFBS', 1, 600)):
        raise ValueError('Unsupported Pro-Q 4 state header')
    component, controller = _streams(data)
    if not all(isfinite(value) for value in struct.unpack_from('<600f', component, 12)):
        raise ValueError('Non-finite Pro-Q 4 parameter')
    _check_pro_q_controller(controller[:-12])
    ids = (*range(600), *range(0x40000000, 0x40000000 + 137))
    replacements = {50: struct.pack('<4I', 7, 0, 0, 0), 52: UUID(PRO_Q_CID).bytes_le,
                    53: vst3_preset.state_bytes(component, controller, ids),
                    54: b'FabFilter Pro-Q 4', 55: target_path.encode('utf-8')}
    converted = {}
    for key, value in fields.items():
        if key == 58:
            key = 52
        converted[key] = replacements.get(key, value)
    return converted


def clap_readback(binary_path, identifier, state, timeout=20):
    """Probe an installed CLAP plugin through its timed worker."""
    try:
        from clap_transfer import clap_readback as runner
    except ImportError:
        from clap_probe import clap_readback as runner
    return runner(binary_path, identifier, state, timeout=timeout)
