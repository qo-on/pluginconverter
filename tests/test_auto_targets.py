import io
import json
import plistlib
import struct
import tempfile
from types import SimpleNamespace
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pluginconverter as port
import preset_transfer as transfer
import vst3_preset
from test_convert import au, session
from test_flp_events import CLAP, VST3
from test_mixed import clean, saved, stub
from test_pluginconverter import synthetic_flp
from test_transfer import record


VST3_CID = '00112233-4455-6677-8899-AABBCCDDEEFF'


def vst3_source(name='Echo', vendor='Acme', path='/Mac/Echo.vst3'):
    fields = clean(VST3) | {54: name.encode('utf-8'), 56: vendor.encode('utf-8'), 55: path.encode('utf-8')}
    return record(fields)


def clap_source(name='Echo', vendor='Acme', path='/Mac/Echo.clap'):
    fields = clean(CLAP) | {54: name.encode('utf-8'), 56: vendor.encode('utf-8'), 55: path.encode('utf-8')}
    return record(fields)


def vst3_entry(path, name='Echo', vendor='Acme', cid=VST3_CID, role='Effects', namespace='VST3 CID', **extra):
    entry = dict(name=name, vendor=vendor, format='VST3', binary_path=str(path), binary_exists=True,
                 plugin_id=cid, plugin_id_namespace=namespace, role=role)
    entry.update(extra)
    return entry


def clap_entry(path, name='Echo', vendor='Acme', identifier='acme.echo', role='Effects', **extra):
    entry = dict(name=name, vendor=vendor, format='CLAP', binary_path=str(path), binary_exists=True,
                 plugin_id=identifier, plugin_id_namespace='CLAP ID', role=role)
    entry.update(extra)
    return entry


def au_entry(path, name='Echo', vendor='Acme', identifier='aufx:Echo:Acme', role='Effects', **extra):
    entry = dict(name=name, vendor=vendor, format='AU', binary_path=str(path), binary_exists=True,
                 plugin_id=identifier, plugin_id_namespace='AudioComponentDescription', role=role)
    entry.update(extra)
    return entry


def arm64_component(path):
    path.write_bytes(b'\xcf\xfa\xed\xfe' + struct.pack('<II', 0x0100000C, 0) + bytes(20))
    return path


class AutoTargetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.vst3_path = self.root / 'Echo.vst3'
        self.vst3_path.touch()
        self.clap_path = self.root / 'Echo.clap'
        self.clap_path.touch()

    def catalog(self, *entries):
        return {'plugins': list(entries)}

    def test_same_format_exact_installed_relinks_or_is_already_linked(self):
        wrapper = vst3_source()
        catalog = self.catalog(vst3_entry(self.vst3_path))
        decision = port.resolve_action(wrapper, catalog)
        self.assertEqual((decision.action, decision.status), ('relink', 'relink_available'))
        self.assertEqual(decision.target_format, 'VST3')
        self.assertEqual(decision.operation, 'relink_path')
        self.assertEqual(decision.target_identity, {'kind': 'vst3_guid', 'value': VST3_CID})
        self.assertEqual(decision.verification, 'path_only')
        self.assertFalse(decision.requires_readback)
        self.assertFalse(decision.missing)
        self.assertEqual(decision.installed_formats, ('VST3',))
        self.assertEqual(decision.installed_candidates,
                         ({'format': 'VST3', 'binary_path': str(self.vst3_path), 'plugin_id': VST3_CID},))
        linked = port.resolve_action(vst3_source(path=str(self.vst3_path)), catalog)
        self.assertEqual((linked.action, linked.status), ('already_linked', 'already_linked'))
        self.assertIsNone(linked.operation)

    def test_missing_same_format_binary_falls_through_to_unique_cross_format_convert(self):
        wrapper = vst3_source()
        clap = clap_entry(self.clap_path)
        missing = self.root / 'Missing.vst3'
        for same_format in (vst3_entry(missing, binary_exists=False),
                            vst3_entry(missing, binary_exists=True),
                            vst3_entry(self.vst3_path, binary_exists=None)):
            with self.subTest(same_format=same_format):
                decision = port.resolve_action(wrapper, self.catalog(same_format, clap))
                self.assertEqual((decision.action, decision.status), ('convert', 'state_test_required'))
                self.assertEqual(decision.target_format, 'CLAP')
                self.assertEqual(decision.operation, 'vst3_to_clap')
                self.assertEqual(decision.verification, 'installed_plugin_readback')
                self.assertTrue(decision.requires_readback)
                self.assertFalse(decision.missing)
                self.assertEqual(decision.option, {'mode': 'installed_clap', 'binary_path': str(self.clap_path),
                                                   'cid': 'acme.echo', 'format': 'CLAP'})
                self.assertEqual(decision.installed_formats, ('CLAP',))
        for same_format in (vst3_entry(missing, binary_exists=False), vst3_entry(missing, binary_exists=True)):
            with self.subTest(only_missing=same_format):
                decision = port.resolve_action(wrapper, self.catalog(same_format))
                self.assertEqual(decision.action, 'blocked')
                self.assertTrue(decision.missing)
                self.assertEqual(decision.installed_formats, ())
                self.assertIsNone(decision.option)

    def test_explicit_requested_format_overrides_same_format_first(self):
        wrapper = vst3_source()
        catalog = self.catalog(vst3_entry(self.vst3_path), clap_entry(self.clap_path))
        self.assertEqual(port.resolve_action(wrapper, catalog).action, 'relink')
        self.assertEqual(port.resolve_action(wrapper, catalog, requested='auto').action, 'relink')
        self.assertEqual(port.resolve_action(wrapper, catalog, requested='VST3').action, 'relink')
        convert = port.resolve_action(wrapper, catalog, requested='clap')
        self.assertEqual((convert.action, convert.status), ('convert', 'state_test_required'))
        self.assertEqual(convert.target_format, 'CLAP')
        self.assertEqual(convert.operation, 'vst3_to_clap')
        self.assertEqual(convert.option['format'], 'CLAP')
        self.assertEqual(convert.option['binary_path'], str(self.clap_path))
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(clean(VST3) | {54: b'Echo', 56: b'Acme'})))
        plan = port.conversion_plan(port.report_for(project, catalog=catalog), 'CLAP')
        job = plan['jobs'][0]
        self.assertEqual(plan['target_format'], 'CLAP')
        self.assertEqual((job['action'], job['status']), ('convert', 'state_test_required'))
        self.assertEqual(job['target_format'], 'CLAP')
        self.assertEqual(job['target_candidates'], [convert.option])
        for requested, reason, source in (
                ('VST2', 'VST3 to VST2 is not offered.', wrapper),
                ('AU', 'VST3 to AU is not offered.', wrapper),
                ('AU', 'CLAP to AU is not offered.', clap_source())):
            with self.subTest(requested=requested, reason=reason):
                with patch.object(port, 'au_available', return_value=False):
                    decision = port.resolve_action(source, catalog, requested=requested)
                self.assertEqual((decision.action, decision.status),
                                 ('blocked', 'requested_format_unavailable'))
                self.assertEqual(decision.reason, reason)
                self.assertIn('not offered', decision.reason)
                self.assertIsNone(decision.option)

    def test_ambiguous_cross_format_candidates_have_no_format_preference(self):
        wrapper = vst3_source()
        au_path = arm64_component(self.root / 'Echo.component')
        catalog = self.catalog(clap_entry(self.clap_path), au_entry(au_path))
        with patch.object(port, 'au_available', return_value=True):
            decision = port.resolve_action(wrapper, catalog)
        self.assertEqual((decision.action, decision.status), ('blocked', 'ambiguous_target'))
        self.assertEqual(decision.reason, 'Multiple installed formats: AU, CLAP')
        self.assertEqual(decision.installed_formats, ('AU', 'CLAP'))
        self.assertFalse(decision.missing)
        self.assertIsNone(decision.option)
        self.assertIsNone(decision.target_format)
        second = self.root / 'Echo second.clap'
        second.touch()
        twins = self.catalog(clap_entry(self.clap_path), clap_entry(second, identifier='com.acme.echo.two'))
        decision = port.resolve_action(wrapper, twins)
        self.assertEqual((decision.action, decision.status), ('blocked', 'ambiguous_target'))
        self.assertEqual(decision.reason, 'Multiple installed CLAP candidates.')
        self.assertIsNone(decision.option)
        explicit = port.resolve_action(wrapper, twins, requested='CLAP')
        self.assertEqual((explicit.action, explicit.status), ('blocked', 'ambiguous_target'))
        self.assertEqual(explicit.reason, 'Multiple installed CLAP candidates.')

    def test_vst2_source_never_converts(self):
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved({
            50: struct.pack('<4I', 4, 0, 0, 0), 51: b'1ohE', 53: b'\x04\0\0\0state',
            54: b'Echo', 55: b'/Mac/Echo.vst', 56: b'Acme'})))
        catalog = self.catalog(vst3_entry(self.vst3_path, role='Generators'))
        plan = port.conversion_plan(port.report_for(project, catalog=catalog), 'auto')
        job = plan['jobs'][0]
        self.assertEqual(job['action'], 'blocked')
        self.assertEqual(job['status'], 'blocked_unverified_identity')
        self.assertIn('same-format source only', job['reason'])
        self.assertIsNone(job['target_format'])
        self.assertIsNone(job['target_identity'])
        self.assertIsNone(job['operation'])
        self.assertTrue(job['missing'])

    def test_plan_v2_flat_jobs_and_missing_classification(self):
        convert_project = self.root / 'Convert.flp'
        convert_project.write_bytes(synthetic_flp(saved(clean(VST3) | {54: b'Echo', 56: b'Acme'})))
        plan = port.conversion_plan(
            port.report_for(convert_project, catalog=self.catalog(clap_entry(self.clap_path))), 'auto')
        self.assertEqual(plan['plan_version'], 2)
        self.assertEqual(plan['tool_version'], port.VERSION)
        self.assertIsInstance(plan['readback_available'], bool)
        self.assertIsInstance(plan['missing'], list)
        self.assertIsInstance(plan['missing_count'], int)
        self.assertEqual(plan['missing'], [])
        self.assertEqual(plan['missing_count'], 0)
        flat = ('action', 'target_format', 'target_identity', 'operation', 'verification', 'requires_readback',
                'missing', 'installed_formats', 'installed_candidates', 'saved_version_hint',
                'installed_version', 'version_diff', 'version_source')
        job = plan['jobs'][0]
        for key in flat:
            self.assertIn(key, job)
        self.assertEqual((job['action'], job['status']), ('convert', 'state_test_required'))
        self.assertEqual(job['target_format'], 'CLAP')
        self.assertEqual(job['target_identity'], {'kind': 'clap_id', 'value': 'acme.echo'})
        self.assertEqual(job['operation'], 'vst3_to_clap')
        self.assertEqual(job['verification'], 'installed_plugin_readback')
        self.assertTrue(job['requires_readback'])
        self.assertFalse(job['missing'])
        self.assertEqual(job['installed_formats'], ['CLAP'])
        self.assertEqual(job['installed_candidates'],
                         [{'format': 'CLAP', 'binary_path': str(self.clap_path), 'plugin_id': 'acme.echo'}])
        self.assertEqual(job['target_candidates'], [
            {'mode': 'installed_clap', 'binary_path': str(self.clap_path), 'cid': 'acme.echo', 'format': 'CLAP'}])
        self.assertIsNone(job['saved_version_hint'])
        self.assertIsNone(job['installed_version'])
        self.assertIsNone(job['version_diff'])
        self.assertEqual(job['version_source'], {'saved': None, 'installed': None})

        ghost = clean(VST3) | {54: b'Ghost', 55: b'/Mac/Ghost.vst3', 56: b'GhostVendor'}
        mixed = self.root / 'Mixed.flp'
        mixed.write_bytes(synthetic_flp(saved(ghost) + saved(clean(VST3) | {54: b'Echo', 56: b'Acme'})))
        second = self.root / 'Echo second.clap'
        second.touch()
        twins = self.catalog(clap_entry(self.clap_path), clap_entry(second, identifier='com.acme.echo.two'))
        plan = port.conversion_plan(port.report_for(mixed, catalog=twins), 'auto')
        for job in plan['jobs']:
            for key in flat:
                self.assertIn(key, job)
        categories = {(item['name'], item['category']) for item in plan['missing']}
        self.assertEqual(categories, {('Ghost', 'missing'), ('Echo', 'not_converted')})
        by_name = {item['name']: item for item in plan['missing']}
        self.assertEqual(by_name['Ghost']['count'], 1)
        self.assertEqual(by_name['Echo']['count'], 1)
        self.assertEqual(by_name['Echo']['reason'], 'Multiple installed CLAP candidates.')
        self.assertEqual(plan['missing_count'], 1)
        self.assertEqual(sum(item['count'] for item in plan['missing'] if item['category'] == 'missing'), 1)
        jobs_by_name = {job['source_plugin']: job for job in plan['jobs']}
        self.assertTrue(jobs_by_name['Ghost']['missing'])
        self.assertFalse(jobs_by_name['Echo']['missing'])
        self.assertEqual(jobs_by_name['Ghost']['action'], 'blocked')
        self.assertEqual(jobs_by_name['Echo']['status'], 'ambiguous_target')

    def test_cli_to_format_validation_help_and_defaults(self):
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(clean(VST3) | {54: b'Echo', 56: b'Acme'})))
        targets = self.root / 'targets.json'
        targets.write_text(json.dumps({'plugins': [vst3_entry(self.vst3_path)]}), encoding='utf-8')
        output = self.root / 'out.flp'
        with patch.object(port, 'au_available', return_value=False):
            for value in ('vst2', 'bogus'):
                expected = f'Invalid --to-format value: {value}. Choose auto, vst3 or clap.'
                errors = io.StringIO()
                with redirect_stderr(errors):
                    code = port.main(['plan', str(project), '--targets', str(targets), '--to-format', value])
                self.assertEqual(code, 2)
                self.assertIn(expected, errors.getvalue())
                errors = io.StringIO()
                with redirect_stderr(errors):
                    code = port.main(['convert', str(project), '--targets', str(targets),
                                      '--output', str(output), '--to-format', value])
                self.assertEqual(code, 2)
                self.assertIn(expected, errors.getvalue())
                self.assertFalse(output.exists())
            self.assertEqual(
                [port.parse_to_format(value) for value in ('auto', 'AUTO', 'vst3', 'VST3', 'clap', 'Clap')],
                ['auto', 'auto', 'VST3', 'VST3', 'CLAP', 'CLAP'])
        for command in ('convert', 'plan'):
            text = io.StringIO()
            with redirect_stdout(text), self.assertRaises(SystemExit) as raised:
                port.main([command, '--help'])
            self.assertEqual(raised.exception.code, 0)
            self.assertIn('--to-format', text.getvalue())
        text = io.StringIO()
        with redirect_stdout(text):
            code = port.main(['plan', str(project), '--targets', str(targets)])
        self.assertEqual(code, 0)
        plan = json.loads(text.getvalue())
        self.assertEqual(plan['target_format'], 'auto')
        self.assertEqual(plan['plan_version'], 2)
        self.assertEqual(plan['jobs'][0]['action'], 'relink')

    def test_version_hints_are_pure_and_never_change_resolution(self):
        self.assertEqual(port._normalize_version('v2.0'), '2.0')
        self.assertEqual(port._normalize_version('Version 17.1'), '17.1')
        self.assertEqual(port._normalize_version('17.1'), '17.1')
        for invalid in (None, '', '  ', 'No version', 'unknown', 'v'):
            with self.subTest(value=invalid):
                self.assertIsNone(port._normalize_version(invalid))
        self.assertEqual(port._basename_version('WaveShell1-VST3 17.1.vst3'), '17.1')
        self.assertEqual(port._basename_version('/Plug-ins/Echo 2.0.clap'), '2.0')
        self.assertIsNone(port._basename_version('No version.vst3'))
        self.assertIsNone(port._basename_version('Echo.vst3'))
        self.assertEqual(port.version_pair('17.1', '17.1'),
                         {'installed_version': '17.1', 'version_diff': None,
                          'version_source': {'saved': '17.1', 'installed': '17.1'}})
        self.assertIsNone(port.version_pair('v17.1', '17.1')['version_diff'])
        self.assertEqual(port.version_pair('17.1', '17.9'),
                         {'installed_version': '17.9', 'version_diff': '17.1 -> 17.9',
                          'version_source': {'saved': '17.1', 'installed': '17.9'}})
        self.assertEqual(port.version_pair('17.1', None),
                         {'installed_version': None, 'version_diff': None,
                          'version_source': {'saved': '17.1', 'installed': None}})
        self.assertEqual(port.version_pair(None, '17.1'),
                         {'installed_version': '17.1', 'version_diff': None,
                          'version_source': {'saved': None, 'installed': '17.1'}})
        self.assertEqual(port.version_pair('No version', '17.1'),
                         {'installed_version': '17.1', 'version_diff': None,
                          'version_source': {'saved': None, 'installed': '17.1'}})
        wrapper = vst3_source()
        without = port.resolve_action(wrapper, self.catalog(clap_entry(self.clap_path)))
        with_version = port.resolve_action(
            wrapper, self.catalog(clap_entry(self.clap_path, plugin_version='2.0')))
        self.assertEqual(
            (without.action, without.status, without.target_format, without.option, without.target_identity),
            (with_version.action, with_version.status, with_version.target_format,
             with_version.option, with_version.target_identity))
        self.assertIsNone(without.installed_version)
        self.assertEqual(with_version.installed_version, '2.0')
        self.assertIsNone(with_version.version_diff)
        self.assertEqual(with_version.version_source, {'saved': None, 'installed': '2.0'})

    def test_receipt_early_return_for_convert_with_nothing_applicable(self):
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(clean(VST3) | {54: b'Ghost', 55: b'/Mac/Ghost.vst3', 56: b'Acme'})))
        output = self.root / 'Copy.flp'
        receipt = port.relink_project(project, {'plugins': []}, output, convert=True)
        self.assertIsNone(receipt['copy'])
        self.assertIsNone(receipt['output'])
        self.assertEqual(receipt['suffix'], '')
        self.assertEqual(len(receipt['instances']), 1)
        instance = receipt['instances'][0]
        self.assertEqual(instance['outcome'], 'unresolved')
        self.assertEqual(instance['source_plugin'], 'Ghost')
        self.assertEqual(receipt['missing_count'], 1)
        self.assertEqual([group['category'] for group in receipt['missing']], ['missing'])
        self.assertFalse(output.exists())

    def test_path_only_relink_with_output_auto_creates_relinked_copy_beside_source(self):
        project = self.root / 'Song.flp'
        original = synthetic_flp(saved(clean(VST3) | {54: b'Echo', 56: b'Acme'}))
        project.write_bytes(original)
        catalog = self.catalog(vst3_entry(self.vst3_path))
        receipt = port.relink_project(project, catalog, None, output_auto=True)
        expected = project.with_name('Song - relinked.flp')
        self.assertEqual(receipt['output'], str(expected))
        self.assertEqual(receipt['suffix'], ' - relinked')
        self.assertEqual(receipt['copy']['output'], str(expected))
        self.assertTrue(expected.exists())
        self.assertEqual(project.read_bytes(), original)
        instance = receipt['instances'][0]
        self.assertEqual((instance['outcome'], instance['operation']), ('changed', 'relink_path'))
        self.assertEqual(instance['before'], {'path': '/Mac/Echo.vst3'})
        self.assertEqual(instance['after'], {'path': str(self.vst3_path)})
        after, = port.flp.wrappers(port.parse_stream(port.parse_flp_container(expected.read_bytes())))
        self.assertEqual(after.path, str(self.vst3_path))
        self.assertEqual(after.identifier, VST3_CID)
        self.assertEqual(after.fields[53], clean(VST3)[53])
        self.assertEqual(after.fields[54], b'Echo')

    def test_conversion_receipt_suffix_and_before_after(self):
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(au(session()))))
        binary = self.root / 'Auto-Tune Pro.vst3'
        binary.touch()
        stub_fields = clean(VST3) | {50: struct.pack('<4I', 7, 0, 0, 0),
                                     52: UUID(transfer.AUTO_TUNE_CID).bytes_le,
                                     54: b'Auto-Tune Pro', 55: str(binary).encode('utf-8')}
        binary.with_suffix('.fst').write_bytes(synthetic_flp(stub(stub_fields)))
        catalog = self.catalog(dict(
            format='VST3', plugin_id=transfer.AUTO_TUNE_CID, name='Auto-Tune Pro', vendor='Acme',
            role='Effects', plugin_id_namespace='VST3 CID', binary_exists=True, binary_path=str(binary),
            source_metadata=str(binary.with_suffix('.nfo'))))
        output = self.root / 'Converted.flp'
        with patch.object(transfer, 'readback', return_value=(session(), b'', [1])):
            receipt = port.relink_project(project, catalog, output, convert=True, try_installed=True)
        self.assertEqual(receipt['suffix'], ' - VST3')
        self.assertEqual(receipt['output'], str(output))
        self.assertEqual(receipt['copy']['output'], str(output))
        self.assertEqual(receipt['missing'], [])
        self.assertEqual(receipt['missing_count'], 0)
        instance = receipt['instances'][0]
        self.assertEqual((instance['outcome'], instance['operation']), ('changed', 'au_to_vst3'))
        self.assertEqual(instance['target_format'], 'VST3')
        self.assertEqual(instance['before']['format'], 'AU')
        self.assertEqual(instance['before']['path'], 'AU:aumf:AT81:VST ')
        self.assertEqual(instance['after'],
                         {'path': str(binary), 'format': 'VST3', 'plugin_id': transfer.AUTO_TUNE_CID})
        after, = port.flp.wrappers(port.parse_stream(port.parse_flp_container(output.read_bytes())))
        self.assertEqual((after.format, after.identifier), ('VST3', transfer.AUTO_TUNE_CID))
        self.assertEqual(after.path, str(binary))

    def test_receipt_missing_counts_only_category_missing(self):
        instances = [
            {'event_index': 1, 'source_plugin': 'Missing', 'source_format': 'VST3', 'outcome': 'unresolved',
             'reason': 'not installed', 'installed_formats': [], 'source_path': '/a.vst3', 'target_format': None},
            {'event_index': 2, 'source_plugin': 'Installed', 'source_format': 'VST3', 'outcome': 'skipped',
             'reason': 'readback mismatch', 'installed_formats': ['VST3'], 'source_path': '/b.vst3',
             'target_format': 'VST3'},
            {'event_index': 3, 'source_plugin': 'UnresolvedInstalled', 'source_format': 'CLAP',
             'outcome': 'unresolved', 'reason': 'ambiguous', 'installed_formats': ['VST3', 'CLAP'],
             'source_path': '/c.clap', 'target_format': None},
            {'event_index': 4, 'source_plugin': 'Done', 'source_format': 'CLAP', 'outcome': 'changed',
             'reason': '', 'installed_formats': ['VST3'], 'source_path': '/d.clap', 'target_format': 'VST3'},
            {'event_index': 5, 'source_plugin': 'Linked', 'source_format': 'VST3', 'outcome': 'already_linked',
             'reason': '', 'installed_formats': ['VST3'], 'source_path': '/e.vst3', 'target_format': 'VST3'},
        ]
        groups, count = port.receipt_missing(instances)
        self.assertEqual(count, 1)
        by_key = {(group['name'], group['category']): group for group in groups}
        self.assertEqual(set(by_key), {('Missing', 'missing'), ('Installed', 'not_converted'),
                                       ('UnresolvedInstalled', 'not_converted')})
        self.assertEqual(by_key[('Missing', 'missing')]['count'], 1)
        self.assertEqual(by_key[('Missing', 'missing')]['event_indices'], [1])
        self.assertEqual(by_key[('UnresolvedInstalled', 'not_converted')]['formats'], ['CLAP', 'VST3'])
        self.assertEqual(groups[0]['category'], 'missing')


