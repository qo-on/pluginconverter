from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import au_probe


ROOT = Path(os.path.abspath(os.sep)) / 'Plugins'
AU_ID = 'aufx:ech1:Acme'
GEN_ID = 'aumu:syn1:Acme'
AU_PATH = str(ROOT / 'Echo.component')
JUCE_MAGIC = b'JUCEPrivateData'


def juce_trailer(private=b''):
    return bytes(8) + private + struct.pack('<Q', len(private)) + JUCE_MAGIC


def plist_info(identifier=AU_ID, *, payload=b'processor-state', key='jucePluginState', version=0):
    type_code, subtype_code, manufacturer_code = identifier.split(':')
    info = {'version': version,
            'type': int.from_bytes(type_code.encode('ascii'), 'big'),
            'subtype': int.from_bytes(subtype_code.encode('ascii'), 'big'),
            'manufacturer': int.from_bytes(manufacturer_code.encode('ascii'), 'big')}
    if key is not None:
        info[key] = payload
    return info


def plist_bytes(info, *, fmt=plistlib.FMT_BINARY):
    return plistlib.dumps(info, fmt=fmt)


def frame(data):
    return struct.pack('<I', len(data)) + data


class PayloadTests(unittest.TestCase):
    def test_juce_plugin_state_is_preferred_over_data(self):
        raw = plist_bytes({**plist_info(), 'data': b'au-parameters'})
        self.assertEqual(au_probe.extract_au_payload(raw), (b'processor-state', 'jucePluginState'))

    def test_data_key_is_used_when_juce_key_is_absent(self):
        raw = plist_bytes(plist_info(key='data', payload=b'au-parameters'))
        self.assertEqual(au_probe.extract_au_payload(raw), (b'au-parameters', 'data'))

    def test_xml_plists_are_accepted(self):
        raw = plist_bytes(plist_info(), fmt=plistlib.FMT_XML)
        self.assertEqual(au_probe.extract_au_payload(raw), (b'processor-state', 'jucePluginState'))

    def test_missing_or_invalid_payload_is_rejected(self):
        cases = (
            plist_bytes(plist_info(key=None)),
            plist_bytes(plist_info(payload=b'')),
            plist_bytes(plist_info(payload='not bytes')),
            plist_bytes(plist_info(key='data', payload=b'')),
            plist_bytes(['not', 'a', 'dict']),
            b'', b'not a plist', b'<?xml version="1.0"?><plist><array/></plist>',
            plist_bytes(plist_info())[:20], 'text', None,
        )
        for raw in cases:
            with self.subTest(raw=str(raw)[:40]), self.assertRaises(ValueError):
                au_probe.extract_au_payload(raw)

    def test_replace_keeps_other_keys_and_replaces_the_payload(self):
        info = {**plist_info(), 'data': b'au-parameters', 'flags': 0}
        original = plist_bytes(info)
        replaced = au_probe.replace_au_payload(original, b'new-state')
        self.assertEqual(au_probe.extract_au_payload(replaced), (b'new-state', 'jucePluginState'))
        parsed = plistlib.loads(replaced)
        self.assertEqual(parsed['data'], b'au-parameters')
        self.assertEqual(parsed['flags'], 0)
        self.assertEqual(parsed['type'], info['type'])
        self.assertEqual(parsed['subtype'], info['subtype'])
        self.assertEqual(parsed['manufacturer'], info['manufacturer'])
        self.assertEqual(parsed['version'], 0)
        self.assertEqual(au_probe.extract_au_payload(original), (b'processor-state', 'jucePluginState'))

    def test_replace_uses_data_key_when_juce_key_is_absent(self):
        raw = plist_bytes(plist_info(key='data', payload=b'au-parameters'))
        replaced = au_probe.replace_au_payload(raw, b'new-state')
        self.assertEqual(au_probe.extract_au_payload(replaced), (b'new-state', 'data'))

    def test_replace_rejects_invalid_payload_or_plist(self):
        raw = plist_bytes(plist_info())
        for candidate in (b'', 'text', None, bytearray(b'x')):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                au_probe.replace_au_payload(raw, candidate)
        with patch.object(au_probe, 'LIMIT', 1024):
            with self.assertRaises(ValueError):
                au_probe.replace_au_payload(raw, b'x' * 2048)
        for bad in (b'', b'not a plist'):
            with self.subTest(bad=bad[:20]), self.assertRaises(ValueError):
                au_probe.replace_au_payload(bad, b'new-state')


