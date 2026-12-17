"""Transfer saved VST3 processor state into an installed CLAP wrapper."""

from __future__ import annotations

from hashlib import sha256
import struct
from uuid import UUID

from clap_probe import clap_readback
import probe_bundle
import vst3_preset


LIMIT = 64 * 1024 * 1024
MAX_TEXT = 4096
_JUCE_MAGIC = b'JUCEPrivateData'
_FFPR_TRAILER = struct.pack('<4sII', b'FFpr', 1, 0)
_FFED_TRAILER = struct.pack('<4sII', b'FFed', 0, 0)
_HOST_KEYS = frozenset({1, 2, 30, 31, 32})
_VST3_KNOWN_KEYS = _HOST_KEYS | frozenset({50, 51, 52, 53, 54, 55, 56, 57, 58})
_CLAP_KEYS = frozenset({50, 53, 54, 55, 56, 58})
SATURN_CLAP_ID = 'com.FabFilter.preset-discovery.Saturn.2'
PRO_Q_CLAP_ID = 'com.FabFilter.Pro-Q.4'


def strip_juce_vst3_trailer(data: bytes) -> bytes:
    """Remove the JUCE 8 VST3 private trailer when its structure validates.

    The trailer is 8 zero bytes, private data of ``size`` bytes, an int64
    little-endian ``size`` and the 15-byte ``JUCEPrivateData`` magic. Private
    data may be empty or hold bypass or other wrapper metadata. Anything that
    does not validate (including other JUCE wrapper layouts) is returned
    unchanged so callers decide by round-trip equality and fail closed.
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


def _saturn_wrapper(state):
    from types import SimpleNamespace
    import saturn_preset
    wrapper = SimpleNamespace(format='CLAP', identifier=SATURN_CLAP_ID,
                              fields={53: state, 54: b'Saturn 2', 56: b'FabFilter'})
    saturn_preset.checked_state(wrapper)


def _saturn_candidates(component, controller):
    if not component.endswith(_FFPR_TRAILER) or not controller.endswith(_FFED_TRAILER):
        raise ValueError('Unsupported Saturn 2 VST3 state layout')
    state = bytes(4) + component[:-len(_FFPR_TRAILER)] + controller[:-len(_FFED_TRAILER)]
    _saturn_wrapper(state)
    return [state[4:]]


def _saturn_canonical(state):
    if not isinstance(state, bytes):
        raise ValueError('Expected Saturn 2 CLAP state bytes')
    _saturn_wrapper(bytes(4) + state)
    return state


def _pro_q_check(state):
    from math import isfinite
    if not isinstance(state, bytes) or not state.startswith(struct.pack('<4sII', b'FFBS', 1, 600)):
        raise ValueError('Unsupported Pro-Q 4 state header')
    if len(state) < 12 + 4 * 600:
        raise ValueError('Truncated Pro-Q 4 state')
    if not all(isfinite(value) for value in struct.unpack_from('<600f', state, 12)):
        raise ValueError('Non-finite Pro-Q 4 parameter')
    from preset_transfer import _check_pro_q_controller, _streams
    component, controller = _streams(state)
    if component[:-len(_FFPR_TRAILER)] + controller[:-len(_FFED_TRAILER)] != state:
        raise ValueError('Pro-Q 4 state sections did not split cleanly')
    _check_pro_q_controller(controller[:-len(_FFED_TRAILER)])


def _pro_q_candidates(component, controller):
    if not component.endswith(_FFPR_TRAILER) or not controller.endswith(_FFED_TRAILER):
        raise ValueError('Unsupported Pro-Q 4 VST3 state layout')
    state = component[:-len(_FFPR_TRAILER)] + controller[:-len(_FFED_TRAILER)]
    _pro_q_check(state)
    return [state]


def _pro_q_canonical(state):
    _pro_q_check(state)
    return state


def _verify(candidates):
    def verify(component, controller):
        try:
            candidates(component, controller)
        except (ValueError, struct.error, ImportError):
            return False
        return True
    return verify


STATE_ADAPTERS = {
    ('VST3', 'CLAP', SATURN_CLAP_ID): {
        'candidates': _saturn_candidates,
        'canonical': _saturn_canonical,
        'verify_source': _verify(_saturn_candidates),
        'description': 'Inverse of the Saturn 2 CLAP to VST3 FFpr/FFed section adapter',
    },
    ('VST3', 'CLAP', PRO_Q_CLAP_ID): {
        'candidates': _pro_q_candidates,
        'canonical': _pro_q_canonical,
        'verify_source': _verify(_pro_q_candidates),
        'description': 'Inverse of the Pro-Q 4 CLAP to VST3 FFpr/FFed section adapter',
    },
}


def _source_fields(source, target):
    if getattr(source, 'version', None) != 12 or getattr(source, 'format', None) != 'VST3':
        raise ValueError('Expected a version 12 VST3 wrapper')
    if not isinstance(target, dict) or target.get('format') != 'CLAP':
        raise ValueError('Expected a CLAP target')
    role = target.get('role')
    if role not in ('Effects', 'Generators'):
        raise ValueError('Expected a CLAP target role')
    fields = source.fields
    if set(fields) - _VST3_KNOWN_KEYS:
        raise ValueError('Unknown wrapper fields prevent conversion')
    flags = fields.get(50)
    if not isinstance(flags, bytes) or len(flags) != 16 or flags[4:] != bytes(12):
        raise ValueError('Unsupported VST3 wrapper flags')
    if source.role != role:
        raise ValueError('The VST3 and CLAP target roles do not match')
    raw_id = fields.get(52)
    if not isinstance(raw_id, bytes) or len(raw_id) != 16:
        raise ValueError('Missing or mismatched VST3 class ID')
    try:
        guid = UUID(bytes_le=raw_id)
    except ValueError as exc:
        raise ValueError('Missing or mismatched VST3 class ID') from exc
    if not guid.int or str(guid).upper() != source.identifier:
        raise ValueError('Missing or mismatched VST3 class ID')
    if not isinstance(fields.get(53), bytes) or not fields[53]:
        raise ValueError('Missing saved VST3 state')
    return fields


def _target_text(target, key):
    value = target.get(key)
    if not isinstance(value, str) or not value or '\0' in value:
        raise ValueError(f'Expected a non-empty CLAP target {key}')
    if len(value.encode('utf-8')) > MAX_TEXT:
        raise ValueError(f'CLAP target {key} is too long')
    return value


def clap_wrapper_fields(source, target, path, state):
    """Build and validate the FL CLAP wrapper fields for a verified state."""
    _source_fields(source, target)
    path = str(probe_bundle.local_path(path, '.clap'))
    if not isinstance(state, bytes) or not 0 < len(state) <= LIMIT:
        raise ValueError('Expected nonempty CLAP state of at most 64 MiB')
    identifier = _target_text(target, 'identifier')
    name = _target_text(target, 'name')
    vendor = _target_text(target, 'vendor')
    fields = {key: value for key, value in source.fields.items() if key < 50}
    fields[50] = struct.pack('<4I', 12 if target['role'] == 'Generators' else 11, 0, 0, 0)
    fields[53] = bytes(4) + state
    fields[54] = name.encode('utf-8')
    fields[55] = path.encode('utf-8')
    fields[56] = vendor.encode('utf-8')
    fields[58] = identifier.encode('utf-8')
    if {key for key in fields if key >= 50} != _CLAP_KEYS:
        raise ValueError('Unexpected CLAP wrapper fields')
    if not {key for key in fields if key < 50} <= _HOST_KEYS:
        raise ValueError('Unexpected CLAP host fields')
    if not fields[54] or not fields[56]:
        raise ValueError('Invalid CLAP plugin name or vendor')
    if not fields[55].lower().endswith(b'.clap'):
        raise ValueError('Expected a local .clap path')
    return fields


def _state_sections(source):
    component, controller, _count = vst3_preset._sections(source.fields[53])
    component = bytes(component)
    controller = bytes(controller)
    if component.startswith(b'VST3'):
        from preset_transfer import parse_vst3_preset
        preset = parse_vst3_preset(component, source.identifier)
        component, controller = preset['component'], preset['controller']
    return component, controller


def transfer_vst3_to_clap(source, target, path):
    """Load VST3 processor state into an installed CLAP and return wrapper fields and proof."""
    _source_fields(source, target)
    path = str(probe_bundle.local_path(path, '.clap'))
    identifier = _target_text(target, 'identifier')
    _target_text(target, 'name')
    _target_text(target, 'vendor')
    component, controller = _state_sections(source)
    adapter = STATE_ADAPTERS.get(('VST3', 'CLAP', identifier))
    if controller and adapter is None:
        raise ValueError('VST3 controller state requires a registered CLAP state adapter')

    candidates = []

    def add(candidate, from_adapter=False):
        if not isinstance(candidate, bytes) or len(candidate) > LIMIT:
            raise ValueError('Unsupported CLAP state candidate')
        if not candidate:
            return
        if all(candidate != existing for existing, _ in candidates):
            candidates.append((candidate, from_adapter))

    stripped = strip_juce_vst3_trailer(component)
    if stripped != component:
        add(stripped)
    add(component)
    if adapter is not None:
        for candidate in adapter['candidates'](component, controller):
            add(candidate, True)
    if not candidates:
        raise ValueError('No CLAP state candidate is available for this VST3 state')

    failures = []
    accepted = None
    for candidate, from_adapter in candidates:
        try:
            saved = clap_readback(path, identifier, candidate, timeout=20)
        except ValueError as exc:
            failures.append(str(exc))
            continue
        if saved == candidate:
            accepted = candidate
            break
        if from_adapter:
            try:
                if adapter['canonical'](saved) == adapter['canonical'](candidate):
                    accepted = candidate
                    break
            except (ValueError, struct.error):
                pass
        failures.append('Installed CLAP did not return the exact state that was loaded')
    if accepted is None:
        raise ValueError(failures[-1] if failures else 'Installed CLAP did not return the exact state that was loaded')

    fields = clap_wrapper_fields(source, target, path, accepted)
    proof = {
        'verification': 'installed_clap_state_readback',
        'processor_sha256': sha256(component).hexdigest(),
        'clap_state_sha256': sha256(accepted).hexdigest(),
        'target_id': identifier,
        'target_format': 'CLAP',
    }
    return fields, proof
