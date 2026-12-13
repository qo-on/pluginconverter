"""FLdt event framing and the observed version 12 Fruity Wrapper layout."""

from dataclasses import dataclass
from hashlib import sha256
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

    def metadata(self):
        state = self.fields[53]
        return {
            'event_index': self.event_index, 'event_offset': self.event.offset,
            'slot_index': self.slot, 'wrapper_version': 12,
            'name': self.fields[54].decode('utf-8', 'replace'),
            'vendor': self.fields[56].decode('utf-8', 'replace'),
            'plugin_id': self.identifier,
            'plugin_id_namespace': 'FL VST3 GUID' if self.format == 'VST3' else 'FL CLAP field 58',
            'state_field_bytes': len(state), 'state_field_sha256': sha256(state).hexdigest(),
            'state_marker': 'FFBS' if state[4:8] == b'FFBS' else None,
        }

    def replace_path(self, path: str) -> bytes:
        if self.format != 'VST3' or not path.lower().endswith('.vst3') or '\x00' in path:
            raise ValueError('Only a VST3 path can be relinked')
        raw = path.encode('utf-8')
        data = self.event.payload
        i = self.path_start
        return data[:i-8] + struct.pack('<Q', len(raw)) + raw + data[i+len(self.fields[55]):]


def parse_wrapper(stream: list[Event], index: int) -> Wrapper:
    event = stream[index]
    data = event.payload
    if data[:4] != b'\x0c\0\0\0':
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
    if not {50, 53, 54, 55, 56} <= fields.keys() or len(fields[50]) != 16:
        raise ValueError('Incomplete wrapper')
    path = fields[55].decode('utf-8')
    kind = int.from_bytes(fields[50][:4], 'little')
    if kind == 7 and path.lower().endswith('.vst3') and 52 in fields and 58 not in fields:
        fmt = 'VST3'
        identity = str(UUID(bytes_le=fields[52])).upper()
    elif kind == 11 and path.lower().endswith('.clap') and 58 in fields and 52 not in fields:
        fmt = 'CLAP'
        identity = fields[58].decode('utf-8')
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
        context = stream[max(0, i-6):i]
        if [x.tag for x in context[-5:]] == [201, 212, 155, 128, 41]:
            context = context[-5:]
        elif [x.tag for x in context] != [201, 212, 203, 155, 128, 41]:
            continue
        if context[0].payload != 'Fruity Wrapper\0'.encode('utf-16le'):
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
    if (wrapper.format != 'VST3' or wrapper.fields[56] != b'Waves'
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
