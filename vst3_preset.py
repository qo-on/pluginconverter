"""Export opaque VST3 state from a parsed version 12 Fruity Wrapper."""

import struct
from hashlib import sha256
from uuid import UUID

from flp_events import Wrapper


_STATE_HEADER = struct.pack('<5I60x', 1, 1, 64, 0, 1)
_SECTION = struct.Struct('<IQ')
_PRESET_HEADER = struct.Struct('<4sI32sQ')


def state_bytes(component, controller, parameter_ids):
    def section(key, data):
        return _SECTION.pack(key, len(data)) + data

    count = len(parameter_ids)
    table = struct.pack(f'<{count + 1}I', count, *parameter_ids)
    state = (_STATE_HEADER + section(3, component) + (section(2, controller) if controller else b'')
             + section(4, table))
    if _sections(state) != (component, controller, count):
        raise ValueError('VST3 state did not round-trip')
    return state


def _sections(state: bytes) -> tuple[memoryview, memoryview, int]:
    if not state.startswith(_STATE_HEADER):
        raise ValueError('Unsupported FL VST3 state header')
    data = memoryview(state)
    cursor = len(_STATE_HEADER)
    sections = {}
    while cursor < len(data):
        if len(data) - cursor < _SECTION.size:
            raise ValueError('Truncated FL VST3 section header')
        key, size = _SECTION.unpack_from(data, cursor)
        cursor += _SECTION.size
        if key not in (3, 2, 4) or key in sections:
            raise ValueError(f'Unknown or duplicate FL VST3 section {key}')
        if size > len(data) - cursor:
            raise ValueError(f'FL VST3 section {key} exceeds state bounds')
        sections[key] = data[cursor:cursor + size]
        cursor += size

    if tuple(sections) not in ((3, 4), (3, 2, 4)):
        raise ValueError('Missing or out-of-order FL VST3 sections')
    if not sections[3]:
        raise ValueError('Empty VST3 component state')
    # FL stores its parameter ID table separately from the plug-in state streams.
    table = sections[4]
    count = int.from_bytes(table[:4], 'little')
    if len(table) != 4 + 4 * count:
        raise ValueError('Invalid FL VST3 parameter ID table length')
    return sections[3], sections.get(2, data[:0]), count


def export_vst3(wrapper: Wrapper) -> tuple[bytes, dict]:
    """Return a same-class VST3 preset and a JSON-compatible export receipt."""
    raw_id = wrapper.fields.get(52, b'')
    if wrapper.version != 12 or wrapper.format != 'VST3':
        raise ValueError('Expected a version 12 VST3 wrapper')
    if len(raw_id) != 16 or 51 in wrapper.fields or 58 in wrapper.fields:
        raise ValueError('Expected one VST3 class ID')
    guid = UUID(bytes_le=raw_id)
    if not guid.int or str(guid).upper() != wrapper.identifier:
        raise ValueError('Missing or mismatched VST3 class ID')
    cid = guid.hex.upper()
    state = wrapper.fields.get(53, b'')
    component, controller, count = _sections(state)

    start = _PRESET_HEADER.size
    directory = start + len(component) + len(controller)
    header = _PRESET_HEADER.pack(b'VST3', 1, cid.encode('ascii'), directory)
    entries = [struct.pack('<4sQQ', b'Comp', start, len(component))]
    if controller:
        entries.append(struct.pack('<4sQQ', b'Cont', start + len(component), len(controller)))
    listing = struct.pack('<4sI', b'List', len(entries))
    preset = b''.join((header, component, controller, listing, *entries))
    return preset, {
        'vst3_cid': cid,
        'preset_sha256': sha256(preset).hexdigest(),
        'state_field_sha256': sha256(state).hexdigest(),
        'component_bytes': len(component), 'component_sha256': sha256(component).hexdigest(),
        'controller_bytes': len(controller),
        'controller_sha256': sha256(controller).hexdigest() if controller else None,
        'parameter_count': count,
        'host_validation': 'not_run',
        'scope': 'VST3 state only. FL parameter IDs and project automation are excluded.',
    }
