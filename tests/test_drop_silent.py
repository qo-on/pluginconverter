import io
import os
import re
import subprocess
import sys
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import windows_console as console


class FakeLog(io.StringIO):
    """A log stream that stays readable after run_drop closes it."""

    def __init__(self):
        super().__init__()
        self.close_calls = 0

    def close(self):
        self.close_calls += 1


class HeadlessDropPredicateTests(unittest.TestCase):
    def predicate(self, argv, *, platform='win32', frozen=True):
        with (patch.object(console.sys, 'platform', platform),
              patch.object(console.sys, 'frozen', frozen, create=True)):
            return console._headless_drop(argv)

    def test_frozen_windows_project_drops_are_headless(self):
        self.assertTrue(self.predicate([]))
        self.assertTrue(self.predicate(['a.flp']))
        self.assertTrue(self.predicate(['a.flp', 'b.FST', 'c.zip']))
        self.assertTrue(self.predicate(['C:\\Music\\My Song.flp']))

    def test_menu_gui_and_option_launches_are_not_headless_drops(self):
        for argv in (['--menu'], ['--gui'], ['--version'], ['--licenses'],
                     ['a.flp', '--menu'], ['--gui', 'a.flp'], ['convert', 'a.flp'], ['-h']):
            self.assertFalse(self.predicate(argv), argv)

    def test_non_frozen_or_non_windows_is_never_a_headless_drop(self):
        self.assertFalse(self.predicate(['a.flp'], frozen=False))
        self.assertFalse(self.predicate(['a.flp'], platform='darwin'))
        self.assertFalse(self.predicate(['a.flp'], platform='linux'))


class DropLogPathTests(unittest.TestCase):
    def test_localappdata_is_preferred(self):
        with patch.dict(os.environ, {'LOCALAPPDATA': 'C:\\Users\\Echo\\AppData\\Local'}):
            self.assertEqual(console.drop_log_path(),
                             Path('C:\\Users\\Echo\\AppData\\Local') / 'pluginconverter' / 'drop.log')

    def test_home_fallback_without_localappdata(self):
        environment = {key: value for key, value in os.environ.items() if key != 'LOCALAPPDATA'}
        with (patch.dict(os.environ, environment, clear=True),
              patch.object(Path, 'home', return_value=Path('/home/echo'))):
            self.assertEqual(console.drop_log_path(), Path('/home/echo') / '.pluginconverter' / 'drop.log')


class TeeTests(unittest.TestCase):
    def test_writes_and_flushes_primary_and_log(self):
        primary, log = io.StringIO(), io.StringIO()
        tee = console.Tee(primary, log)
        self.assertEqual(tee.write('one '), 4)
        tee.write('two\n')
        tee.flush()
        self.assertEqual(primary.getvalue(), 'one two\n')
        self.assertEqual(log.getvalue(), 'one two\n')
        self.assertEqual(tee.getvalue(), 'one two\n')

    def test_without_log_writes_only_primary(self):
        primary = io.StringIO()
        tee = console.Tee(primary)
        tee.write('x')
        tee.flush()
        self.assertEqual(primary.getvalue(), 'x')

    def test_missing_primary_still_writes_log(self):
        log = io.StringIO()
        tee = console.Tee(None, log)
        self.assertEqual(tee.write('saved\n'), 6)
        tee.flush()
        self.assertEqual(log.getvalue(), 'saved\n')
        with self.assertRaises(AttributeError):
            tee.reconfigure


class DropLogFileTests(unittest.TestCase):
    def test_open_log_creates_parent_directory_and_appends_utf8(self):
        path = Path('C:/Logs/pluginconverter/drop.log')
        opened = io.StringIO()
        with (patch.object(Path, 'mkdir', autospec=True) as mkdir,
              patch.object(Path, 'open', autospec=True, return_value=opened) as open_file):
            self.assertIs(console._open_log(path), opened)
        mkdir.assert_called_once_with(path.parent, parents=True, exist_ok=True)
        self.assertEqual(open_file.call_args.args[0], path)
        self.assertEqual(open_file.call_args.args[1:], ('a',))
        self.assertEqual(open_file.call_args.kwargs,
                         {'encoding': 'utf-8', 'errors': 'replace', 'buffering': 1, 'newline': '\n'})


