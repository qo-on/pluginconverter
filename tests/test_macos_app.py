"""Pure tests for the macOS app entry point: no Tk root, no temp files."""

import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

from pluginconverter import VERSION
import macos_app


REPO = Path(macos_app.__file__).resolve().parent


class ClassifyArgvTests(unittest.TestCase):
    def test_worker_flags(self):
        self.assertEqual(macos_app.classify_argv(['--vst3-worker']), {'action': 'worker', 'payload': 'vst3'})
        self.assertEqual(macos_app.classify_argv(['--clap-worker']), {'action': 'worker', 'payload': 'clap'})
        self.assertEqual(macos_app.classify_argv(['--au-worker']), {'action': 'worker', 'payload': 'au'})

    def test_worker_flag_with_extra_argument_is_an_error(self):
        self.assertEqual(macos_app.classify_argv(['--vst3-worker', 'extra'])['action'], 'error')

    def test_single_flags(self):
        expected = {
            '--version': 'version',
            '--licenses': 'licenses',
            '--help': 'help',
            '--self-test': 'self_test',
            '--menu': 'menu',
        }
        for flag, action in expected.items():
            with self.subTest(flag=flag):
                self.assertEqual(macos_app.classify_argv([flag]), {'action': action, 'payload': None})

    def test_gui_without_and_with_project(self):
        self.assertEqual(macos_app.classify_argv(['--gui']), {'action': 'gui', 'payload': None})
        self.assertEqual(macos_app.classify_argv(['--gui', 'song.flp']),
                         {'action': 'gui', 'payload': Path('song.flp')})

    def test_gui_errors(self):
        self.assertEqual(macos_app.classify_argv(['--gui', 'one.flp', 'two.flp'])['action'], 'error')
        self.assertEqual(macos_app.classify_argv(['--gui', '--version'])['action'], 'error')

    def test_drop_paths(self):
        self.assertEqual(macos_app.classify_argv(['song.flp']),
                         {'action': 'drop', 'payload': [Path('song.flp')]})
        self.assertEqual(macos_app.classify_argv(['song.flp', 'other.zip']),
                         {'action': 'drop', 'payload': [Path('song.flp'), Path('other.zip')]})

    def test_cli_subcommands(self):
        for name in ('inspect', 'inventory', 'scan', 'coverage', 'plan', 'relink', 'convert',
                     'export-saturn', 'export-vst3'):
            with self.subTest(command=name):
                argv = [name, 'song.flp']
                self.assertEqual(macos_app.classify_argv(argv), {'action': 'cli', 'payload': argv})

    def test_idle(self):
        self.assertEqual(macos_app.classify_argv([]), {'action': 'idle', 'payload': None})
        self.assertEqual(macos_app.classify_argv(['-psn_0_123456']), {'action': 'idle', 'payload': None})

    def test_unknown_flag_is_an_error(self):
        decision = macos_app.classify_argv(['--does-not-exist'])
        self.assertEqual(decision['action'], 'error')
        self.assertIn('Unknown option', decision['payload'])
        self.assertEqual(macos_app.classify_argv(['--does-not-exist', 'song.flp'])['action'], 'error')


class DropHelperTests(unittest.TestCase):
    def test_drop_arguments_skip_process_serial_and_flags(self):
        result = macos_app.drop_arguments(['-psn_0_1234', 'First.flp', '--flag', 'Second.zip', ''])
        self.assertEqual(result, [Path('First.flp'), Path('Second.zip')])

    def test_drop_arguments_limit_and_ordering(self):
        self.assertEqual(macos_app.drop_arguments(['a.fst', 'b.flp', 'c.zip']),
                         [Path('a.fst'), Path('b.flp'), Path('c.zip')])

    def test_classify_paths_reasons(self):
        source = REPO / 'macos_app.py'
        missing = REPO / 'definitely-missing-project-xyz.flp'
        valid, rejected = macos_app.classify_paths([missing, REPO, source])
        self.assertEqual(valid, [])
        reasons = {entry['path']: entry['reason'] for entry in rejected}
        self.assertEqual(reasons[missing], 'missing')
        self.assertEqual(reasons[REPO], 'folder')
        self.assertEqual(reasons[source], 'unsupported')

    def test_classify_paths_accepts_projects_and_dedupes(self):
        with mock.patch.object(Path, 'is_file', return_value=True):
            valid, rejected = macos_app.classify_paths(
                ['First.flp', 'Second.FST', 'First.flp', 'Third.zip', 'notes.txt'])
        self.assertEqual(valid, [Path('First.flp'), Path('Second.FST'), Path('Third.zip')])
        self.assertEqual([(entry['path'], entry['reason']) for entry in rejected],
                         [(Path('notes.txt'), 'unsupported')])


