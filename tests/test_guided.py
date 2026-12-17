import io
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import windows_console as console
from test_convert import au, records
from test_flp_events import CLAP, VST3, wrapper_events, wrapper_payload
from test_mixed import clean, saved, stub
from test_pluginconverter import synthetic_flp
from test_vst3_preset import STATE


class GuidedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.project = root / 'Demo.flp'
        self.project.write_bytes(synthetic_flp(wrapper_events(wrapper_payload(VST3))))
        self.binary = root / 'Echo.vst3'
        self.binary.touch()
        self.catalog = {'plugins': [dict(format='VST3', name='Echo', binary_path=str(self.binary),
            binary_exists=True, plugin_id='00112233445566778899AABBCCDDEEFF', plugin_id_namespace='VST3 CID')],
            'warnings': []}
        self.output = root / 'Demo - relinked.flp'

    def review(self, answer):
        with (patch.object(console, 'default_database', return_value=None),
              patch.object(console.port, 'inventory_plugins', return_value=self.catalog),
              patch('builtins.input', side_effect=answer), redirect_stdout(io.StringIO()) as log):
            console.guided(self.project)
        return log.getvalue()

    def test_blank_confirmation_creates_no_copy(self):
        before = self.project.read_bytes()
        self.assertIn('Can relink', self.review(['']))
        self.assertFalse(self.output.exists())
        self.assertEqual(before, self.project.read_bytes())

    def test_new_numbered_copy_retains_existing_results(self):
        self.output.write_bytes(b'existing')
        self.review(['y'])
        self.assertEqual(self.output.read_bytes(), b'existing')
        new = self.output.with_name('Demo - relinked (2).flp')
        self.assertIn(str(self.binary).encode(), new.read_bytes())

    def test_source_changed_after_preview(self):
        def change(_):
            self.project.write_bytes(b'different')
            return 'y'
        with self.assertRaisesRegex(ValueError, 'changed during review'):
            self.review(change)
        self.assertFalse(self.output.exists())

    def launch(self, *args, answers=None):
        with (patch.object(sys, 'argv', ['pluginconverter.exe', *map(str, args)]),
              patch.object(console.port, 'scan_local', return_value=self.catalog) as scan,
              patch('builtins.input', side_effect=answers if answers is not None else AssertionError('Prompt on drop')),
              redirect_stdout(io.StringIO()) as log, redirect_stderr(io.StringIO()) as errors):
            result = console.main()
        return result, log.getvalue(), errors.getvalue(), scan.call_count

    def install(self):
        target = self.catalog['plugins'][0]
        target.update(role='Effects', vendor='Acme', source_metadata=str(self.binary.with_suffix('.nfo')),
                      plugin_id='ABCDEF01-9182-FAEB-4163-6D654563686F')
        fields = clean(VST3) | {52: UUID(target['plugin_id']).bytes_le, 55: str(self.binary).encode()}
        self.binary.with_suffix('.fst').write_bytes(synthetic_flp(stub(fields)))
        return fields | {55: b'/Mac/Echo.vst3', 53: STATE}

    def test_drop_converts_every_compatible_instance_only(self):
        existing = self.install()
        source = self.project.with_suffix('.zip')
        first = clean(CLAP) | {53: bytes(4) + b'first'}
        second = au(b'second', b'Acme', b'aufx', b'Echo', b'Echo')
        rejected = first | {53: bytes(4) + b'third'}
        with zipfile.ZipFile(source, 'x') as archive:
            archive.writestr('mix.flp', synthetic_flp(b''.join(map(saved, (first, second, rejected, existing)))))
            archive.writestr('sample.wav', b'untouched')
        original = source.read_bytes()
        previous = source.with_name('Demo - VST3.zip')
        previous.write_bytes(b'previous')
        files = set(source.parent.iterdir())

        def probe(path, cid, comp, cont):
            return (b'default' if comp == b'third' else comp), cont, [123]

        with patch.object(console.port.preset_transfer, 'readback', side_effect=probe) as worker:
            status, text, error, scans = self.launch(source)
        self.assertEqual((status, error, scans, worker.call_count), (0, '', 1, 3))
        self.assertIn('Converted 2', text)
        self.assertIn('unchanged', text)
        for word in ('Saturn', 'Export', 'Choose an action', 'Press Enter', 'relink'):
            self.assertNotIn(word, text)
        dest = source.with_name('Demo - VST3 (2).zip')
        self.assertEqual(set(source.parent.iterdir()) - files, {dest})
        one, two, skipped, other = records(dest)
        self.assertEqual([console.port.vst3_preset._sections(w.fields[53])[0] for w in (one, two)],
                         [b'first', b'second'])
        self.assertEqual(skipped.fields, rejected)
        self.assertEqual({k: v for k, v in other.fields.items() if k != 55},
                         {k: v for k, v in existing.items() if k != 55})
        self.assertEqual(other.fields[55], str(self.binary).encode())
        self.assertEqual(previous.read_bytes(), b'previous')
        self.assertEqual(source.read_bytes(), original)
        with zipfile.ZipFile(dest) as archive:
            self.assertEqual(archive.read('sample.wav'), b'untouched')

    def test_path_only_drop_writes_relinked_copy(self):
        self.project.write_bytes(synthetic_flp(saved(clean(VST3) | {53: STATE})))
        before = self.project.read_bytes()
        status, log, errors, scans = self.launch(self.project)
        self.assertEqual((status, errors, scans), (0, '', 1))
        self.assertIn('Repaired 1 plugin path(s)', log)
        self.assertIn('Demo - relinked.flp', log)
        self.assertEqual(self.project.read_bytes(), before)
        self.assertTrue(self.output.exists())
        self.assertIn(str(self.binary).encode(), self.output.read_bytes())

    def test_distinct_non_latin_product_names_do_not_match(self):
        self.install()
        target = self.catalog['plugins'][0]
        target['name'] = 'Эхо 2'
        fields = clean(VST3) | {52: UUID(target['plugin_id']).bytes_le, 54: target['name'].encode(),
                                55: str(self.binary).encode()}
        self.binary.with_suffix('.fst').write_bytes(synthetic_flp(stub(fields)))
        source = clean(CLAP) | {53: bytes(4) + b'preset', 54: 'Синтезатор 2'.encode()}
        self.project.write_bytes(synthetic_flp(saved(source)))
        with patch.object(console.port.preset_transfer, 'readback') as worker:
            self.assertIn('No copy created', self.launch(self.project)[1])
            worker.assert_not_called()

    def test_embedded_presets_share_an_installed_class_but_keep_instance_settings(self):
        target = self.install()
        streams = (b'first instance', b'second instance')
        states = []
        for processor in streams:
            state = console.port.vst3_preset.state_bytes(processor, b'editor', [7])
            self.project.write_bytes(synthetic_flp(saved(target | {53: state})))
            preset, _ = console.port.vst3_preset.export_vst3(records(self.project)[0])
            states.append(saved(clean(CLAP) | {53: bytes(4) + preset}))
        self.project.write_bytes(synthetic_flp(b''.join(states)))
        with patch.object(console.port.preset_transfer, 'readback', side_effect=lambda p, cid, c, e: (c, e, [7])):
            self.assertEqual(self.launch(self.project)[0], 0)
        result = records(self.project.with_name('Demo - VST3.flp'))
        self.assertEqual([console.port.vst3_preset._sections(w.fields[53]) for w in result],
                         [(processor, b'editor', 1) for processor in streams])

    def test_drop_multiple_with_bad_file_continues_and_rescans(self):
        self.install()
        payload = synthetic_flp(saved(clean(CLAP) | {53: bytes(4) + b'settings'}))
        self.project.write_bytes(payload)
        preset = self.project.with_name('Дубль 2.FST')
        preset.write_bytes(payload)
        invalid = self.project.with_name('damaged.flp')
        invalid.write_bytes(b'truncated')
        with patch.object(console.port.preset_transfer, 'readback', return_value=(b'settings', b'', [3])):
            status, text, errors, scans = self.launch(self.project, invalid, preset)
        self.assertEqual((status, scans), (2, 3))
        self.assertIn(invalid.name, errors)
        self.assertEqual(text.count('Converted 1'), 2)
        for src in (self.project, preset):
            self.assertEqual(records(src.with_name(src.stem + ' - VST3' + src.suffix))[0].format, 'VST3')

    def test_double_click_no_action_until_chosen_and_cancel(self):
        status, text, errors, scans = self.launch('--menu', answers=['bad', '1', '', '0'])
        self.assertEqual((status, errors, scans), (0, '', 0))
        self.assertIn('Choose a number', text)
        self.assertNotIn('Saturn', text)
        self.assertEqual(self.launch('--menu', answers=[EOFError()])[0], 0)
        self.assertEqual(self.launch('--menu', answers=[KeyboardInterrupt()])[0], 1)

    def test_double_click_convert_and_manual_choices(self):
        self.install()
        self.project.write_bytes(synthetic_flp(saved(clean(CLAP) | {53: bytes(4) + b'echo'})))
        with patch.object(console.port.preset_transfer, 'readback', return_value=(b'echo', b'', [7])) as worker:
            status, text, errors, scans = self.launch('--menu', answers=['5', str(self.project), 'n', '1', f'"{self.project}"', '0'])
        self.assertEqual((status, errors, scans, worker.call_count), (0, '', 2, 1))
        self.assertIn('No eligible changes selected', text)
        self.assertIn('Converted 1', text)

    def test_menu_review_path_repair_and_export_are_independent(self):
        self.project.write_bytes(synthetic_flp(saved(clean(VST3) | {53: STATE})))
        name = str(self.project)
        with patch.object(console, 'default_database', return_value=None), patch.object(console.port.preset_transfer, 'readback') as worker:
            status, text, errors, scans = self.launch('--menu', answers=['2', 'missing.flp', '2', name, '3', name, '4', name, '0'])
        self.assertEqual((status, errors, scans), (0, '', 2))
        worker.assert_not_called()
        self.assertIn('Could not finish', text)
        self.assertIn('Review complete', text)
        self.assertIn('Repaired 1', text)
        self.assertIn('Saved 1 presets', text)
        self.assertEqual(records(self.output)[0].path, str(self.binary))
        preset, = self.project.parent.rglob('*.vstpreset')
        self.assertEqual(preset.read_bytes(), console.port.vst3_preset.export_vst3(records(self.project)[0])[0])

    def test_cli_and_worker_commands_bypass_menu(self):
        with patch.object(console.port, 'main', return_value=7) as main:
            self.assertEqual(self.launch('convert', self.project, '-o', self.output)[0], 7)
            main.assert_called_once_with(['convert', str(self.project), '-o', str(self.output)])
            self.assertEqual(self.launch('--vst3-worker')[0], 7)
            main.assert_called_with(['--vst3-worker'])


