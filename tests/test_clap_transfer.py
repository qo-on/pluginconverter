from hashlib import sha256
import os
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import clap_transfer
import vst3_preset


CID = '00112233-4455-6677-8899-AABBCCDDEEFF'
CLAP_ID = 'com.acme.echo'
ROOT = Path(os.path.abspath(os.sep)) / 'Plugins'
CLAP_PATH = str(ROOT / 'Echo.clap')
JUCE_MAGIC = b'JUCEPrivateData'


def juce_trailer(private=b''):
    return bytes(8) + private + struct.pack('<Q', len(private)) + JUCE_MAGIC


def make_source(component=b'processor-state', controller=b'', *, role='Effects',
                identifier=CID, extra=None, flags=None, state=None, version=12, format='VST3'):
    if state is None:
        state = vst3_preset.state_bytes(component, controller, [1, 2])
    fields = {
        1: bytes(20), 2: b'host-field', 30: bytes(16), 31: bytes(24), 32: bytes(12),
        50: flags if flags is not None else struct.pack('<4I', 12 if role == 'Generators' else 11, 0, 0, 0),
        51: b'\x01\x02\x03\x04',
        52: UUID(identifier).bytes_le,
        53: state,
        54: b'Source Name',
        55: str(ROOT / 'Source.vst3').encode('utf-8'),
        56: b'Source Vendor',
        57: b'\x05\x06\x07\x08',
    }
    if extra:
        fields.update(extra)
    return SimpleNamespace(version=version, format=format, identifier=identifier, role=role, fields=fields)


def make_target(identifier=CLAP_ID, name='Echo', vendor='Acme', role='Effects'):
    return {'format': 'CLAP', 'identifier': identifier, 'name': name, 'vendor': vendor, 'role': role}