class TrailerTests(unittest.TestCase):
    def test_valid_trailers_are_stripped(self):
        payload = b'processor-state\x00\xff'
        for private in (b'', b'\x01', b'bypass\x00metadata'):
            with self.subTest(private=private):
                self.assertEqual(au_probe.strip_juce_vst3_trailer(payload + juce_trailer(private)), payload)
        payload = b'abc\x00'
        self.assertEqual(au_probe.strip_juce_vst3_trailer(payload + juce_trailer()), payload)
        self.assertEqual(au_probe.strip_juce_vst3_trailer(juce_trailer()), b'')

    def test_unrecognized_trailers_are_unchanged(self):
        payload = b'processor-state'
        for data in (
            payload, b'', payload + b'JUCEPrivateData',
            payload + juce_trailer()[:-1] + b'X',
            payload + juce_trailer() + b'extra',
            payload + bytes(8) + struct.pack('<Q', 100) + JUCE_MAGIC,
            payload + b'\x01' + bytes(7) + struct.pack('<Q', 0) + JUCE_MAGIC,
            payload + juce_trailer()[:20],
        ):
            with self.subTest(data=data[-24:]):
                self.assertEqual(au_probe.strip_juce_vst3_trailer(data), data)

    def test_non_bytes_are_rejected(self):
        for data in ('text', None, 5):
            with self.subTest(data=data), self.assertRaises(ValueError):
                au_probe.strip_juce_vst3_trailer(data)


class ComponentCodeTests(unittest.TestCase):
    def test_au_component_codes(self):
        self.assertEqual(au_probe.au_component_codes(AU_ID), (b'aufx', b'ech1', b'Acme'))
        self.assertEqual(au_probe.au_component_codes(GEN_ID), (b'aumu', b'syn1', b'Acme'))
        self.assertEqual(au_probe.au_component_codes('aumf:inst:Acme'), (b'aumf', b'inst', b'Acme'))

    def test_invalid_component_codes(self):
        for identifier in (None, b'aufx:ech1:Acme', '', 'aufx:ech1', 'aufx:ech1:Acme:extra',
                           'aufx:ech:Acme', 'aufx:ech12:Acme', 'aaux:ech1:Acme',
                           'aufx:ec\x01h:Acme', 'aufx:éch:Acme', 'aufx:ech1:Acme\x00'):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                au_probe.au_component_codes(identifier)

    def test_role_and_kind(self):
        for identifier, role, kind in ((AU_ID, 'Effects', 9), ('aumf:inst:Acme', 'Effects', 9),
                                       (GEN_ID, 'Generators', 10)):
            with self.subTest(identifier=identifier):
                self.assertEqual(au_probe.au_role(identifier), role)
                self.assertEqual(au_probe.au_kind(identifier), kind)
        with self.assertRaises(ValueError):
            au_probe.au_role('aaux:ech1:Acme')
        with self.assertRaises(ValueError):
            au_probe.au_kind('not an au id')


class ValidateClassInfoTests(unittest.TestCase):
    def test_valid_class_info_returns_identity_and_payload(self):
        raw = plist_bytes({**plist_info(), 'data': b'au-parameters'})
        result = au_probe.validate_au_class_info(raw, AU_ID)
        self.assertEqual(result['identifier'], AU_ID)
        self.assertEqual(result['codes'], (b'aufx', b'ech1', b'Acme'))
        self.assertEqual(result['payload'], b'processor-state')
        self.assertEqual(result['key'], 'jucePluginState')

    def test_data_key_and_missing_identifier_argument(self):
        raw = plist_bytes(plist_info(key='data', payload=b'au-parameters'))
        result = au_probe.validate_au_class_info(raw)
        self.assertEqual(result['identifier'], AU_ID)
        self.assertEqual(result['key'], 'data')
        self.assertEqual(result['payload'], b'au-parameters')

    def test_identifier_mismatch_is_rejected(self):
        raw = plist_bytes(plist_info())
        for identifier in ('aufx:ech2:Acme', 'aumu:ech1:Acme', 'not-an-id'):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                au_probe.validate_au_class_info(raw, identifier)

    def test_unsupported_class_info_is_rejected(self):
        base = plist_info()
        cases = (
            {**base, 'version': 2},
            {key: value for key, value in base.items() if key != 'version'},
            {**base, 'part': 1},
            {**base, 'bypass': True},
            {**base, 'file-references': {'x': b'1'}},
            {**base, 'type': 0},
            {**base, 'type': -1},
            {**base, 'type': 2 ** 32},
            {**base, 'type': True},
            {**base, 'subtype': 'ech1'},
            {**base, 'manufacturer': None},
            {**base, 'manufacturer': 0x00000001},
            {**base, 'type': int.from_bytes(b'aaux', 'big')},
            {**base, 'jucePluginState': b''},
            {**base, 'jucePluginState': 'text'},
            {key: value for key, value in base.items() if key != 'jucePluginState'},
        )
        for info in cases:
            with self.subTest(info=info), self.assertRaises(ValueError):
                au_probe.validate_au_class_info(plist_bytes(info), AU_ID)