class ReplacementKeysetTests(unittest.TestCase):
    """The writer accepts only an exact per-format wrapper keyset (plus host/opaque keys)."""

    IDENTIFIER = '00112233-4455-6677-8899-AABBCCDDEEFF'

    @staticmethod
    def record(format, fields, identifier, role='Effects', path='/x'):
        return SimpleNamespace(version=12, fields=fields, format=format, identifier=identifier, role=role, path=path)

    def check(self, format, fields, identifier, role='Effects', template=False):
        record = self.record(format, fields, identifier, role)
        port._validate_replacement(record, fields, format=format, identifier=identifier, role=role, template=template)

    def reject(self, format, fields, identifier, message, role='Effects', template=False):
        record = self.record(format, fields, identifier, role)
        with self.assertRaises(ValueError) as caught:
            port._validate_replacement(record, fields, format=format, identifier=identifier, role=role,
                                       template=template)
        self.assertIn(message, str(caught.exception))

    def au_fields(self):
        plist = plistlib.dumps({
            'type': int.from_bytes(b'aufx', 'big'), 'subtype': int.from_bytes(b'Echo', 'big'),
            'manufacturer': int.from_bytes(b'Acme', 'big'), 'version': 0, 'data': b'state',
        }, fmt=plistlib.FMT_BINARY)
        framed = struct.pack('<IQ', 0, len(plist)) + plist
        fields = {1: b'host', 50: struct.pack('<4I', 9, 0, 0, 0), 53: framed, 54: b'Echo',
                  52: struct.pack('<4I', int.from_bytes(b'Acme', 'big'), int.from_bytes(b'aufx', 'big'),
                                  int.from_bytes(b'Echo', 'big'), 0)}
        return fields, 'aufx:Echo:Acme'

    def test_exact_converted_keysets_pass(self):
        vst3 = {**clean(VST3), 53: vst3_preset.state_bytes(b'state', b'', (1, 2, 3))}
        self.check('VST3', vst3, self.IDENTIFIER)
        clap = {**clean(CLAP), 53: bytes(4) + b'clap-state'}
        self.check('CLAP', clap, 'acme.echo')
        vst2 = self.vst2_fields()
        self.check('VST2', vst2, '1ohE')
        self.check('VST2', {**vst2, 53: b''}, '1ohE', template=True)
        fields, identifier = self.au_fields()
        self.check('AU', fields, identifier)
        self.check('AU', {**fields, 51: bytes(4)}, identifier)

    def vst2_fields(self):
        return {1: b'host', 50: struct.pack('<4I', 3, 0, 0, 0), 51: b'1ohE', 53: b'vst2-state',
                54: b'Echo', 55: b'/x/Echo.dll', 56: b'Acme'}

    def test_missing_required_field_is_rejected(self):
        vst3 = clean(VST3)
        del vst3[56]
        self.reject('VST3', vst3, self.IDENTIFIER, 'missing required fields: 56')
        clap = clean(CLAP)
        del clap[58]
        self.reject('CLAP', clap, 'acme.echo', 'missing required fields: 58')
        fields, identifier = self.au_fields()
        del fields[52]
        self.reject('AU', fields, identifier, 'missing required fields: 52')
        vst2 = self.vst2_fields()
        del vst2[53]
        self.reject('VST2', vst2, '1ohE', 'missing required fields: 53')
        self.reject('VST2', {**self.vst2_fields(), 53: b''}, '1ohE', 'Missing VST2 saved state')

    def test_unknown_and_stale_fields_are_rejected(self):
        vst3 = clean(VST3)
        self.reject('VST3', {**vst3, 59: b'extra'}, self.IDENTIFIER,
                    'Unknown wrapper fields prevent safe replacement')
        fields, identifier = self.au_fields()
        self.reject('AU', {**fields, 57: b'stale'}, identifier,
                    'Unknown wrapper fields prevent safe replacement')
        self.reject('AU', {**fields, 51: b'junk'}, identifier,
                    'Unexpected Audio Unit wrapper flags')
        self.reject('VST3', {**vst3, 58: b'stale'}, self.IDENTIFIER,
                    'Unknown wrapper fields prevent safe replacement')


if __name__ == '__main__':
    unittest.main()
