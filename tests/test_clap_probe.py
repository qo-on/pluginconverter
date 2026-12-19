from io import BytesIO, StringIO
import ctypes as C
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import clap_probe


ROOT = Path(os.path.abspath(os.sep)) / 'Plugins'
PATH = str(ROOT / 'Echo.clap')
STATE = b'\x00\x01echo state\xff'


def frame(data):
    return struct.pack('<I', len(data)) + data


def request_frames(path=PATH, plugin_id='com.acme.echo', state=STATE):
    return frame(json.dumps({'path': path, 'plugin_id': plugin_id,
                             'state_len': len(state)}).encode('utf-8')) + frame(state)


def info(state_in, state_out):
    return {'plugin_id': 'com.acme.echo', 'name': 'Echo', 'vendor': 'Acme', 'version': '1.0',
            'entry_version': '1.2.0', 'state_in_len': state_in, 'state_out_len': state_out}


class StructABITests(unittest.TestCase):
    @unittest.skipUnless(C.sizeof(C.c_void_p) == 8, 'CLAP LP64 layout check')
    def test_struct_sizes_match_the_module_definitions(self):
        expected = {
            'clap_version_t': 12,
            'clap_plugin_entry_t': 40,
            'clap_plugin_descriptor_t': 88,
            # descriptor pointer + plugin_data + 10 callbacks from clap/plugin.h.
            'clap_plugin_t': 96,
            'clap_host_t': 88,
            'clap_plugin_factory_t': 24,
            'clap_plugin_state_t': 16,
            'clap_istream_t': 16,
            'clap_ostream_t': 16,
        }
        for name, size in expected.items():
            with self.subTest(struct=name):
                self.assertEqual(C.sizeof(getattr(clap_probe, name)), size)

    @unittest.skipUnless(C.sizeof(C.c_void_p) == 8, 'CLAP LP64 layout check')
    def test_callback_offsets_follow_the_clap_abi(self):
        expected = {
            'clap_plugin_entry_t': {'clap_version': 0, 'init': 16, 'deinit': 24, 'get_factory': 32},
            'clap_plugin_descriptor_t': {'clap_version': 0, 'id': 16, 'name': 24, 'vendor': 32,
                                         'url': 40, 'manual_url': 48, 'support_url': 56,
                                         'version': 64, 'description': 72, 'features': 80},
            # clap_plugin_t is defined publicly with desc before plugin_data.
            'clap_plugin_t': {'desc': 0, 'plugin_data': 8, 'init': 16, 'destroy': 24,
                              'activate': 32, 'deactivate': 40, 'start_processing': 48,
                              'stop_processing': 56, 'reset': 64, 'process': 72,
                              'get_extension': 80, 'on_main_thread': 88},
            'clap_host_t': {'clap_version': 0, 'host_data': 16, 'name': 24, 'vendor': 32,
                            'url': 40, 'version': 48, 'get_extension': 56,
                            'request_restart': 64, 'request_process': 72,
                            'request_callback': 80},
            'clap_plugin_factory_t': {'get_plugin_count': 0, 'get_plugin_descriptor': 8,
                                      'create_plugin': 16},
            'clap_plugin_state_t': {'save': 0, 'load': 8},
            'clap_istream_t': {'ctx': 0, 'read': 8},
            'clap_ostream_t': {'ctx': 0, 'write': 8},
        }
        for struct_name, fields in expected.items():
            struct_type = getattr(clap_probe, struct_name)
            for field, offset in fields.items():
                with self.subTest(struct=struct_name, field=field):
                    self.assertEqual(getattr(struct_type, field).offset, offset)

    def test_version_text_and_capability(self):
        version = clap_probe.clap_version_t(1, 2, 3)
        self.assertEqual(clap_probe.version_text(version), '1.2.3')
        cases = ((('win32', 'AMD64'), True), (('win32', 'x86_64'), True),
                 (('win32', 'ARM64'), False), (('darwin', 'arm64'), True),
                 (('darwin', 'x86_64'), False), (('linux', 'x86_64'), False))
        for (platform, machine), expected in cases:
            with self.subTest(platform=platform, machine=machine), \
                    patch.object(clap_probe.sys, 'platform', platform), \
                    patch.object(clap_probe._platform, 'machine', return_value=machine):
                self.assertIs(clap_probe.capability(), expected)