class CapabilityTests(unittest.TestCase):
    def test_capability_requires_darwin_arm64(self):
        cases = ((('darwin', 'arm64'), True), (('darwin', 'x86_64'), False),
                 (('win32', 'arm64'), False), (('win32', 'AMD64'), False),
                 (('linux', 'arm64'), False))
        for (platform, machine), expected in cases:
            with self.subTest(platform=platform, machine=machine), \
                    patch.object(au_probe.sys, 'platform', platform), \
                    patch.object(au_probe._platform, 'machine', return_value=machine):
                self.assertIs(au_probe.capability(), expected)


class FrameworkPrototypeTests(unittest.TestCase):
    def test_framework_loader_does_not_release_borrowed_component_handles(self):
        class Function:
            def __init__(self, name):
                self.name = name
                self.restype = None
                self.argtypes = None

        class Library:
            def __init__(self):
                self.lookups = []

            def __getattr__(self, name):
                self.lookups.append(name)
                function = Function(name)
                setattr(self, name, function)
                return function

        cf = Library()
        toolbox = Library()
        with patch.object(au_probe.C, 'CDLL', side_effect=(cf, toolbox)):
            result = au_probe._frameworks()
        self.assertEqual(result, (cf, toolbox))
        self.assertNotIn('AudioComponentRelease', toolbox.lookups)
        self.assertEqual(toolbox.AudioComponentFindNext.argtypes,
                         [au_probe.c_void_p, au_probe.POINTER(au_probe.AudioComponentDescription)])



def request_frames(path=AU_PATH, identifier=AU_ID, state=b'candidate-state'):
    return (frame(json.dumps({'path': path, 'identifier': identifier,
                              'state_len': len(state)}).encode('utf-8')) + frame(state))


class WorkerTests(unittest.TestCase):
    def run_worker(self, request, transfer):
        stdin, stdout, stderr = BytesIO(request), BytesIO(), StringIO()
        with patch.object(au_probe, 'transfer_class_info', transfer):
            status = au_probe.au_worker(stdin=stdin, stdout=stdout, stderr=stderr)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_success_response_frames_report_and_plist(self):
        plist = plist_bytes(plist_info())
        info = {'template_key': 'jucePluginState', 'template_len': 10, 'payload_len': len(plist),
                'exact_match': True}
        transfer = Mock(return_value=(plist, info))
        status, output, stderr = self.run_worker(request_frames(), transfer)
        self.assertEqual((status, stderr), (0, ''))
        transfer.assert_called_once_with(AU_PATH, AU_ID, b'candidate-state')
        stdout = BytesIO(output)
        report = json.loads(au_probe._read_frame(stdout).decode('utf-8'))
        self.assertEqual(au_probe._read_frame(stdout), plist)
        self.assertEqual(stdout.read(), b'')
        self.assertIs(report['ok'], True)
        self.assertIs(report['exact_match'], True)
        self.assertEqual(report['identifier'], AU_ID)
        self.assertEqual(report['template_key'], 'jucePluginState')
        self.assertIsNone(report['error'])

    def test_transfer_error_returns_framed_error_without_crashing(self):
        transfer = Mock(side_effect=ValueError('AU rejected the state'))
        status, output, stderr = self.run_worker(request_frames(), transfer)
        self.assertEqual((status, stderr), (0, ''))
        stdout = BytesIO(output)
        report = json.loads(au_probe._read_frame(stdout).decode('utf-8'))
        self.assertEqual(stdout.read(), b'')
        self.assertIs(report['ok'], False)
        self.assertEqual(report['error'], 'AU rejected the state')
        self.assertIs(report['exact_match'], False)

    def test_bad_requests_exit_2_before_transfer(self):
        header = frame(json.dumps({'path': AU_PATH, 'identifier': AU_ID,
                                   'state_len': len(b'candidate-state')}).encode('utf-8'))
        requests = (
            b'', b'\x01\x00', frame(b'not json'), frame(b'[]'),
            frame(json.dumps({'path': AU_PATH, 'identifier': AU_ID}).encode('utf-8')),
            frame(json.dumps({'path': AU_PATH, 'identifier': '', 'state_len': 4}).encode('utf-8')),
            frame(json.dumps({'path': AU_PATH, 'identifier': AU_ID, 'state_len': 0}).encode('utf-8')),
            frame(json.dumps({'path': AU_PATH, 'identifier': AU_ID, 'state_len': True}).encode('utf-8')),
            frame(json.dumps({'path': AU_PATH, 'identifier': AU_ID,
                              'state_len': au_probe.LIMIT + 1}).encode('utf-8')),
            header + frame(b'short'), header + struct.pack('<I', au_probe.LIMIT + 1),
        )
        for request in requests:
            transfer = Mock()
            with self.subTest(request=request[:60]):
                status, output, stderr = self.run_worker(request, transfer)
                self.assertEqual((status, output), (2, b''))
                self.assertTrue(stderr)
                transfer.assert_not_called()


