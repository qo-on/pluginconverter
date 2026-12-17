"""FLdt event framing, saved Fruity Wrapper instances and FL database stubs."""

from dataclasses import dataclass
from hashlib import sha256
import plistlib
import struct
from uuid import UUID
from xml.etree import ElementTree


def encode_length(size: int) -> bytes:
    if not 0 <= size <= 0xffffffff:
        raise ValueError('Event length outside uint32')
    out = bytearray()
    while size >= 128:
        out.append(128 | (size & 127))
        size >>= 7
    out.append(size)
    return bytes(out)


@dataclass(frozen=True)
class Event:
    offset: int
    tag: int
    length_bytes: bytes
    payload: bytes

    @property
    def start(self):
        return self.offset + 1 + len(self.length_bytes)

    def render(self, payload=None):
        data = self.payload if payload is None else payload
        length = self.length_bytes
        if len(data) != len(self.payload):
            if self.tag < 192:
                raise ValueError('Fixed-width event cannot change size')
            length = encode_length(len(data))
        return bytes([self.tag]) + length + data


def events(data: bytes, base: int = 0):
    cursor = 0
    while cursor < len(data):
        offset = cursor
        tag = data[cursor]
        cursor += 1
        if tag < 192:
            size = 1 << (tag // 64)
        else:
            size = 0
            for shift in range(0, 35, 7):
                if cursor >= len(data):
                    raise ValueError(f'Truncated event length at {base + offset}')
                byte = data[cursor]
                cursor += 1
                if shift == 28 and byte > 15:
                    raise ValueError(f'Oversized event length at {base + offset}')
                size |= (byte & 127) << shift
                if byte < 128:
                    break
        end = cursor + size
        if end > len(data):
            raise ValueError(f'Event at {base + offset} exceeds FLdt bounds')
        yield Event(base + offset, tag, data[offset + 1:cursor], data[cursor:end])
        cursor = end


@dataclass(frozen=True)
class Wrapper:
    event_index: int
    event: Event
    fields: dict[int, bytes]
    path_start: int
    path: str
    format: str
    identifier: str
    slot: int | None

    @property
    def offset(self):
        return self.event.start + self.path_start

    @property
    def role(self):
        if self.format == 'AU':
            return 'Generators' if self.identifier.startswith('aumu:') else 'Effects'
        return 'Generators' if self.fields[50][0] in (4, 8, 12) else 'Effects'

    @property
    def version(self):
        return self.event.payload[0]

    def metadata(self):
        state = self.fields.get(53, b'')
        return {
            'event_index': self.event_index, 'event_offset': self.event.offset,
            'slot_index': self.slot, 'wrapper_version': self.version, 'role': self.role,
            'has_saved_state': bool(state),
            'name': self.fields[54].decode('utf-8', 'replace'),
            'vendor': self.fields.get(56, b'').decode('utf-8', 'replace'),
            'plugin_id': self.identifier,
            'plugin_id_namespace': {'VST3': 'FL VST3 GUID', 'VST2': 'VST2 unique ID',
                                     'CLAP': 'FL CLAP field 58', 'AU': 'Audio Unit component'}[self.format],
            'state_field_bytes': len(state), 'state_field_sha256': sha256(state).hexdigest(),
            'state_marker': 'FFBS' if state[4:8] == b'FFBS' else None,
        }

    def replace_path(self, path: str) -> bytes:
        if self.format == 'AU' and 55 not in self.fields:
            raise ValueError('Audio Unit wrapper has no path field')
        suffixes = {'VST3': ('.vst3',), 'VST2': ('.vst', '.dll', '.so'), 'CLAP': ('.clap',), 'AU': ('.component',)}
        if not path.lower().endswith(suffixes[self.format]) or '\x00' in path:
            raise ValueError('A path relink must keep the plugin format')
        raw = path.encode('utf-8')
        data = self.event.payload
        i = self.path_start
        return data[:i-8] + struct.pack('<Q', len(raw)) + raw + data[i+len(self.fields[55]):]


def au_state(state):
    """Read a complete Apple class-info plist, including the AudioComponentDescription."""
    if len(state) < 12 or struct.unpack_from('<IQ', state) != (0, len(state) - 12):
        raise ValueError('Invalid FL Audio Unit state length')
    state = state[12:]
    if (len(state) > 64 * 1024 * 1024 or not state.startswith((b'bplist00', b'<?xml', b'<plist'))
            or b'<!ENTITY' in state):
        raise ValueError('Unsupported Audio Unit state framing')
    try:
        info = plistlib.loads(state)
    except Exception as exc:
        raise ValueError('Invalid Audio Unit property list') from exc
    if (not isinstance(info, dict) or info.get('version') not in (0, 1) or 'part' in info
            or info.get('bypass', False) or info.get('file-references')):
        raise ValueError('Unsupported Audio Unit class info')
    codes = []
    for key in ('type', 'subtype', 'manufacturer'):
        value = info.get(key)
        if type(value) is not int or not 0 < value < 2**32:
            raise ValueError('Missing Audio Unit description')
        code = value.to_bytes(4, 'big')
        if any(c < 32 or c > 126 for c in code):
            raise ValueError('Invalid Audio Unit FourCC')
        codes.append(code)
    if codes[0] not in (b'aufx', b'aumf', b'aumu'):
        raise ValueError('Unsupported Audio Unit role')
    payload = info.get('jucePluginState', info.get('data'))
    if not isinstance(payload, bytes) or not payload:
        raise ValueError('Missing Audio Unit processor state')
    return b':'.join(codes).decode('ascii'), codes, payload


def parse_wrapper(stream: list[Event], index: int) -> Wrapper:
    event = stream[index]
    data = event.payload
    if data[:4] not in (b'\x0c\0\0\0', b'\x08\0\0\0'):
        raise ValueError('Unknown Fruity Wrapper version')
    fields = {}
    cursor = 4
    while cursor < len(data):
        if len(data) - cursor < 12:
            raise ValueError('Truncated wrapper header')
        key, size = struct.unpack_from('<IQ', data, cursor)
        cursor += 12
        if key in fields or size > len(data) - cursor:
            raise ValueError('Duplicate or oversized wrapper field')
        if key == 55:
            path_start = cursor
        fields[key] = data[cursor:cursor+size]
        cursor += size
    if not {50, 54} <= fields.keys() or len(fields[50]) != 16:
        raise ValueError('Incomplete wrapper')
    if data[0] == 12 and 53 not in fields:
        raise ValueError('Missing saved state')
    if data[0] == 8 and set(fields) - {2, 50, 51, 52, 54, 55, 56, 58}:
        raise ValueError('Expected a database identity stub')
    path = fields.get(55, b'').decode('utf-8')
    kind = int.from_bytes(fields[50][:4], 'little')
    if kind not in (9, 10) and 56 not in fields:
        raise ValueError('Missing wrapper vendor')
    keys = fields.keys() & {51, 52, 58}
    if kind in (7, 8) and path.lower().endswith('.vst3') and keys == {52}:
        fmt = 'VST3'
        identity = str(UUID(bytes_le=fields[52])).upper()
        if not UUID(identity).int:
            raise ValueError('Empty VST3 class')
    elif kind in (3, 4) and path.lower().endswith(('.dll', '.vst', '.so')) and keys == {51}:
        if len(fields[51]) != 4 or fields[51] in (bytes(4), b'\xff'*4):
            raise ValueError('Missing VST2 unique ID')
        fmt = 'VST2'
        identity = fields[51][::-1].hex().upper()
    elif kind in (11, 12) and path.lower().endswith('.clap') and keys == {58}:
        fmt = 'CLAP'
        identity = fields[58].decode('utf-8')
    elif (data[0] == 12 and kind in (9, 10) and (not path or path.lower().endswith('.component')) and 58 not in fields
          and fields.get(51, bytes(4)) == bytes(4) and 57 not in fields):
        identity, codes, _ = au_state(fields[53])
        triple = fields.get(52, b'')
        expected = codes[2][::-1] + codes[0][::-1] + codes[1][::-1] + bytes(4)
        if triple != expected or (kind == 10) != (codes[0] == b'aumu'):
            raise ValueError('Audio Unit identity disagrees with the saved preset')
        fmt = 'AU'
        if not path:
            path_start = 4
            path = 'AU:' + identity
    else:
        raise ValueError('Unrecognized wrapper format or identity')
    if not identity or '\0' in path or '\0' in identity:
        raise ValueError('Invalid wrapper identity or path')
    slot = None
    if index + 1 < len(stream) and stream[index+1].tag == 98:
        slot = int.from_bytes(stream[index+1].payload, 'little')
    return Wrapper(index, event, fields, path_start, path, fmt, identity, slot)


def wrappers(stream: list[Event]):
    for i, event in enumerate(stream):
        if event.tag != 213:
            continue
        start = next((j for j in range(i-1, max(-1, i-7), -1) if stream[j].tag == 201), None)
        if start is None or stream[start].payload != 'Fruity Wrapper\0'.encode('utf-16le'):
            continue
        tags = [x.tag for x in stream[start+1:i]]
        if tags not in ([212, 155, 128, 41], [212, 203, 155, 128, 41], [212], [212, 203]):
            continue
        try:
            yield parse_wrapper(stream, i)
        except ValueError:
            # Unrecognized wrappers stay opaque. Their raw events still round-trip.
            continue


def mixer_hints(stream: list[Event], records) -> dict[int, dict]:
    """Require agreement between tag 212, the insert sequence and the trailing slot tag."""
    by_index = {w.event_index: w for w in records}
    hints = {}
    insert = -1
    for i, event in enumerate(stream):
        if event.tag == 236:
            insert += 1
            name = None
            if i and stream[i-1].tag == 204:
                try:
                    name = stream[i-1].payload.decode('utf-16le').rstrip('\0')
                except UnicodeDecodeError:
                    pass
        if i not in by_index or insert < 0:
            continue
        header = next((e.payload for e in stream[i-5:i] if e.tag == 212), b'')
        if len(header) != 52:
            continue
        track, slot = struct.unpack_from('<II', header)
        if track == insert and slot == by_index[i].slot and slot < 10:
            hints[i] = {'insert_index': track, 'insert_name': name, 'slot_number': slot + 1}
    return hints


def waves_product(wrapper: Wrapper) -> dict | None:
    """Read the WaveShell preset header only when its subcomponent agrees with the CID."""
    if (wrapper.format != 'VST3' or 53 not in wrapper.fields or wrapper.fields[56] != b'Waves'
            or not wrapper.fields[54].startswith(b'WaveShell')):
        return None
    state = wrapper.fields[53]
    if len(state) < 120 or state[:20] != struct.pack('<5I', 1, 1, 64, 0, 1):
        return None
    key, size = struct.unpack_from('<IQ', state, 80)
    total, version, count, code, setup, length, marker = struct.unpack_from('>III4s4sI4s', state, 92)
    if (key != 3 or size > len(state) - 92 or total != length + 28 or total > size
            or (version, count, setup, marker) != (3, 1, b'setA', b'XPst') or length > 1024 * 1024
            or UUID(wrapper.identifier).bytes[:7] != b'VST' + code):
        return None
    xml = state[120:120+length]
    if not xml.startswith(b'<PresetChunkXMLTree ') or b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
        return None
    try:
        root = ElementTree.fromstring(xml.decode('utf-8'))
    except (ValueError, ElementTree.ParseError):
        return None
    headers = root.findall('./Preset/PresetHeader')
    if root.get('version') != '3' or len(headers) != 1:
        return None
    header = headers[0]
    values = {}
    for tag in ('PluginName', 'PluginSubComp', 'PluginVersion'):
        nodes = header.findall(tag)
        if len(nodes) != 1 or not nodes[0].text or len(nodes[0].text) > 128:
            return None
        values[tag] = nodes[0].text
    if values['PluginSubComp'].encode('utf-8') != code:
        return None
    return {'name': values['PluginName'], 'subcomponent': values['PluginSubComp'],
            'version': values['PluginVersion']}


def render_stream(stream: list[Event], changes: dict[int, str]) -> bytes:
    known = {w.event_index: w for w in wrappers(stream)}
    if not changes.keys() <= known.keys():
        raise ValueError('Relink requested for an unknown wrapper')
    result = b''.join(e.render(known[i].replace_path(changes[i])) if i in changes else e.render()
                      for i, e in enumerate(stream))
    after = list(events(result))
    if len(after) != len(stream):
        raise ValueError('Event count changed during relink')
    for i, (before, now) in enumerate(zip(stream, after)):
        if i not in changes:
            if before.render() != now.render():
                raise ValueError('Unrelated event changed')
            continue
        parsed = parse_wrapper(after, i)
        original = known[i]
        if (now.tag != before.tag or parsed.path != changes[i]
                or parsed.replace_path(original.path) != before.payload):
            raise ValueError('Non-path data changed inside wrapper')
    return result