class SmallHelperTests(unittest.TestCase):
    def test_window_title(self):
        self.assertEqual(macos_app.window_title(), f'pluginconverter {VERSION}')

    def test_save_label(self):
        self.assertEqual(macos_app.save_label(), 'Convert and save copy')

    def test_folder_command_darwin(self):
        folder = Path('/Users/me/Songs')
        with mock.patch.object(macos_app.sys, 'platform', 'darwin'):
            self.assertEqual(macos_app.folder_command(folder), ['/usr/bin/open', str(folder)])

    def test_folder_command_windows(self):
        with mock.patch.object(macos_app.sys, 'platform', 'win32'):
            self.assertIsNone(macos_app.folder_command(Path('C:/Songs')))

    def test_folder_command_other(self):
        folder = Path('/home/me/songs')
        with mock.patch.object(macos_app.sys, 'platform', 'linux'):
            self.assertEqual(macos_app.folder_command(folder), ['xdg-open', str(folder)])

    def test_drop_log_path_darwin(self):
        with mock.patch.object(macos_app.sys, 'platform', 'darwin'):
            expected = Path.home() / 'Library' / 'Logs' / 'pluginconverter' / 'drop.log'
            self.assertEqual(macos_app.drop_log_path(), expected)

    def test_drop_log_path_fallback(self):
        with mock.patch.object(macos_app.sys, 'platform', 'linux'):
            expected = Path.home() / '.pluginconverter' / 'drop.log'
            self.assertEqual(macos_app.drop_log_path(), expected)

    def test_resource_path_finds_repo_file(self):
        self.assertEqual(macos_app.resource_path('README.md'), REPO / 'README.md')

    def test_resource_path_prefers_meipass(self):
        with mock.patch.object(macos_app.sys, '_MEIPASS', str(REPO), create=True):
            self.assertEqual(macos_app.resource_path('README.md'), REPO / 'README.md')

    def test_resource_path_missing_does_not_raise(self):
        result = macos_app.resource_path('definitely-missing-resource-xyz.txt')
        self.assertIsInstance(result, Path)

    def test_idle_delay_gives_launch_drops_time_to_arrive(self):
        self.assertGreaterEqual(macos_app.IDLE_MS, 1000)
        self.assertLessEqual(macos_app.IDLE_MS, 1200)


class QueueStateTests(unittest.TestCase):
    def test_add_next_finish_and_dedupe(self):
        queue = macos_app.QueueState()
        self.assertTrue(queue.add('First.flp'))
        self.assertFalse(queue.add('First.flp'))
        self.assertFalse(queue.add('./First.flp'))
        self.assertTrue(queue.add('Second.flp'))
        self.assertEqual(len(queue), 2)
        self.assertEqual(queue.pending(), [Path('First.flp'), Path('Second.flp')])

        self.assertEqual(queue.next(), Path('First.flp'))
        self.assertFalse(queue.add('First.flp'))
        self.assertTrue(queue.finish(Path('Second.flp')) is False)
        self.assertTrue(queue.finish())
        self.assertEqual(queue.next(), Path('Second.flp'))
        queue.finish()
        self.assertIsNone(queue.next())

        self.assertTrue(queue.add('First.flp'))
        self.assertFalse(queue.add('First.flp'))
        self.assertEqual(len(queue), 1)

    def test_empty_queue(self):
        queue = macos_app.QueueState()
        self.assertIsNone(queue.next())
        self.assertEqual(queue.pending(), [])
        self.assertFalse(queue.finish())


class DropModeTests(unittest.TestCase):
    def test_cold_drop_stays_silent(self):
        mode = macos_app.DropMode()
        self.assertEqual(mode.show_if_idle(), 'window')
        self.assertEqual(mode.on_open_document('/Projects/First.flp'), 'silent_no_window')
        self.assertTrue(mode.drop_seen)
        self.assertEqual(mode.show_if_idle(), 'silent')

    def test_drop_on_empty_untouched_window_closes_it(self):
        mode = macos_app.DropMode()
        mode.window_exists = True
        mode.project_loaded = False
        mode.window_touched = False
        self.assertEqual(mode.on_open_document('/Projects/First.flp'), 'close_window_and_silent')

    def test_drop_while_project_loaded_stays_in_background(self):
        mode = macos_app.DropMode()
        mode.window_exists = True
        mode.project_loaded = True
        mode.window_touched = True
        self.assertEqual(mode.on_open_document('/Projects/Second.flp'), 'background_silent')
        self.assertTrue(mode.project_loaded)

    def test_drop_on_touched_empty_window_stays_in_background(self):
        mode = macos_app.DropMode()
        mode.window_exists = True
        mode.window_touched = True
        self.assertEqual(mode.on_open_document('/Projects/Second.flp'), 'background_silent')

    def test_repeated_drop_while_active_is_a_duplicate(self):
        mode = macos_app.DropMode()
        self.assertEqual(mode.on_open_document('/Projects/First.flp'), 'silent_no_window')
        self.assertEqual(mode.on_open_document('/Projects/First.flp'), 'duplicate')
        mode.finish_drop('/Projects/First.flp')
        mode.window_exists = True
        self.assertEqual(mode.on_open_document('/Projects/First.flp'), 'close_window_and_silent')

    def test_show_if_idle_after_drop_is_silent(self):
        mode = macos_app.DropMode()
        mode.on_open_document('/Projects/First.flp')
        self.assertEqual(mode.show_if_idle(), 'silent')

    def test_reset_window_clears_window_flags(self):
        mode = macos_app.DropMode()
        mode.window_exists = True
        mode.project_loaded = True
        mode.window_touched = True
        mode.reset_window()
        self.assertFalse(mode.window_exists)
        self.assertFalse(mode.project_loaded)
        self.assertFalse(mode.window_touched)


