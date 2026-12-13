"""Preset export for the observed Saturn 2 CLAP state layout."""

import math
import struct
from hashlib import sha256
from uuid import UUID


SATURN_CID = b'8D067533D8A0491DBAA36C064C6ABBFB'


def checked_state(wrapper) -> bytes:
    if (wrapper.format != 'CLAP' or wrapper.identifier != 'com.FabFilter.preset-discovery.Saturn.2'
            or wrapper.fields[56] != b'FabFilter' or wrapper.fields[54] != b'Saturn 2'):
        raise ValueError('Expected the Saturn 2 CLAP wrapper')
    state = wrapper.fields[53]
    if state[:16] != struct.pack('<I4sII', 0, b'FFBS', 1, 951):
        raise ValueError('Unsupported Saturn 2 state header')
    if state[3820:3828] != b'FS2a\x03\0\0\0' or len(state) < 3832:
        raise ValueError('Missing Saturn 2 state trailer')
    name_size = struct.unpack_from('<I', state, 3828)[0]
    trailer = state[3832 + name_size:]
    if trailer != (struct.pack('<iIII4sIII', -1, 1, 0, 1, b'CuSV', 1, 1, 14)
                   + b'_PerTrackIndex\x02\0\0\0-1'):
        raise ValueError('Unknown embedded Saturn metadata, refusing to discard it')
    values = state[16:3820]
    if not all(math.isfinite(v) for v in struct.unpack('<951f', values)):
        raise ValueError('Non-finite Saturn parameter')
    return state


def vst3_sections(wrapper):
    state = checked_state(wrapper)
    # The installed Saturn VST3 adds FFpr and FFed to the two CLAP state sections.
    comp = state[4:3820] + struct.pack('<4sII', b'FFpr', 1, 0)
    cont = state[3820:] + struct.pack('<4sII', b'FFed', 0, 0)
    return comp, cont


def vst3_wrapper_fields(wrapper, target_path):
    """Experimental FL Studio host envelope for the Windows Saturn 2.1.3 layout."""
    comp, cont = vst3_sections(wrapper)
    if not target_path.lower().endswith('.vst3') or '\0' in target_path:
        raise ValueError('Expected a local Saturn 2 VST3 path')
    if wrapper.fields[50] != struct.pack('<4I', 11, 0, 0, 0):
        raise ValueError('Unsupported Saturn wrapper flags')

    def section(key, value):
        return struct.pack('<IQ', key, len(value)) + value

    # IEditController::getParameterInfo returned these two consecutive ranges on Windows.
    ids = (*range(951), *range(0x40000000, 0x40000000 + 137))
    table = struct.pack('<1089I', len(ids), *ids)
    state = (struct.pack('<5I60x', 1, 1, 64, 0, 1) + section(3, comp)
             + section(2, cont) + section(4, table))
    fields = {}
    for key, value in wrapper.fields.items():
        if key == 50:
            value = struct.pack('<4I', 7, 0, 0, 0)
        elif key == 58:
            key, value = 52, UUID(SATURN_CID.decode()).bytes_le
        elif key == 53:
            value = state
        elif key == 54:
            value = b'FabFilter Saturn 2'
        elif key == 55:
            value = target_path.encode('utf-8')
        fields[key] = value
    return fields


def export_vst3(wrapper) -> tuple[bytes, dict]:
    comp, cont = vst3_sections(wrapper)
    start = 48
    directory = start + len(comp) + len(cont)
    header = struct.pack('<4sI32sQ', b'VST3', 1, SATURN_CID, directory)
    chunks = (struct.pack('<4sI', b'List', 2) + struct.pack('<4sQQ', b'Comp', start, len(comp))
              + struct.pack('<4sQQ', b'Cont', start + len(comp), len(cont)))
    preset = header + comp + cont + chunks
    return preset, {'parameter_count': 951, 'parameter_sha256': sha256(comp[12:3816]).hexdigest(),
                    'preset_sha256': sha256(preset).hexdigest(), 'vst3_cid': SATURN_CID.decode(),
                    'scope': 'Saturn 2 VST3 preset only. Project automation is excluded.'}


def export_parameters(wrapper, template: bytes) -> tuple[bytes, dict]:
    state = checked_state(wrapper)
    if (len(template) != 3828 or template[:12] != struct.pack('<4sII', b'FS2a', 4, 951)
            or template[3816:] != struct.pack('<4sII', b'CuSV', 1, 0)):
        raise ValueError('Expected an FS2a v4 factory template with 951 values and an empty CuSV section')
    values = state[16:3820]
    preset = template[:12] + values + template[3816:]
    return preset, {
        'parameter_count': 951, 'parameter_sha256': sha256(values).hexdigest(),
        'changed_from_template': sum(values[i:i+4] != template[12+i:16+i] for i in range(0, len(values), 4)),
        'preset_sha256': sha256(preset).hexdigest(), 'host_validation': 'not_run',
        'scope': 'Experimental parameter export only. Host metadata and automation are excluded.',
    }
