from hashlib import sha256
import os
from pathlib import Path
import plistlib
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import au_probe
import au_transfer
import vst3_preset


CID = '00112233-4455-6677-8899-AABBCCDDEEFF'
AU_ID = 'aufx:ech1:Acme'
GEN_ID = 'aumu:syn1:Acme'
ROOT = Path(os.path.abspath(os.sep)) / 'Plugins'
AU_PATH = str(ROOT / 'Echo.component')
JUCE_MAGIC = b'JUCEPrivateData'


def juce_trailer(private=b''):
    return bytes(8) + private + struct.pack('<Q', len(private)) + JUCE_MAGIC


def au_plist(identifier=AU_ID, *, payload=b'au-state', key='jucePluginState', extra=None):
    type_code, subtype_code, manufacturer_code = identifier.split(':')
    info = {'version': 0,
            'type': int.from_bytes(type_code.encode('ascii'), 'big'),
            'subtype': int.from_bytes(subtype_code.encode('ascii'), 'big'),
            'manufacturer': int.from_bytes(manufacturer_code.encode('ascii'), 'big'),
            key: payload}
    if extra:
        info.update(extra)
    return plistlib.dumps(info, fmt=plistlib.FMT_BINARY)


def make_source(component=b'processor-state', controller=b'', *, role='Effects', extra=None,
                flags=None, state=None, version=12, format='VST3', identifier=CID):
    if state is None:
        state = vst3_preset.state_bytes(component, controller, [7])
    fields = {
        1: bytes(20), 2: b'host-field', 30: bytes(16), 31: bytes(24), 32: bytes(12),
        50: flags if flags is not None else struct.pack('<4I', 12 if role == 'Generators' else 11, 0, 0, 0),
        52: UUID(CID).bytes_le,
        53: state,
        54: b'Source Name',
        55: str(ROOT / 'Source.vst3').encode('utf-8'),
        56: b'Source Vendor',
    }
    if extra:
        fields.update(extra)
    return SimpleNamespace(version=version, format=format, identifier=identifier, role=role,
                           fields=fields)


def make_target(identifier=AU_ID, name='Echo', role='Effects'):
    return {'format': 'AU', 'identifier': identifier, 'name': name, 'role': role,
            'type': identifier[:4]}