class DropRunnerTests(unittest.TestCase):
    class FakePort:
        def __init__(self, receipt=None, error=None):
            self.receipt = receipt if receipt is not None else {}
            self.error = error
            self.calls = []

        def scan_local(self):
            self.calls.append('scan')
            return {'plugins': []}

        def relink_project(self, source, catalog, output, **kwargs):
            self.calls.append(('relink', source, catalog, output, kwargs))
            if self.error is not None:
                raise self.error
            return self.receipt

    def make_runner(self, port):
        runner = macos_app.DropRunner(log_path=Path('drop.log'), port_module=port,
                                      clock=lambda: '2026-01-01T00:00:00+00:00')
        lines = []
        runner._append = lambda block: lines.extend(block)
        return runner, lines

    def test_conversion_contract_and_ok_log(self):
        port = self.FakePort({'copy': 'Saved/First - VST3.flp', 'output': 'Saved/First - VST3.flp',
                              'changes': [{'format': 'VST3'}], 'skipped': [], 'missing': [],
                              'missing_count': 0})
        runner, lines = self.make_runner(port)
        ok, message = runner.convert(Path('First.flp'))
        self.assertTrue(ok)
        self.assertIn('Saved', message)
        self.assertEqual(port.calls[0], 'scan')
        _, source, catalog, output, kwargs = port.calls[1]
        self.assertEqual(source, Path('First.flp'))
        self.assertIsNone(output)
        self.assertEqual(kwargs, {'convert': True, 'try_installed': True, 'repair_paths': True,
                                  'target_format': 'auto', 'output_auto': True})
        self.assertIn('OK', lines)
        self.assertIn('Scanning this PC for installed plugins...', '\n'.join(lines))

    def test_no_change_still_succeeds(self):
        port = self.FakePort({'copy': None, 'missing': [], 'missing_count': 0, 'skipped': []})
        runner, lines = self.make_runner(port)
        ok, message = runner.convert(Path('First.flp'))
        self.assertTrue(ok)
        self.assertEqual(message, 'No compatible changes. No copy created.')
        self.assertIn('OK', lines)

    def test_missing_and_skipped_lines_are_logged(self):
        port = self.FakePort({
            'copy': 'Saved/First - VST3.flp',
            'changes': [{'format': 'VST3'}],
            'missing': [{'name': 'Echo', 'source_format': 'VST3', 'count': 2}],
            'missing_count': 2,
            'skipped': [{'name': 'Pad', 'format': 'CLAP', 'reason': 'No state accepted'}],
        })
        runner, lines = self.make_runner(port)
        ok, _message = runner.convert(Path('First.flp'))
        self.assertTrue(ok)
        text = '\n'.join(lines)
        self.assertIn('Missing plugins: 2', text)
        self.assertIn('Echo', text)
        self.assertIn('Skipped: Pad (CLAP)', text)
        self.assertIn('No state accepted', text)

    def test_failure_is_logged_and_never_raised(self):
        port = self.FakePort(error=RuntimeError('broken copy'))
        runner, lines = self.make_runner(port)
        ok, message = runner.convert(Path('First.flp'))
        self.assertFalse(ok)
        self.assertIn('FAILED', message)
        self.assertIn('broken copy', message)
        self.assertIn('FAILED: broken copy', lines)

    def test_run_converts_in_order(self):
        port = self.FakePort({'copy': 'Saved/First - VST3.flp', 'missing': [], 'missing_count': 0, 'skipped': []})
        runner, _lines = self.make_runner(port)
        self.assertTrue(runner.run([Path('First.flp'), Path('Second.flp')]))
        relinks = [call for call in port.calls if call != 'scan']
        self.assertEqual([call[1] for call in relinks], [Path('First.flp'), Path('Second.flp')])

    def test_note_writes_a_timestamped_line(self):
        runner, lines = self.make_runner(self.FakePort())
        runner.note('Unsupported or missing file (missing): /missing.flp')
        self.assertEqual(lines, ['[2026-01-01T00:00:00+00:00] Unsupported or missing file (missing): /missing.flp'])