class FrameTests(unittest.TestCase):
    def test_frame_round_trip(self):
        stream = BytesIO()
        payloads = [b'', b'a', b'state' * 100]
        for payload in payloads:
            clap_probe._write_frame(stream, payload)
        self.assertEqual(stream.getvalue(), b''.join(frame(payload) for payload in payloads))
        stream.seek(0)
        for payload in payloads:
            self.assertEqual(clap_probe._read_frame(stream), payload)
        self.assertEqual(stream.read(), b'')

    def test_frame_limits_and_truncation(self):
        stream = BytesIO()
        for data in ('text', None, memoryview(b'x')):
            with self.subTest(data=data), self.assertRaises(ValueError):
                clap_probe._write_frame(stream, data)
        with self.assertRaises(ValueError):
            clap_probe._write_frame(BytesIO(), b'12345', limit=4)
        self.assertEqual(stream.getvalue(), b'')
        for raw, limit in ((b'', 4), (b'\x01\x00', 4), (struct.pack('<I', 5) + b'1234', 4),
                           (struct.pack('<I', 4) + b'123', 4),
                           (struct.pack('<I', 5) + b'12345', 4)):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                clap_probe._read_frame(BytesIO(raw), limit=limit)

    def test_state_diff(self):
        self.assertIsNone(clap_probe._state_diff(b'abc', b'abc'))
        diff = clap_probe._state_diff(b'abc', b'abd')
        self.assertIn('byte 2', diff)
        self.assertIn('3 bytes', diff)


class ReadbackValidationTests(unittest.TestCase):
    def check_invalid(self, *args, capability=True, **kwargs):
        with patch.object(clap_probe, 'capability', return_value=capability), \
                patch.object(clap_probe, '_worker_command', side_effect=AssertionError('launched')):
            with self.assertRaises(ValueError) as caught:
                clap_probe.clap_readback(*args, **kwargs)
        return caught.exception

    def test_capability_false_reports_platform_message(self):
        error = self.check_invalid(PATH, 'com.acme.echo', STATE, capability=False)
        self.assertIn('requires Windows x64 or macOS arm64', str(error))

    def test_bad_paths_are_rejected(self):
        for path in ('Plugins/Echo.clap', str(ROOT / 'Echo.vst3'), str(ROOT / '..' / 'Echo.clap'),
                     '\\\\server\\share\\Echo.clap', str(ROOT) + '/Echo\x00.clap', b'C:/Echo.clap'):
            with self.subTest(path=path):
                self.check_invalid(path, 'com.acme.echo', STATE)

    def test_bad_identifier_state_and_timeout_are_rejected(self):
        for identifier in ('', None, 'x\0y', 'a' * (clap_probe.MAX_STRING + 1)):
            with self.subTest(identifier=identifier):
                self.check_invalid(PATH, identifier, STATE)
        with patch.object(clap_probe, 'LIMIT', 4):
            for state in (b'', bytearray(b'x'), b'x' * 5, 'text', None):
                with self.subTest(state=state):
                    self.check_invalid(PATH, 'com.acme.echo', state)
        for timeout in (0, -1, 601, True, '10', None):
            with self.subTest(timeout=timeout):
                self.check_invalid(PATH, 'com.acme.echo', STATE, timeout=timeout)

    def test_workspace_failure_is_a_value_error(self):
        with patch.object(clap_probe, 'capability', return_value=True), \
                patch.object(clap_probe, '_create_workspace', side_effect=PermissionError('denied')), \
                patch.object(clap_probe, '_run_worker') as run:
            with self.assertRaisesRegex(ValueError, 'worker workspace error'):
                clap_probe.clap_readback(PATH, 'com.acme.echo', STATE)
        run.assert_not_called()


