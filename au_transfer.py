"""Transfer saved VST3 processor state into an Audio Unit wrapper (macOS arm64)."""

from __future__ import annotations

from hashlib import sha256
import struct
from uuid import UUID

import au_probe
import flp_events
import probe_bundle
import vst3_preset


LIMIT = 64 * 1024 * 1024
MAX_TEXT = 4096
_HOST_KEYS = frozenset({1, 2, 30, 31, 32})
_VST3_KNOWN_KEYS = _HOST_KEYS | frozenset({50, 51, 52, 53, 54, 55, 56, 57, 58})
_AU_KEYS = frozenset({50, 52, 53, 54})


def _validate_source(source, target):
    if getattr(source, 'version', None) != 12 or getattr(source, 'format', None) != 'VST3':
        raise ValueError('Expected a version 12 VST3 wrapper')
    if not isinstance(target, dict) or target.get('format') != 'AU':
        raise ValueError('Expected an Audio Unit target')
    role = target.get('role')
    if role not in ('Effects', 'Generators'):
        raise ValueError('Expected an Audio Unit target role')
    identifier = target.get('identifier')
    if not isinstance(identifier, str) or not identifier or '\0' in identifier:
        raise ValueError('Expected an Audio Unit component identifier')
    if len(identifier.encode('utf-8')) > MAX_TEXT:
        raise ValueError('Audio Unit component identifier is too long')
    if au_probe.au_role(identifier) != role:
        raise ValueError('The Audio Unit type does not match the target role')
    name = target.get('name')
    if (not isinstance(name, str) or not name or '\0' in name
            or len(name.encode('utf-8')) > MAX_TEXT):
        raise ValueError('Expected a non-empty Audio Unit target name')
    fields = source.fields
    if set(fields) - _VST3_KNOWN_KEYS:
        raise ValueError('Unknown wrapper fields prevent conversion')
    flags = fields.get(50)
    if not isinstance(flags, bytes) or len(flags) != 16 or flags[4:] != bytes(12):
        raise ValueError('Unsupported VST3 wrapper flags')
    if source.role != role:
        raise ValueError('The VST3 and Audio Unit target roles do not match')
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


def au_wrapper_fields(source, target, plist):
    """Build and validate the FL Audio Unit wrapper fields for a class-info plist."""
    _validate_source(source, target)
    if not isinstance(plist, bytes) or not 0 < len(plist) <= LIMIT:
        raise ValueError('Expected Audio Unit class info bytes of at most 64 MiB')
    framed = struct.pack('<IQ', 0, len(plist)) + plist
    identity, codes, _payload = flp_events.au_state(framed)
    identifier = target['identifier']
    if identity != identifier:
        raise ValueError('Audio Unit class info does not match the target identifier')
    type_code, subtype_code, manufacturer_code = codes
    fields = {key: value for key, value in source.fields.items() if key < 50}
    fields[50] = struct.pack('<4I', 10 if type_code == b'aumu' else 9, 0, 0, 0)
    fields[52] = struct.pack(
        '<4I',
        int.from_bytes(manufacturer_code, 'big'),
        int.from_bytes(type_code, 'big'),
        int.from_bytes(subtype_code, 'big'),
        0,
    )
    fields[53] = framed
    fields[54] = target['name'].encode('utf-8')
    if {key for key in fields if key >= 50} != _AU_KEYS:
        raise ValueError('Unexpected Audio Unit wrapper fields')
    if not {key for key in fields if key < 50} <= _HOST_KEYS:
        raise ValueError('Unexpected Audio Unit host fields')
    if not fields[54]:
        raise ValueError('Invalid Audio Unit plugin name')
    return fields


def transfer_vst3_to_au(source, target, path):
    """Transfer VST3 processor state to an installed AU via ClassInfo readback."""
    _validate_source(source, target)
    path = str(probe_bundle.local_path(path, '.component'))
    identifier = target['identifier']
    component, controller, _count = vst3_preset._sections(source.fields[53])
    component = bytes(component)
    controller = bytes(controller)
    if controller:
        raise ValueError('VST3 controller state requires a registered Audio Unit state adapter')
    candidate = strip_juce_vst3_trailer(component)
    if not candidate or len(candidate) > LIMIT:
        raise ValueError('Expected nonempty Audio Unit processor state of at most 64 MiB')
    plist = au_probe.round_trip(path, identifier, candidate, timeout=20)
    if not isinstance(plist, bytes) or not 0 < len(plist) <= LIMIT:
        raise ValueError('Unexpected Audio Unit class info')
    framed = struct.pack('<IQ', 0, len(plist)) + plist
    identity, _codes, payload = flp_events.au_state(framed)
    if identity != identifier:
        raise ValueError('Audio Unit class info does not match the target identifier')
    if payload != candidate:
        raise ValueError('Installed AU did not return the exact state that was loaded')
    fields = au_wrapper_fields(source, target, plist)
    proof = {
        'verification': 'installed_au_classinfo_readback',
        'processor_sha256': sha256(component).hexdigest(),
        'au_plist_sha256': sha256(plist).hexdigest(),
        'target_id': identifier,
        'target_format': 'AU',
    }
    return fields, proof


def strip_juce_vst3_trailer(data: bytes) -> bytes:
    return au_probe.strip_juce_vst3_trailer(data)