class RunDropTests(unittest.TestCase):
    def test_run_drop_tees_log_with_timestamp_path_and_ok(self):
        log = FakeLog()
        opened = []
        primary = io.StringIO()
        calls = []

        def fake_convert(project):
            calls.append(project)
            print(f'converted {project.name}')

        def fake_open(path):
            opened.append(Path(path))
            return log

        with (patch.object(console, '_open_log', side_effect=fake_open) as open_log,
              patch.object(console, 'convert_project', side_effect=fake_convert),
              redirect_stdout(io.StringIO()) as redirected):
            status = console.run_drop(['Demo.flp'], out=primary, log_path=Path('C:\\Logs\\drop.log'))
        self.assertEqual(status, 0)
        open_log.assert_called_once_with(Path('C:\\Logs\\drop.log'))
        self.assertEqual(opened, [Path('C:\\Logs\\drop.log')])
        self.assertEqual([path.name for path in calls], ['Demo.flp'])
        text = log.getvalue()
        self.assertRegex(text, r'^--- \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ---\n')
        self.assertIn(f'{Path("Demo.flp").expanduser().absolute()}\n', text)
        self.assertIn('converted Demo.flp\n', text)
        self.assertTrue(text.endswith('OK\n'))
        self.assertEqual(primary.getvalue(), 'converted Demo.flp\n')
        self.assertEqual(redirected.getvalue(), '')
        self.assertEqual(log.close_calls, 1)

    def test_run_drop_logs_failure_continues_and_returns_two(self):
        log = FakeLog()
        calls = []

        def fake_convert(project):
            calls.append(project.name)
            if project.name == 'bad.flp':
                raise ValueError('broken project')
            print('converted')

        errors = io.StringIO()
        with (patch.object(console, '_open_log', return_value=log),
              patch.object(console, 'convert_project', side_effect=fake_convert),
              redirect_stderr(errors)):
            status = console.run_drop(['bad.flp', 'good.flp'], out=io.StringIO(), log_path=Path('drop.log'))
        self.assertEqual(status, 2)
        self.assertEqual(calls, ['bad.flp', 'good.flp'])
        self.assertIn('bad.flp could not be converted. broken project', errors.getvalue())
        text = log.getvalue()
        self.assertIn('bad.flp could not be converted. broken project', text)
        self.assertIn('converted\n', text)
        self.assertTrue(text.endswith('FAILED: broken project\n'))

    def test_run_drop_without_log_keeps_plain_streams(self):
        with (patch.object(console, '_open_log') as open_log,
              patch.object(console, 'convert_project', side_effect=lambda project: print('done')),
              redirect_stdout(io.StringIO()) as out):
            status = console.run_drop(['Demo.flp'])
        self.assertEqual(status, 0)
        open_log.assert_not_called()
        self.assertEqual(out.getvalue(), 'done\n')

    def test_unwritable_log_does_not_block_conversion(self):
        with (patch.object(console, '_open_log', side_effect=PermissionError('denied')),
              patch.object(console, 'convert_project', side_effect=lambda project: print('done')),
              redirect_stdout(io.StringIO()) as out):
            status = console.run_drop(['Demo.flp'], log_path=Path('C:\\Locked\\drop.log'))
        self.assertEqual(status, 0)
        self.assertEqual(out.getvalue(), 'done\n')


