import io
import json
import struct
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import flp_events as flp
import pluginconverter as port
import windows_console as console
from test_flp_events import VST3, CLAP, variable, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp
from test_vst3_preset import STATE


def clean(fields):
    return {key: value for key, value in fields.items() if key != 901}


def saved(fields):
    return wrapper_events(wrapper_payload(fields))


def stub(fields):
    fields = {k: v for k, v in clean(fields).items() if k != 53}
    payload = bytes([8]) + wrapper_payload(fields)[1:]
    return (variable(201, 'Fruity Wrapper\0'.encode('utf-16le')) + variable(212, bytes(52))
            + variable(203, b'Label') + variable(213, payload))


class MixedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / 'Plugin database'
        self.source = self.root / 'Source.flp'
        self.output = self.root / 'Copy.flp'
        self.fx = clean(VST3) | {53: STATE, 2: b'old host'}
        self.instrument = {k: v for k, v in clean(VST3).items() if k != 52}
        self.instrument.update({50: struct.pack('<4I', 4, 0, 0, 0), 51: b'1ohE', 55: b'/Mac/Echo.vst'})
        self.clap = clean(CLAP) | {2: b'receiving host'}
        self.source.write_bytes(synthetic_flp(saved(self.fx) + saved(self.instrument) + saved(self.clap)))
        self.paths = []
        for fmt, role, suffix, fields, meta in [
                ('VST3', 'Effects', '.vst3', self.fx, 'ps_file_guid_0=00112233445566778899AABBCCDDEEFF'),
                ('VST', 'Generators', '.dll', self.instrument, f"ps_file_magic_0={int.from_bytes(b'Eho1', 'big')}"),
                ('CLAP', 'Effects', '.clap', self.clap, '')]:
            binary = self.root / ('Echo' + suffix)
            self.paths.append(str(binary))
            binary.touch()
            info = self.db / 'Installed' / role / fmt / 'Echo.nfo'
            info.parent.mkdir(parents=True)
            info.write_text(f'ps_name=Echo\nps_file_filename_0={binary}\nps_file_vendorname_0=Acme\n'
                            f'ps_file_plugclass_0={fields[50][0]}\n{meta}', encoding='utf-8')
            info.with_suffix('.fst').write_bytes(synthetic_flp(stub(fields | {55: str(binary).encode()})))
        with patch.object(port, 'standard_plugin_roots', return_value=[]):
            self.catalog = port.inventory_plugins(database=self.db)

    def test_mixed_catalog_uses_identifiers_and_preserves_every_state(self):
        self.assertEqual(port.coverage(self.catalog)['status_counts'], {'verified_identity': 3})
        report = port.report_for(self.source, catalog=self.catalog)
        self.assertEqual(port.conversion_plan(report, 'auto')['status_counts'], {'relink_available': 3})
        receipt = port.relink_project(self.source, self.catalog, self.output)
        self.assertEqual(receipt['format_changes'], 0)
        expected = b''.join(saved(fields | {55: path.encode()}) for fields, path in
                            zip((self.fx, self.instrument, self.clap), self.paths))
        self.assertEqual(self.output.read_bytes(), synthetic_flp(expected))
        after = port.report_for(self.output, catalog=self.catalog)
        self.assertEqual(port.conversion_plan(after, 'auto')['status_counts'], {'already_linked': 3})

    def test_fourcc_alone_or_wrong_role_never_relinks(self):
        self.source.write_bytes(synthetic_flp(saved(self.instrument)))
        entry = next(item for item in self.catalog['plugins'] if item['format'] == 'VST2')
        for mismatch in ({'vendor': 'Other'}, {'plugin_name': 'Another'}, {'role': 'Effects'},
                         {'plugin_id': '00000000'}, {'plugin_id_namespace': None}):
            with self.assertRaises(ValueError):
                port.relink_project(self.source, {'plugins': [entry | mismatch]}, self.output)
        self.assertFalse(self.output.exists())

    def test_fst_without_state_allows_path_only(self):
        source, output = self.source.with_suffix('.fst'), self.output.with_suffix('.fst')
        source.write_bytes(synthetic_flp(stub(self.instrument)))
        port.relink_project(source, self.catalog, output)
        self.assertEqual(output.read_bytes(), synthetic_flp(stub(self.instrument | {55: self.paths[1].encode()})))
        with self.assertRaises(ValueError):
            port.checked_template(output, self.catalog)

    def test_instrument_class_eight(self):
        synth = self.fx | {50: struct.pack('<4I', 8, 0, 0, 0)}
        self.source.write_bytes(synthetic_flp(saved(synth)))
        vst3 = next(row for row in self.catalog['plugins'] if row['format'] == 'VST3')
        with self.assertRaises(ValueError):
            port.relink_project(self.source, self.catalog, self.output)
        port.relink_project(self.source, {'plugins': [vst3 | {'role': 'Generators'}]}, self.output)
        self.assertEqual(self.output.read_bytes(), synthetic_flp(saved(synth | {55: self.paths[0].encode()})))

    def test_substitute_chooses_explicit_settings_preserving_receiving_host(self):
        template = self.root / 'Replacement.fst'
        template.write_bytes(synthetic_flp(saved(self.fx)))
        self.source.write_bytes(synthetic_flp(saved(self.clap)))
        before = self.source.read_bytes()
        receipt = port.relink_project(self.source, self.catalog, self.output, templates={5: template})
        self.assertFalse(receipt['changes'][0]['original_settings_transferred'])
        self.assertEqual(receipt['format_changes'], 1)
        record, = flp.wrappers(port.parse_stream(port.parse_flp_container(self.output.read_bytes())))
        self.assertEqual(record.fields, self.fx | {2: self.clap[2], 55: self.paths[0].encode()})
        self.assertEqual(before, self.source.read_bytes())

    def test_substitute_with_vst2_template_keeps_exact_keyset(self):
        template = self.root / 'Replacement.fst'
        template.write_bytes(synthetic_flp(saved(self.instrument)))
        generator = self.clap | {50: struct.pack('<4I', 12, 0, 0, 0)}
        self.source.write_bytes(synthetic_flp(saved(generator)))
        before = self.source.read_bytes()
        receipt = port.relink_project(self.source, self.catalog, self.output, templates={5: template})
        self.assertFalse(receipt['changes'][0]['original_settings_transferred'])
        self.assertEqual(receipt['format_changes'], 1)
        record, = flp.wrappers(port.parse_stream(port.parse_flp_container(self.output.read_bytes())))
        self.assertEqual(record.format, 'VST2')
        self.assertEqual(record.fields, self.instrument | {2: generator[2], 55: self.paths[1].encode()})
        self.assertEqual(before, self.source.read_bytes())

    def test_substitute_rejects_unsafe_inputs_without_writing(self):
        template = self.root / 'Replacement.fst'
        self.source.write_bytes(synthetic_flp(saved(self.clap)))
        for event, payload in [(5, saved(self.instrument)), (5, saved(self.fx)*2), (5, stub(self.fx)),
                               (5, saved(self.fx | {53: b''})), (6, saved(self.fx)), (5, saved(VST3))]:
            template.write_bytes(synthetic_flp(payload))
            with self.assertRaises(ValueError):
                port.relink_project(self.source, self.catalog, self.output, templates={event: template})
            self.assertFalse(self.output.exists())

    def test_stale_export_and_overwrite_protection(self):
        output = self.root / 'Echo.vstpreset'
        with self.assertRaisesRegex(ValueError, 'changed'):
            port.export_vst3(self.source, output, 5, expected_flp='changed')
        port.export_vst3(self.source, output, 5)
        with self.assertRaises(FileExistsError):
            port.export_vst3(self.source, output, 5)

    def test_loose_binary_requires_confirmation_and_never_changes_class_or_state(self):
        self.source.write_bytes(synthetic_flp(saved(self.fx)))
        entry = dict(name='Echo', format='VST3', binary_exists=True, binary_path=self.paths[0])
        catalog = {'plugins': [entry]}
        with self.assertRaises(ValueError):
            port.relink_project(self.source, catalog, self.output)
        for blocked in ([entry, entry], [entry | {'plugin_id': 'unknown'}],
                        [entry | {'source_metadata': 'stale.nfo'}], [entry | {'binary_exists': False}]):
            with self.assertRaises(ValueError):
                port.relink_project(self.source, {'plugins': blocked}, self.output, confirmed_paths={5: self.paths[0]})
        result = port.relink_project(self.source, catalog, self.output, confirmed_paths={5: self.paths[0]})
        self.assertFalse(result['changes'][0]['identity_verified'])
        self.assertEqual(self.output.read_bytes(), synthetic_flp(saved(self.fx | {55: self.paths[0].encode()})))

    def test_template_changed_after_review(self):
        donor = self.root / 'Donor.fst'
        donor.write_bytes(synthetic_flp(saved(self.fx)))
        with self.assertRaisesRegex(ValueError, 'changed during review'):
            port.relink_project(self.source, self.catalog, self.output, templates={5: donor}, template_hashes={5: 'old'})
        self.assertFalse(self.output.exists())

    def test_project_open_rescans_and_detects_new_installations_without_setup(self):
        custom = self.root / 'Extra plugins'
        custom.mkdir()
        bundle = custom / 'Echo.vst3' / 'Contents' / 'Resources'
        self.source.write_bytes(synthetic_flp(saved(self.fx)))
        profile = self.root / 'profile'
        with (patch.object(port, 'user_data', return_value=profile),
              patch.object(port, 'standard_plugin_roots', side_effect=lambda: [(custom, False)]) as scan,
              patch.object(console, 'default_database', return_value=None),
              patch.object(port, 'default_database', return_value=None),
              patch.object(console.sys, 'stdin', io.StringIO()), redirect_stdout(io.StringIO())):
            with patch('builtins.input', side_effect=['', 'n']):
                console.guided(self.source)
            self.assertFalse((self.root / 'Source - relinked.flp').exists())
            bundle.mkdir(parents=True)
            (bundle / 'moduleinfo.json').write_text(json.dumps({'Classes': [
                {'Name': 'Echo', 'CID': '00112233445566778899AABBCCDDEEFF'}]}), encoding='utf-8')
            with patch('builtins.input', side_effect=['y', 'n']):
                console.guided(self.source)
            self.assertEqual(scan.call_count, 2)
            self.assertIn(str(custom / 'Echo.vst3').encode(), (self.root / 'Source - relinked.flp').read_bytes())
            (bundle / 'moduleinfo.json').unlink()
            self.assertIsNone(port.scan_local()['plugins'][0]['plugin_id'])
            self.assertFalse(profile.exists())
