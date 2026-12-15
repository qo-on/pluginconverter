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

    def test_no_conversion_means_no_path_only_copy_or_export(self):
        self.project.write_bytes(synthetic_flp(saved(clean(VST3) | {53: STATE})))
        before = set(self.project.parent.iterdir())
        status, log, errors, scans = self.launch(self.project)
        self.assertEqual((status, errors, scans), (0, '', 1))
        self.assertIn('No copy created', log)
        self.assertEqual(set(self.project.parent.iterdir()), before)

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
