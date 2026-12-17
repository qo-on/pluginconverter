import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import worker_desktop


class LaunchParameterTests(unittest.TestCase):
    def test_launch_parameters_build_create_process_inputs(self):
        command = ['C:\\Program Files\\Echo\\worker.exe', '--vst3-worker', 'a b', 'say "hi"']
        params = worker_desktop.launch_parameters(
            command, env={'Beta': '2', 'Alpha': 'one'}, cwd='C:\\Work', timeout=2.5)
        self.assertEqual(params['application_name'], command[0])
        self.assertEqual(params['command_line'], subprocess.list2cmdline(command))
        self.assertEqual(params['creation_flags'],
                         worker_desktop.CREATE_NO_WINDOW | worker_desktop.CREATE_UNICODE_ENVIRONMENT)
        self.assertEqual(params['creation_flags'] & worker_desktop.CREATE_NO_WINDOW, 0x08000000)
        self.assertEqual(params['startup_flags'],
                         worker_desktop.STARTF_USESTDHANDLES | worker_desktop.STARTF_USESHOWWINDOW)
        self.assertEqual(params['show_window'], worker_desktop.SW_HIDE)
        self.assertEqual(params['show_window'], 0)
        self.assertEqual(params['cwd'], 'C:\\Work')
        self.assertEqual(params['timeout_ms'], 2500)
        self.assertTrue(params['desktop'].startswith('pluginconverter-worker-'))
        self.assertEqual(params['desktop_name'], 'WinSta0\\' + params['desktop'])
        self.assertTrue(params['desktop_name'].isascii())

    def test_default_timeout_is_twenty_seconds(self):
        params = worker_desktop.launch_parameters(['worker.exe'], env={'A': 'b'})
        self.assertEqual(params['timeout_ms'], 20000)
        self.assertIsNone(params['cwd'])

    def test_desktop_names_are_unique_ascii_and_bare(self):
        first, second = worker_desktop.desktop_name(), worker_desktop.desktop_name()
        self.assertNotEqual(first, second)
        for name in (first, second):
            self.assertTrue(name.isascii())
            self.assertNotIn('\\', name)
            self.assertNotIn(' ', name)

    def test_environment_block_is_utf16_pairs_with_double_terminator(self):
        env = {'Beta': '2', 'Alpha': 'one', 'Path': 'C:\\Windows'}
        block = worker_desktop.launch_parameters(['worker.exe'], env=env)['env_block']
        self.assertIsInstance(block, bytes)
        self.assertTrue(block.endswith(b'\x00\x00\x00\x00'))
        self.assertEqual(block.decode('utf-16-le'), 'Alpha=one\x00Beta=2\x00Path=C:\\Windows\x00\x00')
        self.assertEqual(worker_desktop.split_env_block(block), env)
        self.assertEqual(worker_desktop.split_env_block('A=1\x00B=2\x00\x00'), {'A': '1', 'B': '2'})

    def test_environment_defaults_to_process_environment(self):
        with patch.dict(os.environ, {'PC_TEST_DROP_VAR': 'value'}, clear=True):
            block = worker_desktop.launch_parameters(['worker.exe'])['env_block']
        self.assertEqual(worker_desktop.split_env_block(block), {'PC_TEST_DROP_VAR': 'value'})

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters([])
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters([''])
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters(['worker.exe', 'bad\x00argument'])
        for timeout in (0, -1, True, '10'):
            with self.assertRaises(ValueError):
                worker_desktop.launch_parameters(['worker.exe'], timeout=timeout)
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters(['worker.exe'], desktop='..\\other')
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters(['worker.exe'], env={'': 'value'})
        with self.assertRaises(ValueError):
            worker_desktop.launch_parameters(['worker.exe'], env={'A=B': 'value'})

    def test_command_may_be_a_single_string(self):
        params = worker_desktop.launch_parameters('C:\\Tools\\worker.exe', env={'A': 'b'})
        self.assertEqual(params['command_line'], 'C:\\Tools\\worker.exe')
        self.assertEqual(params['application_name'], 'C:\\Tools\\worker.exe')


class RunIsolatedTests(unittest.TestCase):
    def test_non_frozen_windows_fallback_uses_create_no_window(self):
        completed = subprocess.CompletedProcess(['worker.exe'], 0)
        with (patch.object(worker_desktop.sys, 'platform', 'win32'),
              patch.object(worker_desktop.sys, 'frozen', False, create=True),
              patch.object(worker_desktop.subprocess, 'run', return_value=completed) as run):
            self.assertEqual(worker_desktop.run_isolated(
                ['worker.exe'], env={'A': 'b'}, cwd='C:\\Work', timeout=3), 0)
        run.assert_called_once_with(['worker.exe'], stdin=None, stdout=None,
                                    stderr=subprocess.DEVNULL, env={'A': 'b'}, cwd='C:\\Work',
                                    timeout=3, creationflags=worker_desktop.CREATE_NO_WINDOW)

    def test_non_windows_fallback_has_no_windows_flags(self):
        completed = subprocess.CompletedProcess(['worker'], 4)
        with (patch.object(worker_desktop.sys, 'platform', 'linux'),
              patch.object(worker_desktop.sys, 'frozen', True, create=True),
              patch.object(worker_desktop.subprocess, 'run', return_value=completed) as run):
            self.assertEqual(worker_desktop.run_isolated(['worker'], timeout=2), 4)
        self.assertEqual(run.call_args.kwargs['timeout'], 2)
        self.assertNotIn('creationflags', run.call_args.kwargs)

    def test_frozen_windows_dispatches_to_private_desktop_launcher(self):
        with (patch.object(worker_desktop.sys, 'platform', 'win32'),
              patch.object(worker_desktop.sys, 'frozen', True, create=True),
              patch.object(worker_desktop, '_run_isolated_windows', return_value=9) as isolated,
              patch.object(worker_desktop.subprocess, 'run') as run):
            self.assertEqual(worker_desktop.run_isolated(
                ['worker.exe'], stdin=None, stdout=None, stderr=subprocess.DEVNULL,
                env={'A': 'b'}, cwd=None, timeout=5), 9)
        isolated.assert_called_once_with(['worker.exe'], stdin=None, stdout=None,
                                         stderr=subprocess.DEVNULL, env={'A': 'b'}, cwd=None, timeout=5)
        run.assert_not_called()

    def test_fallback_returns_child_exit_code(self):
        result = worker_desktop.run_isolated(
            [sys.executable, '-B', '-S', '-c', 'import sys; sys.exit(3)'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        self.assertEqual(result, 3)

    def test_fallback_propagates_nonzero_exit_code(self):
        result = worker_desktop.run_isolated(
            [sys.executable, '-B', '-S', '-c', 'raise SystemExit(7)'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        self.assertEqual(result, 7)

    def test_fallback_timeout_raises_timeout_expired(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            worker_desktop.run_isolated(
                [sys.executable, '-B', '-S', '-c', 'import time; time.sleep(30)'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=0.4)

    def test_fallback_launch_failure_raises_os_error(self):
        with self.assertRaises(OSError):
            worker_desktop.run_isolated(['pluginconverter-missing-worker-executable'],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)


if __name__ == '__main__':
    unittest.main()