class ConvertProjectTests(unittest.TestCase):
    def receive(self, receipt):
        self.catalog = {'plugins': [], 'warnings': []}
        with (patch.object(console, 'check_project'),
              patch.object(console.port, 'scan_local', return_value=self.catalog) as scan,
              patch.object(console.port, 'relink_project', return_value=receipt) as relink,
              patch('builtins.input', side_effect=AssertionError('Drop must not prompt')),
              redirect_stdout(io.StringIO()) as out):
            result = console.convert_project(Path('Demo.flp'))
        return result, out.getvalue(), relink, scan

    def receipt(self, **overrides):
        receipt = {
            'operation': 'convert', 'skipped': [], 'changes': [], 'host_validation': 'not_run',
            'format_changes': 0, 'copy': None, 'output': None, 'suffix': '',
            'instances': [], 'missing': [], 'missing_count': 0,
        }
        receipt.update(overrides)
        return receipt

    def test_convert_project_calls_auto_drop_contract_and_prints_copy_summary(self):
        receipt = self.receipt(
            skipped=[{'event_index': 7, 'reason': 'Installed VST3 rejected the state',
                      'name': 'Echo', 'format': 'CLAP'}],
            changes=[
                {'event_index': 5, 'operation': 'clap_to_vst3', 'format': 'VST3'},
                {'event_index': 6, 'operation': 'au_to_vst3', 'format': 'VST3'},
                {'event_index': 8, 'operation': 'relink_path', 'format': 'VST3'},
            ],
            format_changes=2,
            copy={'output': 'C:\\Music\\Demo - VST3.flp'},
            output='C:\\Music\\Demo - VST3.flp', suffix=' - VST3',
            missing=[{'name': 'Pad', 'source_format': 'CLAP', 'category': 'missing',
                      'reason': 'No installed copy', 'count': 2, 'formats': ['CLAP'],
                      'event_indices': [9, 10], 'source_paths': ['/x.clap']}],
            missing_count=2,
        )
        result, text, relink, scan = self.receive(receipt)
        self.assertIs(result, receipt)
        scan.assert_called_once_with()
        self.assertEqual(relink.call_args.args, (Path('Demo.flp'), self.catalog, None))
        self.assertEqual(relink.call_args.kwargs, {
            'convert': True, 'try_installed': True, 'repair_paths': True,
            'target_format': 'auto', 'output_auto': True,
        })
        self.assertIn('Demo.flp  |  Scanning this PC for installed plugins...', text)
        self.assertIn('Converted 2 plugin(s) to VST3', text)
        self.assertIn('Repaired 1 plugin path(s)', text)
        self.assertIn('Saved C:\\Music\\Demo - VST3.flp', text)
        self.assertIn('Echo (CLAP) unchanged. Installed VST3 rejected the state', text)
        self.assertIn('Missing plugins: 2', text)
        self.assertIn('  Pad (CLAP) x2', text)

    def test_target_formats_come_from_target_format_operation_or_instances(self):
        receipt = self.receipt(
            changes=[
                {'operation': 'clap_to_vst3', 'target_format': 'VST3'},
                {'operation': 'vst3_to_clap'},
                {'operation': 'au_to_vst3'},
                {'operation': 'relink_path', 'format': 'CLAP'},
            ],
            format_changes=3, copy={'output': 'out.flp'}, output='out.flp')
        _, text, _, _ = self.receive(receipt)
        self.assertIn('Converted 3 plugin(s) to CLAP, VST3', text)
        self.assertIn('Repaired 1 plugin path(s)', text)
        self.assertIn('Saved out.flp', text)

        receipt = self.receipt(
            changes=[{'operation': 'custom_conversion'}], format_changes=1,
            instances=[{'outcome': 'changed', 'source_format': 'AU', 'target_format': 'VST3'}],
            copy={'output': 'out.flp'}, output='out.flp')
        _, text, _, _ = self.receive(receipt)
        self.assertIn('Converted 1 plugin(s) to VST3', text)
        self.assertNotIn('Repaired', text)

    def test_no_change_receipt_prints_no_copy_and_no_saved_line(self):
        result, text, relink, _ = self.receive(self.receipt(output=None, copy=None))
        self.assertIsNone(result['copy'])
        self.assertIn('No compatible changes. No copy created.', text)
        self.assertNotIn('Saved', text)
        self.assertNotIn('Missing plugins', text)

    def test_path_only_copy_prints_repaired_and_saved(self):
        receipt = self.receipt(
            changes=[{'event_index': 5, 'operation': 'relink_path', 'format': 'VST3'}],
            copy={'output': 'C:\\Music\\Demo - relinked.flp'},
            output='C:\\Music\\Demo - relinked.flp', suffix=' - relinked')
        _, text, _, _ = self.receive(receipt)
        self.assertIn('Repaired 1 plugin path(s)', text)
        self.assertIn('Saved C:\\Music\\Demo - relinked.flp', text)
        self.assertNotIn('Converted', text)


