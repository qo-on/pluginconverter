import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pluginconverter as port
from test_flp_events import VST3, field
from test_mixed import clean, saved
from test_pluginconverter import synthetic_flp
from test_transfer import record


PRODUCT = 'Sibilance'
SUBCOMPONENT = 'SIBL'
SAVED_SHELL = '/Mac/Plug-Ins/VST3/WaveShell1-VST3 17.1.vst3'


def waves_xml(name, subcomponent, version='17.1'):
    return (f'<PresetChunkXMLTree version="3"><Preset><PresetHeader>'
            f'<PluginName><![CDATA[{name}]]></PluginName>'
            f'<PluginSubComp>{subcomponent}</PluginSubComp>'
            f'<PluginVersion>{version}</PluginVersion>'
            f'</PresetHeader></Preset></PresetChunkXMLTree>').encode('utf-8')


def waves_state(name=PRODUCT, subcomponent=SUBCOMPONENT, version='17.1'):
    xml = waves_xml(name, subcomponent, version)
    prefix = struct.pack('<5I', 1, 1, 64, 0, 1).ljust(80, b'\0')
    header = struct.pack('>III4s4sI4s', len(xml) + 28, 3, 1, subcomponent.encode('ascii'),
                         b'setA', len(xml), b'XPst')
    return prefix + field(3, header + xml)


def waves_wrapper(name=PRODUCT, subcomponent=SUBCOMPONENT, version='17.1', path=SAVED_SHELL):
    cid = UUID(bytes=b'VST' + subcomponent.encode('ascii') + bytes(9)).bytes_le
    fields = clean(VST3) | {50: struct.pack('<4I', 7, 0, 0, 0), 52: cid,
                            53: waves_state(name, subcomponent, version),
                            54: b'WaveShell1-VST3 17.1.vst3', 55: path.encode('utf-8'),
                            56: b'Waves'}
    return record(fields)


class WavesRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.program_files = self.root / 'Program Files'
        self.program_files_x86 = self.root / 'Program Files (x86)'
        self.waves = self.program_files / 'Waves' / 'Plug-Ins V15'
        self.waves.mkdir(parents=True)
        self.shell = self.root / 'VST3' / 'WaveShell1-VST3 17.9_x64.vst3'
        self.shell.parent.mkdir()
        self.shell.touch()
        environment = patch.dict(os.environ, {'ProgramFiles': str(self.program_files),
                                              'ProgramFiles(x86)': str(self.program_files_x86)})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(port.waves_bundle_names.cache_clear)
        port.waves_bundle_names.cache_clear()
        self._stamp = 0

    def add_bundle(self, filename):
        bundle = self.waves / filename
        bundle.mkdir()
        self.changed_folder()
        return bundle

    def catalog(self, *entries):
        return {'plugins': list(entries)}

    def shell_entry(self, path=None, **extra):
        entry = {'format': 'VST3', 'name': 'Waves Tune Real-Time', 'vendor': 'Waves',
                 'binary_path': str(path or self.shell), 'binary_exists': True, 'role': 'Effects'}
        entry.update(extra)
        return entry

    def changed_folder(self):
        folder = self.waves
        self._stamp = max(self._stamp + 1_000_000_000, folder.stat().st_mtime_ns + 1_000_000_000)
        os.utime(folder, ns=(self._stamp, self._stamp))

    def test_bundle_names_include_aliases_and_cache_follows_folder_mtime(self):
        self.add_bundle('Sibilance.bundle')
        self.add_bundle('C4 Mono.bundle')
        names = port.waves_bundle_names()
        self.assertTrue({'sibilance', 'c4mono', 'c4'} <= names)
        self.assertIs(port.waves_bundle_names(), names)
        self.assertTrue(callable(port.waves_bundle_names.cache_clear))
        self.changed_folder()
        recomputed = port.waves_bundle_names()
        self.assertIsNot(recomputed, names)
        self.assertEqual(recomputed, names)
        self.add_bundle('Fresh.bundle')
        self.changed_folder()
        updated = port.waves_bundle_names()
        self.assertIn('fresh', updated)
        self.assertNotIn('fresh', names)

    def test_shell_repair_requires_the_product_bundle(self):
        wrapper = waves_wrapper()
        catalog = self.catalog(self.shell_entry())
        self.assertIsNone(port.waves_shell_repair_path(wrapper, catalog))
        self.add_bundle('Other.bundle')
        self.assertIsNone(port.waves_shell_repair_path(wrapper, catalog))
        self.add_bundle('Sibilance.bundle')
        self.assertEqual(port.waves_shell_repair_path(wrapper, catalog), str(self.shell))
        other = record(clean(VST3) | {54: b'Echo', 56: b'Acme'})
        self.assertIsNone(port.waves_shell_repair_path(other, catalog))

    def test_shell_repair_requires_one_distinct_local_vst3_shell(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        self.assertEqual(port.waves_shell_repair_path(wrapper, self.catalog(self.shell_entry())),
                         str(self.shell))
        already = waves_wrapper(path=str(self.shell))
        self.assertIsNone(port.waves_shell_repair_path(already, self.catalog(self.shell_entry())))
        missing = self.root / 'VST3' / 'WaveShell1-VST3 18.0.vst3'
        self.assertIsNone(port.waves_shell_repair_path(wrapper, self.catalog(self.shell_entry(missing))))
        not_vst3 = self.root / 'VST3' / 'WaveShell1-VST3 18.0.vst'
        not_vst3.touch()
        self.assertIsNone(port.waves_shell_repair_path(wrapper, self.catalog(self.shell_entry(not_vst3))))
        second = self.root / 'VST3' / 'WaveShell1-VST3 18.0.vst3'
        second.touch()
        twins = self.catalog(self.shell_entry(), self.shell_entry(second))
        self.assertIsNone(port.waves_shell_repair_path(wrapper, twins))

    def test_shell_repair_requires_an_agreeing_role(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        agreeing = self.catalog(self.shell_entry(name='Sibilance', role='Effects'))
        self.assertEqual(port.waves_shell_repair_path(wrapper, agreeing), str(self.shell))
        conflict = self.catalog(self.shell_entry(name='Sibilance', role='Generators'))
        self.assertIsNone(port.waves_shell_repair_path(wrapper, conflict))

    def test_target_candidates_synthesizes_waves_repair_only_without_exact_identity(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        reference = port.PluginReference('', wrapper.offset, wrapper.path, PRODUCT, 'VST3', 'macOS')
        candidates = port.target_candidates(reference, self.catalog(self.shell_entry()), wrapper)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate['identity_match'], port.WAVES_REPAIR_IDENTITY)
        self.assertEqual(candidate['identity_source'], 'waves_bundle')
        self.assertEqual(candidate['format'], 'VST3')
        self.assertEqual(candidate['binary_path'], str(self.shell))
        self.assertTrue(candidate['binary_exists'])
        self.assertEqual(candidate['plugin_id'], wrapper.identifier)
        self.assertEqual(candidate['plugin_id_namespace'], 'FL VST3 GUID')
        self.assertEqual(candidate['plugin_version'], '17.1')
        self.assertEqual(candidate['name'], PRODUCT)
        self.assertEqual(candidate['role'], 'Effects')
        self.assertFalse(candidate['format_change'])
        self.assertEqual(candidate['state_compatibility'],
                         'unchanged; only the WaveShell container path changes')
        exact_entry = self.shell_entry(name=PRODUCT, plugin_id=wrapper.identifier,
                                       plugin_id_namespace='FL VST3 GUID')
        exact = port.target_candidates(reference, self.catalog(exact_entry), wrapper)
        self.assertEqual([item['identity_match'] for item in exact], ['exact_vst3_guid'])

    def test_waves_identity_is_admitted_by_gates_and_exact_target(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        catalog = self.catalog(self.shell_entry())
        gates = port.plan_readiness_gates(
            [{'identity_match': 'product display-name match'}],
            [{'identity_match': port.WAVES_REPAIR_IDENTITY, 'format': 'VST3'}], 'VST3')
        self.assertEqual(gates['plugin_identity']['status'], port.WAVES_REPAIR_IDENTITY)
        self.assertNotEqual(gates['plugin_identity']['status'], 'manual_review_required')
        self.assertEqual(port.exact_target(wrapper, catalog), str(self.shell))

    def test_plan_and_relink_repair_the_waves_shell_path_only(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        fields = wrapper.fields
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(dict(fields))))
        catalog = self.catalog(self.shell_entry())
        report = port.report_for(project, catalog=catalog)
        plan = port.conversion_plan(report, 'auto')
        job = plan['jobs'][0]
        self.assertEqual((job['action'], job['status']), ('relink', 'relink_available'))
        self.assertEqual(job['target_format'], 'VST3')
        self.assertEqual(job['operation'], 'relink_path')
        self.assertEqual(job['verification'], 'path_only')
        self.assertFalse(job['requires_readback'])
        self.assertFalse(job['requires_manual_identity_review'])
        self.assertIn('WaveShell1-VST3 17.9_x64.vst3', job['reason'])
        self.assertIn('WaveShell1-VST3 17.1.vst3', job['reason'])
        self.assertEqual(job['target_candidates'][0]['identity_match'], port.WAVES_REPAIR_IDENTITY)
        output = self.root / 'Copy.flp'
        receipt = port.relink_project(project, catalog, output)
        self.assertEqual(receipt['suffix'], ' - relinked')
        self.assertEqual(len(receipt['changes']), 1)
        self.assertEqual(receipt['changes'][0]['operation'], 'relink_path')
        self.assertEqual(receipt['changes'][0]['from'], SAVED_SHELL)
        self.assertEqual(receipt['changes'][0]['to'], str(self.shell))
        after, = port.flp.wrappers(port.parse_stream(port.parse_flp_container(output.read_bytes())))
        self.assertEqual(after.path, str(self.shell))
        self.assertEqual(after.identifier, wrapper.identifier)
        for key in (50, 52, 53, 54, 56):
            self.assertEqual(after.fields[key], fields[key])
        self.assertEqual(after.fields[55], str(self.shell).encode('utf-8'))

    def test_cross_format_conversion_never_uses_the_waves_repair_candidate(self):
        self.add_bundle('Sibilance.bundle')
        wrapper = waves_wrapper()
        project = self.root / 'Song.flp'
        project.write_bytes(synthetic_flp(saved(dict(wrapper.fields))))
        catalog = self.catalog(self.shell_entry())
        with patch.object(port, 'au_available', return_value=False):
            plan = port.conversion_plan(port.report_for(project, catalog=catalog), 'CLAP')
            decision = port.resolve_action(wrapper, catalog, requested='CLAP')
        job = plan['jobs'][0]
        self.assertEqual((job['action'], job['status']), ('blocked', 'blocked_unverified_identity'))
        self.assertIsNone(job['target_format'])
        self.assertEqual(job['target_candidates'], [])
        self.assertNotIn(port.WAVES_REPAIR_IDENTITY,
                         [item.get('identity_match') for item in job['target_candidates']])
        self.assertEqual((decision.action, decision.status), ('blocked', 'blocked_unverified_identity'))
        self.assertIsNone(decision.option)
        self.assertIsNone(decision.target_format)


if __name__ == '__main__':
    unittest.main()
