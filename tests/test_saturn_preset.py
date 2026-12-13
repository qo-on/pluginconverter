import json
import struct
import tempfile
import unittest
from pathlib import Path

from pluginconverter import export_saturn, conversion_plan, report_for, relink_project, parse_stream, parse_flp_container
import flp_events
from test_flp_events import CLAP, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp


class SaturnExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source, self.template, self.output = root/'song.flp', root/'Default.ffp', root/'result.ffp'
        self.header = struct.pack('<4sII', b'FS2a', 4, 951)
        self.tail = struct.pack('<4sII', b'CuSV', 1, 0)
        self.template.write_bytes(self.header + bytes(3804) + self.tail)
        self.values = struct.pack('<951f', *range(951))
        self.state = (struct.pack('<I4sII', 0, b'FFBS', 1, 951) + self.values
                      + struct.pack('<4sII', b'FS2a', 3, 4) + b'Test'
                      + struct.pack('<iIII4sIII', -1, 1, 0, 1, b'CuSV', 1, 1, 14)
                      + b'_PerTrackIndex\x02\0\0\0-1')

    def project(self, state, count=1):
        fields = CLAP | {53: state, 54: b'Saturn 2', 56: b'FabFilter',
                         58: b'com.FabFilter.preset-discovery.Saturn.2'}
        self.source.write_bytes(synthetic_flp(wrapper_events(wrapper_payload(fields))*count))

    def test_explicit_record_and_preservation(self):
        self.project(self.state, 2)
        with self.assertRaises(ValueError):
            export_saturn(self.source, self.template, self.output)
        receipt = export_saturn(self.source, self.template, self.output, 5)
        self.assertEqual(receipt['changed_from_template'], 950)
        self.assertEqual(self.output.read_bytes(), self.header + self.values + self.tail)
        with self.assertRaises(FileExistsError):
            export_saturn(self.source, self.template, self.output, 5)

    def test_unknown_state_or_template_is_rejected(self):
        for state in (b'FFBS', self.state[:-1], self.state + b'unknown',
                      self.state[:16] + struct.pack('<f', float('nan')) + self.state[20:]):
            self.project(state)
            with self.assertRaises(ValueError):
                export_saturn(self.source, self.template, self.output)
            self.assertFalse(self.output.exists())
        self.project(self.state)
        self.template.write_bytes(self.header + bytes(3804))
        with self.assertRaises(ValueError):
            export_saturn(self.source, self.template, self.output)
        self.assertFalse(self.output.exists())

    def test_vstpreset_directory_and_controller(self):
        self.project(self.state)
        output = self.output.with_suffix('.vstpreset')
        export_saturn(self.source, None, output)
        data = output.read_bytes()
        self.assertEqual(data[:8], b'VST3\x01\0\0\0')
        self.assertEqual(data[8:40], b'8D067533D8A0491DBAA36C064C6ABBFB')
        directory, = struct.unpack_from('<Q', data, 40)
        self.assertEqual(data[directory:directory+8], b'List\x02\0\0\0')
        self.assertEqual(struct.unpack_from('<4sQQ', data, directory+8), (b'Comp', 48, 3828))
        self.assertEqual(struct.unpack_from('<4sQQ', data, directory+28), (b'Cont', 3876, directory-3876))
        self.assertEqual(data[48:3864], self.state[4:3820])
        self.assertEqual(data[3876:directory-12], self.state[3820:])
        self.assertEqual(data[directory-12:directory], b'FFed' + bytes(8))

    def test_plan_reports_preset_only_for_matching_target_id(self):
        self.project(self.state)
        report = report_for(self.source)
        ref = next(r for r in report['projects'][0]['references'] if r['wrapper'])
        candidate = dict(format='VST3', format_change=True, binary_exists=True, plugin_id_namespace='VST3 CID',
                         plugin_id='8D067533D8A0491DBAA36C064C6ABBFB')
        ref['target_candidates'] = [candidate]
        job = next(j for j in conversion_plan(report, 'VST3')['jobs'] if j['wrapper'])
        self.assertEqual(job['status'], 'preset_export_available')
        self.assertFalse(job['conversion_ready'])
        candidate['plugin_id'] = 'A'*32
        job = next(j for j in conversion_plan(report, 'VST3')['jobs'] if j['wrapper'])
        self.assertEqual(job['status'], 'blocked_unknown_state')

    def test_mapping_uses_verified_cid_even_if_product_name_differs(self):
        self.project(self.state)
        catalog = self.source.with_suffix('.json')
        entry = dict(name='Different', format='VST3', plugin_id_namespace='VST3 CID',
                     plugin_id='8D067533D8A0491DBAA36C064C6ABBFB')
        for present, expected in ((True, 'preset_export_available'), (False, 'target_binary_missing')):
            entries = [entry | {'binary_exists': present}, entry | {'name': 'Echo', 'plugin_id': 'F'*32}]
            catalog.write_text(json.dumps({'plugins': entries}), encoding='utf-8')
            job, = conversion_plan(report_for(self.source, catalog), 'VST3')['jobs']
            self.assertEqual(job['status'], expected)
            self.assertEqual(len(job['target_candidates']), 1)
            self.assertFalse(job['requires_manual_identity_review'])
            self.assertEqual(job['readiness_gates']['plugin_identity']['status'], 'mapped_preset_class')
            self.assertEqual(job['readiness_gates']['state_translation']['status'], 'preset_only')

    def test_opt_in_embeds_verified_preset_sections_in_the_project(self):
        self.project(self.state)
        binary = self.source.with_suffix('.vst3')
        binary.touch()
        catalog = self.source.with_suffix('.json')
        entry = dict(name='Saturn 2', format='VST3', plugin_id_namespace='VST3 CID', binary_exists=True,
                     binary_path=str(binary), plugin_id='8D067533D8A0491DBAA36C064C6ABBFB')
        output = self.source.with_name('converted.flp')
        original = self.source.read_bytes()
        for choices in ([], [entry, entry], [entry | {'plugin_id': 'A'*32}], [entry | {'binary_exists': False}]):
            catalog.write_text(json.dumps({'plugins': choices}), encoding='utf-8')
            with self.assertRaises(ValueError):
                relink_project(self.source, catalog, output, convert_saturn=True)
            self.assertFalse(output.exists())
        catalog.write_text(json.dumps({'plugins': [entry]}), encoding='utf-8')
        with self.assertRaises(ValueError):
            relink_project(self.source, catalog, output)
        receipt = relink_project(self.source, catalog, output, convert_saturn=True)
        self.assertEqual(receipt['format_changes'], 1)
        self.assertEqual(self.source.read_bytes(), original)
        converted, = flp_events.wrappers(parse_stream(parse_flp_container(output.read_bytes())))
        self.assertEqual(converted.format, 'VST3')
        self.assertEqual(converted.path, str(binary))
        self.assertNotIn(58, converted.fields)
        self.assertEqual(converted.identifier.replace('-', ''), entry['plugin_id'])
        state = converted.fields[53]
        at = 80
        chunks = {}
        while at < len(state):
            key, size = struct.unpack_from('<IQ', state, at)
            chunks[key] = state[at+12:at+12+size]
            at += 12 + size
        self.assertEqual(at, len(state))
        self.assertEqual(chunks[3][12:3816], self.values)
        self.assertEqual(chunks[2][:-12], self.state[3820:])
        self.assertEqual(struct.unpack('<1089I', chunks[4]), (1088, *range(951), *range(0x40000000, 0x40000089)))