class RoundTripWorkerTests(unittest.TestCase):
    """Run au_worker in a real child process (no native AU is loaded)."""

    def setUp(self):
        self.base = Path(__file__).resolve().parent / f'.au-worker-test-{os.getpid()}-{uuid4().hex[:8]}'
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.workspaces = []

        def create(prefix):
            path = self.base / f'{prefix}{len(self.workspaces)}'
            path.mkdir()
            self.workspaces.append(path)
            return str(path)

        for target, value in ((au_probe, '_create_workspace'),):
            patcher = patch.object(target, value, side_effect=create)
            patcher.start()
            self.addCleanup(patcher.stop)
        capability = patch.object(au_probe, 'capability', return_value=True)
        capability.start()
        self.addCleanup(capability.stop)

    def use_command(self, script):
        command = [sys.executable, '-E', '-B', '-S', '-c', script]
        patcher = patch.object(au_probe, '_worker_command', return_value=command)
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_worker_script(self):
        repo = str(Path(au_probe.__file__).resolve().parent)
        self.use_command(
            f'import sys; sys.path.insert(0, {repo!r}); import au_probe; '
            'au_probe.capability = lambda: True; sys.exit(au_probe.au_worker())')

    def test_worker_frames_an_error_response_and_exits(self):
        self.use_worker_script()
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, 'Expected an installed local Audio Unit component'):
            au_probe.round_trip(str(ROOT / 'Missing.component'), AU_ID, b'candidate-state', timeout=15)
        self.assertLess(time.monotonic() - started, 12)
        self.assertFalse(self.workspaces[-1].exists())

    def test_worker_times_out_and_is_killed(self):
        self.use_command('import time; time.sleep(30)')
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, 'timed out'):
            au_probe.round_trip(str(ROOT / 'Missing.component'), AU_ID, b'candidate-state', timeout=0.5)
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(self.workspaces[-1].exists())

    def test_worker_rejection_and_framing_errors_become_value_errors(self):
        self.use_command(
            'import sys; sys.path.insert(0, %r); import au_probe; '
            'au_probe.capability = lambda: True; '
            'au_probe.transfer_class_info = lambda *a: (_ for _ in ()).throw(ValueError("nope")); '
            'sys.exit(au_probe.au_worker())' % str(Path(au_probe.__file__).resolve().parent))
        with self.assertRaisesRegex(ValueError, 'nope'):
            au_probe.round_trip(str(ROOT / 'Missing.component'), AU_ID, b'candidate-state', timeout=15)

    def test_round_trip_rejects_response_metadata_or_identity_mismatches(self):
        candidate = b'candidate-state'
        plist = plist_bytes(plist_info(payload=candidate))
        base = {
            'ok': True, 'identifier': AU_ID, 'template_key': 'jucePluginState',
            'template_len': len(candidate), 'payload_len': len(candidate),
            'exact_match': True, 'error': None,
        }

        def run_response(command, *, stdin, stdout, env, cwd, timeout):
            au_probe._write_frame(stdout, json.dumps(report).encode('utf-8'))
            au_probe._write_frame(stdout, response_plist)
            return 0

        cases = (
            ({**base, 'identifier': 'aufx:other:Acme'}, plist),
            ({**base, 'template_key': 'wrong'}, plist),
            ({**base, 'payload_len': len(candidate) + 1}, plist),
            (base, plist_bytes(plist_info('aufx:other:Acme', payload=candidate))),
        )
        for report, response_plist in cases:
            with self.subTest(report=report, response_plist=response_plist), \
                    patch.object(au_probe, '_run_worker', side_effect=run_response), \
                    self.assertRaisesRegex(ValueError, 'Unexpected AU response|exact state'):
                au_probe.round_trip(str(ROOT / 'Missing.component'), AU_ID, candidate, timeout=15)


if __name__ == '__main__':
    unittest.main()