class WorkerTests(unittest.TestCase):
    def run_worker(self, request, probe):
        stdin, stdout, stderr = BytesIO(request), BytesIO(), StringIO()
        with patch.object(clap_probe, 'probe', probe):
            status = clap_probe.clap_worker(stdin=stdin, stdout=stdout, stderr=stderr)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_success_response_frames_state(self):
        saved = b'normalized state'
        probe = Mock(return_value=(saved, info(len(STATE), len(saved))))
        status, output, stderr = self.run_worker(request_frames(), probe)
        self.assertEqual((status, stderr), (0, ''))
        probe.assert_called_once_with(PATH, 'com.acme.echo', STATE)
        stdout = BytesIO(output)
        report = json.loads(clap_probe._read_frame(stdout).decode('utf-8'))
        self.assertEqual(clap_probe._read_frame(stdout), saved)
        self.assertEqual(stdout.read(), b'')
        self.assertEqual(report['ok'], True)
        self.assertEqual(report['exact_match'], False)
        self.assertIsNone(report['error'])
        self.assertEqual(report['state_out_len'], len(saved))
        self.assertIn('byte 0', report['diff'])
        self.assertEqual(report['plugin_id'], 'com.acme.echo')

    def test_exact_state_response(self):
        probe = Mock(return_value=(STATE, info(len(STATE), len(STATE))))
        status, output, _ = self.run_worker(request_frames(), probe)
        self.assertEqual(status, 0)
        stdout = BytesIO(output)
        report = json.loads(clap_probe._read_frame(stdout).decode('utf-8'))
        self.assertEqual(clap_probe._read_frame(stdout), STATE)
        self.assertTrue(report['exact_match'])
        self.assertIsNone(report['diff'])

    def test_probe_error_returns_framed_error_without_crashing(self):
        probe = Mock(side_effect=ValueError('plugin rejected the state'))
        status, output, stderr = self.run_worker(request_frames(), probe)
        self.assertEqual((status, stderr), (0, ''))
        stdout = BytesIO(output)
        report = json.loads(clap_probe._read_frame(stdout).decode('utf-8'))
        self.assertEqual(stdout.read(), b'')
        self.assertIs(report['ok'], False)
        self.assertEqual(report['error'], 'plugin rejected the state')
        self.assertIsNone(report['state_out_len'])
        self.assertFalse(report['exact_match'])

    def test_bad_requests_exit_2_before_probe(self):
        header = frame(json.dumps({'path': PATH, 'plugin_id': 'com.acme.echo',
                                   'state_len': len(STATE)}).encode('utf-8'))
        requests = (
            b'', b'\x01\x00', frame(b'not json'), frame(b'[]'),
            frame(json.dumps({'path': PATH, 'plugin_id': 'com.acme.echo'}).encode('utf-8')),
            frame(json.dumps({'path': 1, 'plugin_id': 'com.acme.echo',
                              'state_len': len(STATE)}).encode('utf-8')),
            frame(json.dumps({'path': PATH, 'plugin_id': '', 'state_len': len(STATE)}).encode('utf-8')),
            frame(json.dumps({'path': PATH, 'plugin_id': 'com.acme.echo',
                              'state_len': True}).encode('utf-8')),
            frame(json.dumps({'path': PATH, 'plugin_id': 'com.acme.echo',
                              'state_len': -1}).encode('utf-8')),
            header + frame(STATE[:-1]), header + struct.pack('<I', clap_probe.LIMIT + 1),
        )
        for request in requests:
            probe = Mock()
            with self.subTest(request=request[:60]):
                status, output, stderr = self.run_worker(request, probe)
                self.assertEqual((status, output), (2, b''))
                self.assertTrue(stderr)
                probe.assert_not_called()


class ReadbackResponseTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(__file__).resolve().parent / f'.clap-readback-test-{os.getpid()}-{uuid4().hex[:8]}'
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.serial = 0
        self.workspaces = []

        def create(prefix):
            self.serial += 1
            path = self.base / f'{prefix}{self.serial}'
            path.mkdir()
            self.workspaces.append(path)
            return str(path)

        patcher = patch.object(clap_probe, '_create_workspace', side_effect=create)
        patcher.start()
        self.addCleanup(patcher.stop)
        capability = patch.object(clap_probe, 'capability', return_value=True)
        capability.start()
        self.addCleanup(capability.stop)
        command = patch.object(clap_probe, '_worker_command', return_value=['fake-worker'])
        command.start()
        self.addCleanup(command.stop)

    def readback(self, response, status=0, error=None):
        seen = {}

        def run(command, *, stdin, stdout, env, cwd, timeout):
            seen['command'] = command
            seen['timeout'] = timeout
            seen['cwd'] = cwd
            seen['env'] = {key: env[key] for key in ('TEMP', 'TMP', 'TMPDIR')}
            request = BytesIO(stdin.read())
            seen['request'] = json.loads(clap_probe._read_frame(request).decode('utf-8'))
            seen['state'] = clap_probe._read_frame(request)
            self.assertEqual(request.read(), b'')
            if error is not None:
                raise error
            stdout.write(response)
            return status

        with patch.object(clap_probe, '_run_worker', side_effect=run):
            result = clap_probe.clap_readback(PATH, 'com.acme.echo', STATE, timeout=7)
        return result, seen

    def test_success_parses_report_and_reads_worker_request(self):
        report = {'ok': True, 'plugin_id': 'com.acme.echo', 'name': 'Echo', 'vendor': 'Acme',
                  'version': '1.0', 'entry_version': '1.2.0', 'state_in_len': len(STATE),
                  'state_out_len': 5, 'exact_match': False, 'diff': 'differs', 'error': None,
                  'elapsed_ms': 3}
        saved = b'12345'
        result, seen = self.readback(frame(json.dumps(report).encode('utf-8')) + frame(saved))
        self.assertEqual(result, saved)
        self.assertEqual(seen['timeout'], 7)
        self.assertEqual(seen['cwd'], str(self.workspaces[-1]))
        self.assertEqual(seen['env'], {'TEMP': seen['cwd'], 'TMP': seen['cwd'], 'TMPDIR': seen['cwd']})
        self.assertEqual(seen['request'], {'path': PATH, 'plugin_id': 'com.acme.echo',
                                           'state_len': len(STATE)})
        self.assertEqual(seen['state'], STATE)
        self.assertFalse(Path(seen['cwd']).exists())

    def test_error_report_raises_its_message(self):
        report = {'ok': False, 'error': 'plugin rejected the state', 'state_out_len': None}
        with self.assertRaisesRegex(ValueError, 'plugin rejected the state'):
            self.readback(frame(json.dumps(report).encode('utf-8')))

    def test_malformed_responses_are_rejected(self):
        good = json.dumps({'ok': True, 'state_out_len': 3}).encode('utf-8')
        responses = (
            b'', frame(b'not json'), frame(b'[]'), frame(json.dumps({'ok': 1}).encode('utf-8')),
            frame(json.dumps({'ok': False, 'error': ''}).encode('utf-8')),
            frame(good), frame(good) + frame(b'abc')[:-1], frame(good) + frame(b'abc') + b'x',
            frame(json.dumps({'ok': True, 'state_out_len': 4}).encode('utf-8')) + frame(b'abc'),
            frame(json.dumps({'ok': True, 'state_out_len': True}).encode('utf-8')) + frame(b'abc'),
            frame(json.dumps({'ok': True}).encode('utf-8')) + frame(b'abc'),
        )
        for response in responses:
            with self.subTest(response=response[:60]), self.assertRaises(ValueError):
                self.readback(response)

    def test_worker_exit_timeout_and_launch_errors_are_value_errors(self):
        with self.assertRaisesRegex(ValueError, 'worker exit 3'):
            self.readback(b'', status=3)
        with self.assertRaisesRegex(ValueError, 'timed out'):
            self.readback(b'', error=subprocess.TimeoutExpired('fake-worker', 7))
        with self.assertRaisesRegex(ValueError, 'worker launch error'):
            self.readback(b'', error=OSError('cannot launch'))


class RealWorkerTests(unittest.TestCase):
    """Run clap_worker in a real child process (no native CLAP is loaded)."""

    def setUp(self):
        self.base = Path(__file__).resolve().parent / f'.clap-worker-test-{os.getpid()}-{uuid4().hex[:8]}'
        self.base.mkdir()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.workspaces = []

        def create(prefix):
            path = self.base / f'{prefix}{len(self.workspaces)}'
            path.mkdir()
            self.workspaces.append(path)
            return str(path)

        patcher = patch.object(clap_probe, '_create_workspace', side_effect=create)
        patcher.start()
        self.addCleanup(patcher.stop)
        capability = patch.object(clap_probe, 'capability', return_value=True)
        capability.start()
        self.addCleanup(capability.stop)

    def use_command(self, script):
        command = [sys.executable, '-E', '-B', '-S', '-c', script]
        patcher = patch.object(clap_probe, '_worker_command', return_value=command)
        patcher.start()
        self.addCleanup(patcher.stop)

    def use_worker_script(self):
        repo = str(Path(clap_probe.__file__).resolve().parent)
        self.use_command(
            f'import sys; sys.path.insert(0, {repo!r}); import clap_probe; '
            'clap_probe.capability = lambda: True; sys.exit(clap_probe.clap_worker())')

    def test_worker_frames_an_error_response_and_exits(self):
        self.use_worker_script()
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, 'Expected an installed local CLAP binary'):
            clap_probe.clap_readback(str(ROOT / 'Missing.clap'), 'com.acme.missing', STATE, timeout=15)
        self.assertLess(time.monotonic() - started, 12)
        self.assertFalse(self.workspaces[-1].exists())

    def test_worker_times_out_and_is_killed(self):
        self.use_command('import time; time.sleep(30)')
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, 'timed out'):
            clap_probe.clap_readback(str(ROOT / 'Missing.clap'), 'com.acme.missing', STATE, timeout=0.5)
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(self.workspaces[-1].exists())

    def test_worker_nonzero_exit_is_reported(self):
        self.use_command('import sys; sys.exit(3)')
        with self.assertRaisesRegex(ValueError, 'worker exit 3'):
            clap_probe.clap_readback(str(ROOT / 'Missing.clap'), 'com.acme.missing', STATE, timeout=15)


if __name__ == '__main__':
    unittest.main()