class MainDropLoggingTests(unittest.TestCase):
    def test_frozen_windows_drop_tees_output_to_drop_log(self):
        log = FakeLog()
        opened = []
        with (patch.object(console.sys, 'argv', ['pluginconverter.exe', 'Demo.flp']),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', True, create=True),
              patch.object(console, '_open_log', side_effect=lambda path: opened.append(path) or log),
              patch.object(console, 'drop_log_path',
                           return_value=Path('C:\\Users\\Echo\\AppData\\Local\\pluginconverter\\drop.log')) as log_path,
              patch.object(console, 'convert_project', side_effect=lambda project: print('converted')),
              redirect_stdout(io.StringIO()) as out):
            self.assertEqual(console.main(), 0)
        log_path.assert_called_once_with()
        self.assertEqual(opened, [Path('C:\\Users\\Echo\\AppData\\Local\\pluginconverter\\drop.log')])
        text = log.getvalue()
        self.assertRegex(text, r'^--- \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ---\n')
        self.assertIn(f'{Path("Demo.flp").expanduser().absolute()}\n', text)
        self.assertIn('converted\n', text)
        self.assertTrue(text.endswith('OK\n'))
        self.assertEqual(out.getvalue(), 'converted\n')

    def test_non_frozen_cli_drop_keeps_stdout_and_writes_no_log(self):
        with (patch.object(console.sys, 'argv', ['pluginconverter.py', 'Demo.flp']),
              patch.object(console.sys, 'frozen', False, create=True),
              patch.object(console, '_open_log') as open_log,
              patch.object(console, 'drop_log_path') as log_path,
              patch.object(console, 'convert_project', side_effect=lambda project: print('converted')),
              redirect_stdout(io.StringIO()) as out):
            self.assertEqual(console.main(), 0)
        open_log.assert_not_called()
        log_path.assert_not_called()
        self.assertEqual(out.getvalue(), 'converted\n')

    def test_menu_does_not_open_drop_log_and_shows_console(self):
        with (patch.object(console.sys, 'argv', ['pluginconverter.exe', '--menu']),
              patch.object(console.sys, 'frozen', True, create=True),
              patch.object(console, '_show_console_if_hidden') as show_console,
              patch.object(console, '_open_log') as open_log,
              patch('builtins.input', side_effect=['0']),
              redirect_stdout(io.StringIO()) as out):
            self.assertEqual(console.main(), 0)
        show_console.assert_called_once_with()
        open_log.assert_not_called()
        self.assertIn('Convert compatible instances to installed formats and repair plugin paths', out.getvalue())

    def test_gui_fallback_shows_console_before_error(self):
        with (patch.object(console.sys, 'argv', ['pluginconverter.exe', '--gui']),
              patch.object(console.sys, 'frozen', True, create=True),
              patch.object(console, '_show_console_if_hidden') as show_console,
              patch.object(console, 'launch_gui', return_value=None),
              redirect_stderr(io.StringIO()) as err):
            self.assertEqual(console.main(), 2)
        show_console.assert_called_once_with()
        self.assertIn('desktop interface is unavailable', err.getvalue())


class ShowConsoleTests(unittest.TestCase):
    def fake_ctypes(self, kernel, user):
        module = types.ModuleType('ctypes')
        module.c_void_p = object
        module.c_int = object
        calls = []

        def windll(name, **kwargs):
            calls.append((name, kwargs.get('use_last_error')))
            return kernel if name == 'kernel32' else user

        module.WinDLL = windll
        module.calls = calls
        return module

    def test_hidden_console_window_is_shown(self):
        shown = []
        kernel = types.SimpleNamespace(GetConsoleWindow=lambda: 42)
        user = types.SimpleNamespace(IsWindowVisible=lambda window: False,
                                     ShowWindow=lambda window, command: shown.append((window, command)))
        fake = self.fake_ctypes(kernel, user)
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', True, create=True)):
            console._show_console_if_hidden()
        self.assertEqual(shown, [(42, 5)])
        self.assertEqual(fake.calls, [('kernel32', True), ('user32', True)])

    def test_visible_console_and_missing_console_are_left_alone(self):
        shown = []
        kernel = types.SimpleNamespace(GetConsoleWindow=lambda: 42)
        user = types.SimpleNamespace(IsWindowVisible=lambda window: True,
                                     ShowWindow=lambda window, command: shown.append((window, command)))
        fake = self.fake_ctypes(kernel, user)
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', True, create=True)):
            console._show_console_if_hidden()
        self.assertEqual(shown, [])
        kernel = types.SimpleNamespace(GetConsoleWindow=lambda: 0)
        fake = self.fake_ctypes(kernel, user)
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', True, create=True)):
            console._show_console_if_hidden()
        self.assertEqual(shown, [])

    def test_non_windows_or_non_frozen_never_calls_ctypes(self):
        kernel = types.SimpleNamespace(GetConsoleWindow=lambda: 42)
        user = types.SimpleNamespace(IsWindowVisible=lambda window: False, ShowWindow=lambda *a: None)
        fake = self.fake_ctypes(kernel, user)
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', False, create=True)):
            console._show_console_if_hidden()
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'linux'),
              patch.object(console.sys, 'frozen', True, create=True)):
            console._show_console_if_hidden()
        self.assertEqual(fake.calls, [])

    def test_ctypes_failures_are_ignored(self):
        def broken(name, **kwargs):
            raise RuntimeError('unavailable')

        fake = types.ModuleType('ctypes')
        fake.c_void_p = object
        fake.c_int = object
        fake.WinDLL = broken
        with (patch.dict(sys.modules, {'ctypes': fake}),
              patch.object(console.sys, 'platform', 'win32'),
              patch.object(console.sys, 'frozen', True, create=True)):
            console._show_console_if_hidden()


class ImportTests(unittest.TestCase):
    def test_importing_windows_console_does_not_import_tkinter(self):
        root = Path(console.__file__).resolve().parent
        command = [sys.executable, '-B', '-S', '-c',
                   'import sys, windows_console; print("tkinter" in sys.modules)']
        result = subprocess.run(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'False')


if __name__ == '__main__':
    unittest.main()