class SourceHygieneTests(unittest.TestCase):
    def test_no_top_level_tkinter_import(self):
        source = (REPO / 'macos_app.py').read_text(encoding='utf-8')
        for number, line in enumerate(source.splitlines(), 1):
            self.assertFalse(line.startswith('import tkinter'),
                             f'line {number} imports tkinter at module level')
            self.assertFalse(line.startswith('from tkinter'),
                             f'line {number} imports tkinter at module level')


class MainDispatchTests(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = macos_app.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_version(self):
        code, out, err = self.run_main(['--version'])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), f'pluginconverter {VERSION}')
        self.assertEqual(err, '')

    def test_help_includes_app_and_cli_lines(self):
        code, out, _err = self.run_main(['--help'])
        self.assertEqual(code, 0)
        self.assertIn('macOS app: drop .flp, .fst or .zip on the app icon or pass paths', out)
        self.assertIn('--gui [PROJECT]', out)
        self.assertIn('export-saturn', out)

    def test_unknown_flag_exits_two(self):
        code, out, err = self.run_main(['--not-a-real-flag'])
        self.assertEqual(code, 2)
        self.assertIn('Unknown option', err)

    def test_worker_dispatch_precedes_tk(self):
        with mock.patch.object(macos_app, '_run_worker', return_value=0) as run_worker:
            self.assertEqual(macos_app.main(['--clap-worker']), 0)
        run_worker.assert_called_once_with('clap')

    def test_worker_import_error_exits_two(self):
        with mock.patch.object(macos_app.importlib, 'import_module', side_effect=ImportError('no module')):
            code, _out, err = self.run_main(['--clap-worker'])
        self.assertEqual(code, 2)
        self.assertIn('unavailable', err)

    def test_licenses_prints_copyright_line(self):
        code, out, err = self.run_main(['--licenses'])
        self.assertEqual(code, 0, err)
        self.assertIn('pluginconverter third-party notices', out)
        self.assertIn('Copyright (c) 2026 xqy2006', out)

    def test_self_test_text(self):
        self.assertEqual(macos_app.self_test_text(), f'self-test ok {VERSION}')

    def test_self_test_imports_tkinter_without_a_window(self):
        if importlib.util.find_spec('tkinter') is None:
            self.skipTest('tkinter is not installed')
        line = macos_app.self_test()
        self.assertIn('self-test ok', line)
        self.assertIn(VERSION, line)

    def test_main_self_test_prints_ok(self):
        if importlib.util.find_spec('tkinter') is None:
            self.skipTest('tkinter is not installed')
        code, out, err = self.run_main(['--self-test'])
        self.assertEqual(code, 0, err)
        self.assertIn('self-test ok', out)
        self.assertIn(VERSION, out)

    def test_no_arguments_off_macos_prints_help(self):
        with mock.patch.object(macos_app.sys, 'platform', 'linux'):
            code, out, _err = self.run_main([])
        self.assertEqual(code, 0)
        self.assertIn('macOS app:', out)

    def test_gui_unavailable_exits_two_on_macos(self):
        with mock.patch.object(macos_app.sys, 'platform', 'darwin'), \
                mock.patch.object(macos_app, '_tk_session', return_value=None):
            code, _out, err = self.run_main(['--gui'])
        self.assertEqual(code, 2)
        self.assertIn('desktop interface is unavailable', err)

    def test_idle_unavailable_exits_two_on_macos(self):
        with mock.patch.object(macos_app.sys, 'platform', 'darwin'), \
                mock.patch.object(macos_app, '_tk_session', return_value=None):
            code, _out, err = self.run_main([])
        self.assertEqual(code, 2)
        self.assertIn('desktop interface is unavailable', err)

    def test_cli_subcommand_goes_to_port(self):
        with mock.patch.object(macos_app, '_run_port', return_value=0) as run_port:
            self.assertEqual(macos_app.main(['inspect', 'song.flp']), 0)
        run_port.assert_called_once_with(['inspect', 'song.flp'])

    def test_menu_goes_to_console_menu(self):
        with mock.patch.object(macos_app, '_run_menu', return_value=0) as run_menu:
            self.assertEqual(macos_app.main(['--menu']), 0)
        run_menu.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