class WrapperFieldTests(unittest.TestCase):
    def test_effect_wrapper_keyset_and_values(self):
        source = make_source()
        plist = au_plist()
        fields = au_transfer.au_wrapper_fields(source, make_target(), plist)
        self.assertEqual(set(fields), {1, 2, 30, 31, 32, 50, 52, 53, 54})
        self.assertEqual(fields[50], struct.pack('<4I', 9, 0, 0, 0))
        self.assertEqual(fields[52], struct.pack(
            '<4I', int.from_bytes(b'Acme', 'big'), int.from_bytes(b'aufx', 'big'),
            int.from_bytes(b'ech1', 'big'), 0))
        self.assertEqual(fields[53], struct.pack('<IQ', 0, len(plist)) + plist)
        self.assertEqual(fields[54], b'Echo')
        for key in (51, 55, 56, 57, 58):
            self.assertNotIn(key, fields)
        for key in (1, 2, 30, 31, 32):
            self.assertEqual(fields[key], source.fields[key])

    def test_generator_wrapper_kind_and_codes(self):
        source = make_source(role='Generators')
        plist = au_plist(GEN_ID)
        fields = au_transfer.au_wrapper_fields(
            source, make_target(GEN_ID, name='Synth', role='Generators'), plist)
        self.assertEqual(fields[50], struct.pack('<4I', 10, 0, 0, 0))
        self.assertEqual(fields[52], struct.pack(
            '<4I', int.from_bytes(b'Acme', 'big'), int.from_bytes(b'aumu', 'big'),
            int.from_bytes(b'syn1', 'big'), 0))
        self.assertEqual(fields[53], struct.pack('<IQ', 0, len(plist)) + plist)
        self.assertEqual(fields[54], b'Synth')

    def test_role_mismatch_is_rejected(self):
        source = make_source(role='Effects')
        for target in (make_target(role='Generators'), make_target(GEN_ID, role='Generators'),
                       make_target(role='Other'), dict(make_target(), format='CLAP'),
                       dict(make_target(), identifier=''), dict(make_target(), name=''),
                       dict(make_target(), identifier='not-an-au-id')):
            with self.subTest(target=target), self.assertRaises(ValueError):
                au_transfer.au_wrapper_fields(source, target, au_plist())

    def test_identifier_mismatch_between_plist_and_target(self):
        source = make_source()
        with self.assertRaisesRegex(ValueError, 'does not match the target identifier'):
            au_transfer.au_wrapper_fields(source, make_target(), au_plist('aufx:ech2:Acme'))

    def test_invalid_source_fields_are_rejected(self):
        source = make_source()
        cases = (
            make_source(version=11),
            make_source(format='CLAP'),
            make_source(extra={59: b'unknown'}),
            make_source(flags=struct.pack('<4I', 11, 0, 0, 1)),
            make_source(flags=bytes(15)),
            make_source(extra={50: None}),
            make_source(extra={52: bytes(16)}),
            make_source(extra={52: b'short'}),
            make_source(state=b''),
        )
        for index, source in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ValueError):
                au_transfer.au_wrapper_fields(source, make_target(), au_plist())

    def test_invalid_plist_is_rejected(self):
        source = make_source()
        for plist in (b'', b'not a plist', bytearray(au_plist()), 'text', None):
            with self.subTest(plist=plist), self.assertRaises(ValueError):
                au_transfer.au_wrapper_fields(source, make_target(), plist)
        bad = au_plist(extra={'version': 2})
        with self.assertRaises(ValueError):
            au_transfer.au_wrapper_fields(source, make_target(), bad)
        with patch.object(au_transfer, 'LIMIT', 1024):
            with self.assertRaises(ValueError):
                au_transfer.au_wrapper_fields(source, make_target(), au_plist(payload=b'x' * 2048))


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.round_trip = Mock()
        patcher = patch.object(au_transfer.au_probe, 'round_trip', self.round_trip)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exact_round_trip_is_accepted(self):
        component = b'processor-state'
        source = make_source(component)
        plist = au_plist(payload=component)
        self.round_trip.return_value = plist
        fields, proof = au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.round_trip.assert_called_once_with(str(Path(AU_PATH)), AU_ID, component, timeout=20)
        self.assertEqual(fields[53], struct.pack('<IQ', 0, len(plist)) + plist)
        self.assertEqual(fields[50], struct.pack('<4I', 9, 0, 0, 0))
        self.assertNotIn(58, fields)
        self.assertEqual(proof['verification'], 'installed_au_classinfo_readback')
        self.assertEqual(proof['processor_sha256'], sha256(component).hexdigest())
        self.assertEqual(proof['au_plist_sha256'], sha256(plist).hexdigest())
        self.assertEqual(proof['target_id'], AU_ID)
        self.assertEqual(proof['target_format'], 'AU')

    def test_juce_trailer_is_stripped_before_the_round_trip(self):
        component = b'processor-state' + juce_trailer(b'\x01\x02')
        source = make_source(component)
        plist = au_plist(payload=b'processor-state')
        self.round_trip.return_value = plist
        fields, proof = au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.round_trip.assert_called_once_with(str(Path(AU_PATH)), AU_ID, b'processor-state', timeout=20)
        self.assertEqual(fields[53], struct.pack('<IQ', 0, len(plist)) + plist)
        self.assertEqual(proof['processor_sha256'], sha256(component).hexdigest())

    def test_generator_round_trip_kind(self):
        component = b'gen-state'
        source = make_source(component, role='Generators')
        plist = au_plist(GEN_ID, payload=component)
        self.round_trip.return_value = plist
        fields, proof = au_transfer.transfer_vst3_to_au(
            source, make_target(GEN_ID, name='Synth', role='Generators'), AU_PATH)
        self.assertEqual(fields[50], struct.pack('<4I', 10, 0, 0, 0))
        self.assertEqual(fields[54], b'Synth')
        self.assertEqual(proof['target_id'], GEN_ID)

    def test_payload_mismatch_raises(self):
        source = make_source(b'processor-state')
        self.round_trip.return_value = au_plist(payload=b'other-state')
        with self.assertRaisesRegex(ValueError, 'did not return the exact state'):
            au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.assertEqual(self.round_trip.call_count, 1)

    def test_identifier_mismatch_in_returned_plist_raises(self):
        source = make_source(b'processor-state')
        self.round_trip.return_value = au_plist('aufx:ech2:Acme', payload=b'processor-state')
        with self.assertRaisesRegex(ValueError, 'does not match the target identifier'):
            au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.assertEqual(self.round_trip.call_count, 1)

    def test_invalid_returned_plist_raises(self):
        source = make_source(b'processor-state')
        for plist in (b'', b'not a plist', au_plist(payload=b''), 'text'):
            self.round_trip.return_value = plist
            with self.subTest(plist=plist), self.assertRaises(ValueError):
                au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)

    def test_controller_state_is_rejected_before_the_round_trip(self):
        source = make_source(b'processor-state', b'controller-state')
        with self.assertRaisesRegex(ValueError, 'controller state requires a registered Audio Unit state adapter'):
            au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.round_trip.assert_not_called()

    def test_bad_path_is_rejected_before_the_round_trip(self):
        source = make_source()
        for path in (str(ROOT / 'Echo.vst3'), 'Echo.component', str(ROOT / '..' / 'Echo.component')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                au_transfer.transfer_vst3_to_au(source, make_target(), path)
        self.round_trip.assert_not_called()

    def test_invalid_source_or_target_is_rejected_before_the_round_trip(self):
        for source, target in (
            (make_source(version=11), make_target()),
            (make_source(format='CLAP'), make_target()),
            (make_source(), dict(make_target(), format='CLAP')),
            (make_source(), make_target(role='Generators')),
            (make_source(), dict(make_target(), name='')),
            (make_source(), dict(make_target(), identifier='')),
        ):
            with self.subTest(source=source.format, target=target), self.assertRaises(ValueError):
                au_transfer.transfer_vst3_to_au(source, target, AU_PATH)
        self.round_trip.assert_not_called()

    def test_empty_processor_state_after_stripping_is_rejected(self):
        source = make_source(juce_trailer())
        with self.assertRaisesRegex(ValueError, 'Expected nonempty Audio Unit processor state'):
            au_transfer.transfer_vst3_to_au(source, make_target(), AU_PATH)
        self.round_trip.assert_not_called()


class StripTrailerTests(unittest.TestCase):
    def test_transfer_module_uses_the_probe_trailer_rules(self):
        payload = b'processor-state'
        self.assertEqual(au_transfer.strip_juce_vst3_trailer(payload + juce_trailer(b'x')), payload)
        self.assertEqual(au_transfer.strip_juce_vst3_trailer(payload), payload)
        self.assertEqual(au_transfer.strip_juce_vst3_trailer(payload + b'JUCEPrivateData'), payload + b'JUCEPrivateData')


if __name__ == '__main__':
    unittest.main()