class GuidedPlanContractTests(unittest.TestCase):
    """guided() against a hand-built plan v2: wrapped reviewed entries, prompts and suffixes."""

    def setUp(self):
        self.project = Path('Demo.flp')
        self.catalog = {'plugins': [], 'warnings': []}
        self.report = {'projects_found': 1, 'projects': [{
            'event_stream': {'byte_identical_round_trip': True},
            'flp_sha256': 'a' * 64,
            'native_plugins': [],
        }]}

    def option(self, mode='installed_vst3', format='VST3'):
        return {'mode': mode, 'binary_path': '/Plugins/Echo.vst3', 'cid': 'CID', 'format': format}

    def job(self, event, action, status, target_format=None, option=None, requires_readback=False):
        wrapper = {'event_index': event, 'role': 'Effects', 'wrapper_version': 12}
        return {'source_plugin': 'Echo', 'source_format': 'CLAP', 'source_path': '/Mac/Echo.clap',
                'status': status, 'reason': f'{status} reason', 'action': action,
                'target_format': target_format, 'target_candidates': [option] if option else [],
                'requires_readback': requires_readback, 'wrapper': wrapper}

    def run_guided(self, jobs, answers, receipt=None):
        counts = {}
        for job in jobs:
            counts[job['status']] = counts.get(job['status'], 0) + 1
        plan = {'plan_version': 2, 'jobs': jobs, 'status_counts': counts}
        receipt = receipt or {'skipped': [], 'format_changes': 1,
                              'copy': {'output': 'C:/x/Demo.flp'}, 'output': 'C:/x/Demo.flp'}
        with (patch.object(console, 'check_project'),
              patch.object(console, 'default_database', return_value=None),
              patch.object(console.port, 'scan_local', return_value=self.catalog),
              patch.object(console.port, 'report_for', return_value=self.report),
              patch.object(console.port, 'conversion_plan', return_value=plan),
              patch.object(console.port, 'relink_project', return_value=receipt) as relink,
              patch('builtins.input', side_effect=answers),
              redirect_stdout(io.StringIO()) as out):
            console.guided(self.project)
        return out.getvalue(), relink

    def test_offline_conversion_reviews_wrapped_option_and_uses_vst3_suffix(self):
        option = self.option('saturn_2', 'VST3')
        job = self.job(5, 'convert', 'conversion_available', 'VST3', option)
        receipt = {'skipped': [], 'format_changes': 1,
                   'copy': {'output': 'C:/x/Demo - VST3.flp'}, 'output': 'C:/x/Demo - VST3.flp'}
        text, relink = self.run_guided([job], ['y', 'y'], receipt=receipt)
        self.assertIn('Can convert to VST3 with saved preset', text)
        self.assertEqual(relink.call_args.args[0], self.project)
        self.assertEqual(relink.call_args.args[1], self.catalog)
        self.assertEqual(relink.call_args.args[2].name, 'Demo - VST3.flp')
        kwargs = relink.call_args.kwargs
        self.assertEqual(kwargs['reviewed'], {5: {'option': option, 'target_format': 'VST3'}})
        self.assertTrue(kwargs['convert'])
        self.assertFalse(kwargs['try_installed'])
        self.assertFalse(kwargs['embed_auto_tune'])
        self.assertEqual(kwargs['target_format'], 'auto')
        self.assertEqual(kwargs['expected_flp'], 'a' * 64)
        self.assertIn('Saved C:/x/Demo - VST3.flp. Format changes: 1.', text)

    def test_probe_conversion_asks_for_readback_and_wraps_target_format(self):
        option = self.option('installed_clap', 'CLAP')
        job = self.job(6, 'convert', 'state_test_required', 'CLAP', option, requires_readback=True)
        text, relink = self.run_guided([job], ['y', 'y'])
        self.assertIn('Test preset with installed plugin and convert to CLAP', text)
        self.assertEqual(relink.call_args.args[2].name, 'Demo - CLAP.flp')
        kwargs = relink.call_args.kwargs
        self.assertEqual(kwargs['reviewed'], {6: {'option': option, 'target_format': 'CLAP'}})
        self.assertTrue(kwargs['try_installed'])
        self.assertTrue(kwargs['convert'])
        self.assertFalse(kwargs['embed_auto_tune'])

    def test_mixed_target_formats_use_converted_suffix(self):
        option_vst3 = self.option('installed_vst3', 'VST3')
        option_clap = self.option('installed_clap', 'CLAP')
        jobs = [self.job(5, 'convert', 'state_test_required', 'VST3', option_vst3, requires_readback=True),
                self.job(6, 'convert', 'state_test_required', 'CLAP', option_clap, requires_readback=True)]
        text, relink = self.run_guided(jobs, ['y', 'y'])
        self.assertEqual(relink.call_args.args[2].name, 'Demo - converted.flp')
        reviewed = relink.call_args.kwargs['reviewed']
        self.assertEqual(reviewed[5]['target_format'], 'VST3')
        self.assertEqual(reviewed[6]['target_format'], 'CLAP')

    def test_declined_probe_creates_no_copy(self):
        option = self.option('installed_vst3', 'VST3')
        job = self.job(5, 'convert', 'state_test_required', 'VST3', option, requires_readback=True)
        text, relink = self.run_guided([job], ['n'])
        relink.assert_not_called()
        self.assertIn('No eligible changes selected. No project copy created.', text)

    def test_relink_only_uses_relinked_suffix_and_empty_reviewed(self):
        job = self.job(5, 'relink', 'relink_available')
        text, relink = self.run_guided([job], ['y'])
        self.assertIn('Can relink', text)
        self.assertEqual(relink.call_args.args[2].name, 'Demo - relinked.flp')
        kwargs = relink.call_args.kwargs
        self.assertEqual(kwargs['reviewed'], {})
        self.assertFalse(kwargs['convert'])
        self.assertFalse(kwargs['try_installed'])

    def test_conversion_with_relink_keeps_format_suffix(self):
        option = self.option('saturn_2', 'VST3')
        jobs = [self.job(5, 'convert', 'conversion_available', 'VST3', option),
                self.job(6, 'relink', 'relink_available')]
        text, relink = self.run_guided(jobs, ['y', 'y'])
        self.assertEqual(relink.call_args.args[2].name, 'Demo - VST3.flp')
        self.assertEqual(relink.call_args.kwargs['reviewed'],
                         {5: {'option': option, 'target_format': 'VST3'}})
        self.assertTrue(relink.call_args.kwargs['convert'])

    def test_auto_tune_embedding_is_offline_embeddable(self):
        option = self.option('installed_vst3', 'VST3')
        option['can_embed_auto_tune'] = True
        job = self.job(5, 'convert', 'state_test_required', 'VST3', option, requires_readback=True)
        text, relink = self.run_guided([job], ['y', 'y'])
        self.assertIn('Experimental Auto-Tune Pro AU transfer', text)
        self.assertIn('This skips the installed plugin readback test.', text)
        kwargs = relink.call_args.kwargs
        self.assertEqual(kwargs['reviewed'], {5: {'option': option, 'target_format': 'VST3'}})
        self.assertTrue(kwargs['embed_auto_tune'])
        self.assertFalse(kwargs['try_installed'])

    def test_output_suffix_precedence(self):
        suffix = console._output_suffix
        self.assertEqual(suffix({'VST3'}), ' - VST3')
        self.assertEqual(suffix({'CLAP'}), ' - CLAP')
        self.assertEqual(suffix({'AU'}), ' - AU')
        self.assertEqual(suffix({'VST3', 'CLAP'}), ' - converted')
        self.assertEqual(suffix(set(), relink=True), ' - relinked')
        self.assertEqual(suffix(set(), templates=True), ' - replacements')
        self.assertEqual(suffix(set()), '')
        self.assertEqual(suffix({'VST3'}, relink=True, templates=True), ' - VST3')


class MenuContractTests(unittest.TestCase):
    def test_menu_text_and_choice_one_calls_convert_project(self):
        calls = []
        with (patch('builtins.input', side_effect=['1', 'Demo.flp', '0']),
              patch.object(console, 'convert_project', side_effect=calls.append) as convert,
              redirect_stdout(io.StringIO()) as out):
            self.assertEqual(console.menu(), 0)
        text = out.getvalue()
        self.assertIn(f'pluginconverter {console.port.VERSION}  |  FL Studio projects', text)
        self.assertIn('1  Convert compatible instances to installed formats and repair plugin paths', text)
        self.assertIn('2  Review plugin matches without saving', text)
        self.assertIn('3  Repair paths without changing formats', text)
        self.assertIn('4  Export saved VST3 presets', text)
        self.assertIn('5  Choose conversions and replacements manually', text)
        self.assertIn('0  Exit', text)
        self.assertIn('Conversion can run installed plugins. Use trusted projects and plugins only.', text)
        convert.assert_called_once()
        self.assertEqual(calls[0].name, 'Demo.flp')


if __name__ == '__main__':
    unittest.main()