class WrapperFieldTests(unittest.TestCase):
    def test_effect_wrapper_keyset_and_values(self):
        source = make_source()
        fields = clap_transfer.clap_wrapper_fields(source, make_target(), CLAP_PATH, b'clap-state')
        self.assertEqual(set(fields), {1, 2, 30, 31, 32, 50, 53, 54, 55, 56, 58})
        self.assertEqual(fields[50], struct.pack('<4I', 11, 0, 0, 0))
        self.assertEqual(fields[53], bytes(4) + b'clap-state')
        self.assertEqual(fields[54], b'Echo')
        self.assertEqual(fields[55], str(Path(CLAP_PATH)).encode('utf-8'))
        self.assertEqual(fields[56], b'Acme')
        self.assertEqual(fields[58], b'com.acme.echo')
        for key in (51, 52, 57):
            self.assertNotIn(key, fields)
        for key in (1, 2, 30, 31, 32):
            self.assertEqual(fields[key], source.fields[key])

    def test_generator_wrapper_kind(self):
        source = make_source(role='Generators', component=b'gen')
        fields = clap_transfer.clap_wrapper_fields(
            source, make_target(role='Generators', name='Synth', vendor='Acme'), CLAP_PATH, b'gen')
        self.assertEqual(fields[50], struct.pack('<4I', 12, 0, 0, 0))
        self.assertEqual(fields[53], bytes(4) + b'gen')

    def test_unknown_source_fields_are_rejected(self):
        for extra in ({59: b'unknown'}, {99: b'host'}):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'Unknown wrapper fields'):
                clap_transfer.clap_wrapper_fields(make_source(extra=extra), make_target(), CLAP_PATH, b'x')

    def test_invalid_source_fields_are_rejected(self):
        cases = (
            make_source(version=11),
            make_source(flags=struct.pack('<4I', 11, 0, 0, 1)),
            make_source(flags=bytes(15)),
            make_source(extra={50: None}),
            make_source(format='CLAP'),
            make_source(extra={52: bytes(16)}),
            make_source(extra={52: b'short'}),
            make_source(state=b''),
        )
        for index, source in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ValueError):
                clap_transfer.clap_wrapper_fields(source, make_target(), CLAP_PATH, b'x')

    def test_invalid_target_and_state_are_rejected(self):
        source = make_source()
        for target in ({}, dict(make_target(), format='AU'), dict(make_target(), identifier=''),
                       dict(make_target(), name=''), dict(make_target(), vendor=''),
                       dict(make_target(), vendor='x\x00y'), dict(make_target(), name='x' * 5000),
                       dict(make_target(), role='Other'), dict(make_target(), role='Generators')):
            with self.subTest(target=target), self.assertRaises(ValueError):
                clap_transfer.clap_wrapper_fields(source, target, CLAP_PATH, b'x')
        for state in (b'', bytearray(b'x'), 'text'):
            with self.subTest(state=state), self.assertRaises(ValueError):
                clap_transfer.clap_wrapper_fields(source, make_target(), CLAP_PATH, state)
        with patch.object(clap_transfer, 'LIMIT', 4), self.assertRaises(ValueError):
            clap_transfer.clap_wrapper_fields(source, make_target(), CLAP_PATH, b'12345')
        for path in (str(ROOT / 'Echo.vst3'), 'Echo.clap', str(ROOT / '..' / 'Echo.clap'),
                     str(ROOT) + '/Echo\x00.clap'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                clap_transfer.clap_wrapper_fields(source, make_target(), path, b'x')

    def test_source_fields_are_not_mutated(self):
        source = make_source()
        before = dict(source.fields)
        clap_transfer.clap_wrapper_fields(source, make_target(), CLAP_PATH, b'x')
        self.assertEqual(source.fields, before)


class StripTrailerTests(unittest.TestCase):
    def test_valid_trailers_are_stripped(self):
        payload = b'processor-state\x00\xff'
        for private in (b'', b'\x01', b'bypass\x00metadata'):
            with self.subTest(private=private):
                full = payload + juce_trailer(private)
                self.assertEqual(clap_transfer.strip_juce_vst3_trailer(full), payload)
        # The last payload byte being zero must not move the cut into the payload.
        payload = b'abc\x00'
        self.assertEqual(clap_transfer.strip_juce_vst3_trailer(payload + juce_trailer()), payload)
        # A trailer with no payload at all is a valid 31-byte trailer.
        self.assertEqual(clap_transfer.strip_juce_vst3_trailer(juce_trailer()), b'')
        self.assertEqual(clap_transfer.strip_juce_vst3_trailer(juce_trailer(b'private')), b'')

    def test_absent_or_unrecognized_trailers_are_unchanged(self):
        payload = b'processor-state'
        vectors = (
            payload,
            b'',
            payload + b'JUCEPrivateData',
            payload + juce_trailer()[:-1] + b'X',
            payload + juce_trailer() + b'extra',
            payload + bytes(8) + struct.pack('<Q', 100) + JUCE_MAGIC,
            payload + b'\x01' + bytes(7) + struct.pack('<Q', 0) + JUCE_MAGIC,
            payload + bytes(8) + struct.pack('<Q', 2) + JUCE_MAGIC,
            payload + bytes(8) + struct.pack('<q', -1) + JUCE_MAGIC,
            payload + juce_trailer()[:20],
        )
        for data in vectors:
            with self.subTest(data=data[-24:]):
                self.assertEqual(clap_transfer.strip_juce_vst3_trailer(data), data)

    def test_non_bytes_are_rejected(self):
        for data in ('text', None, 5, [1, 2]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                clap_transfer.strip_juce_vst3_trailer(data)

    def test_bytearray_and_memoryview_are_accepted(self):
        payload = b'bytes'
        self.assertEqual(clap_transfer.strip_juce_vst3_trailer(bytearray(payload + juce_trailer())), payload)
        self.assertEqual(clap_transfer.strip_juce_vst3_trailer(memoryview(payload + juce_trailer())), payload)


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.readback = Mock()
        patcher = patch.object(clap_transfer, 'clap_readback', self.readback)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exact_readback_is_accepted(self):
        component = b'processor-state'
        source = make_source(component)
        self.readback.side_effect = lambda path, identifier, state, timeout=20: state
        fields, proof = clap_transfer.transfer_vst3_to_clap(source, make_target(), CLAP_PATH)
        self.readback.assert_called_once_with(str(Path(CLAP_PATH)), CLAP_ID, component, timeout=20)
        self.assertEqual(fields[53], bytes(4) + component)
        self.assertEqual(fields[58], CLAP_ID.encode('utf-8'))
        self.assertEqual(proof['verification'], 'installed_clap_state_readback')
        self.assertEqual(proof['processor_sha256'], sha256(component).hexdigest())
        self.assertEqual(proof['clap_state_sha256'], sha256(component).hexdigest())
        self.assertEqual(proof['target_id'], CLAP_ID)
        self.assertEqual(proof['target_format'], 'CLAP')

    def test_juce_trailer_candidate_is_tried_first_then_raw(self):
        component = b'processor-state' + juce_trailer(b'\x01\x02')
        stripped = b'processor-state'
        source = make_source(component)

        def readback(path, identifier, state, timeout=20):
            if state == stripped:
                return b'different state'
            return state

        self.readback.side_effect = readback
        fields, proof = clap_transfer.transfer_vst3_to_clap(source, make_target(), CLAP_PATH)
        self.assertEqual([call.args[2] for call in self.readback.call_args_list], [stripped, component])
        self.assertEqual(fields[53], bytes(4) + component)
        self.assertEqual(proof['clap_state_sha256'], sha256(component).hexdigest())

    def test_readback_error_on_first_candidate_falls_back_to_raw(self):
        component = b'processor-state' + juce_trailer()
        stripped = b'processor-state'
        source = make_source(component)
        calls = []

        def readback(path, identifier, state, timeout=20):
            calls.append(state)
            if state == stripped:
                raise ValueError('Installed CLAP rejected the state')
            return state

        self.readback.side_effect = readback
        fields, proof = clap_transfer.transfer_vst3_to_clap(source, make_target(), CLAP_PATH)
        self.assertEqual(calls, [stripped, component])
        self.assertEqual(fields[53], bytes(4) + component)
        self.assertEqual(proof['verification'], 'installed_clap_state_readback')

    def test_mismatch_raises(self):
        component = b'processor-state'
        source = make_source(component)
        self.readback.return_value = b'other'
        with self.assertRaisesRegex(ValueError, 'did not return the exact state'):
            clap_transfer.transfer_vst3_to_clap(source, make_target(), CLAP_PATH)
        self.assertEqual(self.readback.call_count, 1)

    def test_controller_without_adapter_is_rejected_before_probing(self):
        source = make_source(b'processor-state', b'controller-state')
        with self.assertRaisesRegex(ValueError, 'controller state requires a registered CLAP state adapter'):
            clap_transfer.transfer_vst3_to_clap(source, make_target(), CLAP_PATH)
        self.readback.assert_not_called()

    def test_bad_path_is_rejected_before_probing(self):
        source = make_source()
        for path in (str(ROOT / 'Echo.vst3'), 'Echo.clap', str(ROOT / '..' / 'Echo.clap')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                clap_transfer.transfer_vst3_to_clap(source, make_target(), path)
        self.readback.assert_not_called()

    def test_invalid_target_is_rejected_before_probing(self):
        source = make_source()
        for target in ({}, dict(make_target(), format='AU'), dict(make_target(), identifier=''),
                       dict(make_target(), name=''), dict(make_target(), vendor=''),
                       dict(make_target(), role='Generators')):
            with self.subTest(target=target), self.assertRaises(ValueError):
                clap_transfer.transfer_vst3_to_clap(source, target, CLAP_PATH)
        self.readback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
