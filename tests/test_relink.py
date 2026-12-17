import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import pluginconverter as port
from test_flp_events import VST3, CLAP, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp


class RelinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.source = root / 'mix.flp'
        self.output = root / 'result.flp'
        self.catalog = root / 'targets.json'
        self.binary = root / 'Echo.vst3'
        self.binary.touch()
        self.target = dict(name='Echo 2', format='VST3', plugin_id='00112233445566778899AABBCCDDEEFF',
                           plugin_id_namespace='VST3 CID', binary_path=str(self.binary), binary_exists=True)
        self.clap = wrapper_events(wrapper_payload(CLAP))
        self.trailer = b'JUNK\x03\0\0\0abc'
        self.data = synthetic_flp(wrapper_events(wrapper_payload(VST3)) + self.clap) + self.trailer
        self.source.write_bytes(self.data)

    def plan(self, entries):
        self.catalog.write_text(json.dumps({'plugins': entries}), encoding='utf-8')
        return port.conversion_plan(port.report_for(self.source, self.catalog), 'VST3')

    def test_class_match_overrides_name_and_preserves_all_other_bytes(self):
        plan = self.plan([self.target])
        self.assertEqual(plan['jobs'][0]['status'], 'relink_available')
        self.assertEqual(sum(job['status']=='relink_available' for job in plan['jobs']), 1)
        receipt = port.relink_project(self.source, self.catalog, self.output)
        self.assertEqual(len(receipt['changes']), 1)
        expected = wrapper_events(wrapper_payload(VST3 | {55: str(self.binary).encode()}))
        self.assertEqual(self.output.read_bytes(), synthetic_flp(expected + self.clap) + self.trailer)
        self.assertEqual(self.source.read_bytes(), self.data)
        with self.assertRaisesRegex(ValueError, 'No new paths'):
            port.relink_project(self.output, self.catalog, self.output.with_suffix('.new.flp'))

    def test_untrusted_or_unavailable_candidates_create_no_output(self):
        t = self.target | {'name': 'Echo'}
        for entries in ([], [t | {'plugin_id': '1'*32}], [t | {'plugin_id_namespace': None}],
                        [t | {'binary_exists': False}], [t | {'binary_exists': None}],
                        [t | {'binary_path': str(self.binary.parent / 'missing.vst3')}], [t | {'format': 'CLAP'}]):
            with self.subTest(entries=entries):
                self.assertFalse(any(j['status']=='relink_available' for j in self.plan(entries)['jobs']))
                with self.assertRaises(ValueError):
                    port.relink_project(self.source, self.catalog, self.output)
                self.assertFalse(self.output.exists())

    def test_identical_duplicate_entries_dedupe_to_one_target(self):
        t = self.target | {'name': 'Echo'}
        plan = self.plan([t, t])
        self.assertEqual(plan['jobs'][0]['status'], 'relink_available')
        self.assertEqual(plan['jobs'][0]['installed_candidates'],
                         [{'format': 'VST3', 'binary_path': str(self.binary),
                           'plugin_id': '00112233-4455-6677-8899-AABBCCDDEEFF'}])
        receipt = port.relink_project(self.source, self.catalog, self.output)
        self.assertEqual(len(receipt['changes']), 1)
        self.assertTrue(self.output.exists())

    def test_fl_database_identity_and_invalid_stream_fallback(self):
        target = self.target | {'plugin_id_namespace': None, 'source_metadata': 'Echo.nfo'}
        self.assertEqual(self.plan([target])['jobs'][0]['status'], 'relink_available')
        self.source.write_bytes(synthetic_flp(b'\xff\x80'))
        project = port.report_for(self.source)['projects'][0]
        self.assertFalse(project['event_stream']['byte_identical_round_trip'])
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            port.relink_project(self.source, self.catalog, self.output)
        self.assertFalse(self.output.exists())

    def test_case_variants_of_vst3_share_the_same_ambiguity_gate(self):
        plan = self.plan([self.target, self.target | {'format': 'vst3'}])
        self.assertEqual(plan['jobs'][0]['status'], 'relink_available')
        receipt = port.relink_project(self.source, self.catalog, self.output)
        self.assertEqual(len(receipt['changes']), 1)
        self.output.unlink()
        second = self.binary.with_name('Echo second.vst3')
        second.touch()
        plan = self.plan([self.target, self.target | {'format': 'vst3', 'binary_path': str(second)}])
        self.assertEqual(plan['jobs'][0]['status'], 'ambiguous_target')
        with self.assertRaisesRegex(ValueError, 'No new paths'):
            port.relink_project(self.source, self.catalog, self.output)
        self.assertFalse(self.output.exists())

    def test_multi_project_archive_does_not_offer_an_impossible_relink(self):
        self.source = self.source.with_suffix('.zip')
        with zipfile.ZipFile(self.source, 'w') as archive:
            archive.writestr('a.flp', self.data)
            archive.writestr('b.flp', self.data)
        plan = self.plan([self.target])
        self.assertEqual(plan['status_counts']['multiple_projects'], 2)
        self.assertNotIn('relink_available', plan['status_counts'])
