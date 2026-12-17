import io
import plistlib
from contextlib import redirect_stdout
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID
import zipfile

import pluginconverter as port
import preset_transfer as transfer
from test_flp_events import CLAP, VST3
from test_mixed import clean, saved, stub
from test_pluginconverter import synthetic_flp
import windows_console


def au(data, manufacturer=b'VST ', kind=b'aumf', subtype=b'AT81', name=b'Auto-Tune Pro'):
    values = [int.from_bytes(x, 'big') for x in (manufacturer, kind, subtype)]
    info = dict(zip(('manufacturer', 'type', 'subtype'), values))
    info.update(version=0, data=b'other', jucePluginState=data)
    plist = plistlib.dumps(info, fmt=plistlib.FMT_BINARY)
    return {1: b'host', 50: struct.pack('<4I', 10 if kind == b'aumu' else 9, 0, 0, 0),
            51: bytes(4), 52: struct.pack('<4I', *values, 0), 54: name,
            53: struct.pack('<IQ', 0, len(plist)) + plist}


def session():
    xml = (b'<?xml version="1.0"?><SessionChunkData>'
           b'<ChunkForVersion ChunkVersion="10.0.0"><Parameters ParamsData="old"/></ChunkForVersion>'
           b'<ChunkForVersion ChunkVersion="11.0.0"><Parameters ParamsData="new"/></ChunkForVersion>'
           b'</SessionChunkData>')
    return b'VC2!' + struct.pack('<I', len(xml)) + xml + b'\0'


def records(path):
    stream = port.parse_stream(port.parse_flp_container(port.single_project(path)[1]))
    return list(port.flp.wrappers(stream))


class ConvertTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.src, self.out = self.root / 'Mix.flp', self.root / 'New.flp'
        self.src.write_bytes(synthetic_flp(saved(au(session()))))
        self.catalog = {'plugins': [], 'warnings': []}
        self.add_target('Auto-Tune Pro', transfer.AUTO_TUNE_CID)

    def add_target(self, name, cid, role='Effects'):
        binary = self.root / (name + '.vst3')
        binary.touch()
        fields = clean(VST3) | {50: struct.pack('<4I', 8 if role == 'Generators' else 7, 0, 0, 0),
                                52: UUID(cid).bytes_le, 54: name.encode(), 55: str(binary).encode()}
        binary.with_suffix('.fst').write_bytes(synthetic_flp(stub(fields)))
        self.catalog['plugins'].append(dict(format='VST3', plugin_id=cid, name=name, vendor='Acme', role=role,
                                            plugin_id_namespace='VST3 CID', binary_exists=True, binary_path=str(binary),
                                            source_metadata=str(binary.with_suffix('.nfo'))))

    def convert(self, **kw):
        return port.relink_project(self.src, self.catalog, self.out, convert=True, **kw)

    def test_pathless_au_planning_and_embedding_are_separate(self):
        source, = records(self.src)
        self.assertEqual(source.identifier, 'aumf:AT81:VST ')
        self.assertEqual(source.format, 'AU')
        with patch.object(transfer, 'readback') as probe:
            plan = port.conversion_plan(port.report_for(self.src, catalog=self.catalog), 'auto')
            self.assertEqual(plan['status_counts'], {'state_test_required': 1})
            self.assertIsNone(self.convert()['copy'])
            self.assertFalse(self.out.exists())
            change, = self.convert(embed_auto_tune=True)['changes']
            probe.assert_not_called()
        self.assertEqual(change['verification'], 'embedded_only')
        self.assertFalse(change['original_settings_transferred'])
        after, = records(self.out)
        self.assertEqual(after.fields[1], source.fields[1])
        self.assertEqual(after.identifier, transfer.AUTO_TUNE_CID)
        self.assertNotIn(51, after.fields)
        self.assertEqual(port.vst3_preset._sections(after.fields[53]), (session() + transfer.JUCE_TRAILER, b'', 113))

    def test_disagreeing_au_fields_and_bad_plist_remain_opaque(self):
        fields = au(session())
        for bad in ({52: bytes(16)}, {51: b'nope'}, {50: struct.pack('<4I', 10, 0, 0, 0)},
                    {53: fields[53][:-1]}, {53: bytes(15)}, {53: bytes(4) + fields[53][4:12] + bytes(len(fields[53])-12)}):
            self.src.write_bytes(synthetic_flp(saved(fields | bad)))
            self.assertEqual(records(self.src), [])
        self.src.write_bytes(synthetic_flp(saved(au(b'VC2!other'))))
        self.assertIsNone(self.convert(embed_auto_tune=True)['copy'])

    def test_mismatch_blocks_write_and_does_not_fall_back_to_embedding(self):
        with patch.object(transfer, 'readback', return_value=(b'default', b'', [1])):
            result = self.convert(try_installed=True)
        self.assertFalse(self.out.exists())
        self.assertIn('original processor state', result['skipped'][0]['reason'])

    def test_juce_instrument_requires_matching_manufacturer_and_subtype(self):
        self.add_target('Echo', 'ABCDEF01-9182-FAEB-4163-6D654563686F', 'Generators')
        with patch.object(transfer, 'readback', return_value=(b'synth' + transfer.JUCE_BYPASS_TRAILER, b'', [95])) as probe:
            for vendor in (b'Diff', b'Acme'):
                self.src.write_bytes(synthetic_flp(saved(au(b'synth', vendor, b'aumu', b'Echo', b'Echo'))))
                self.assertEqual(self.convert(try_installed=True)['format_changes'], int(vendor == b'Acme'))
            probe.assert_called_once()
        self.assertEqual(records(self.out)[0].role, 'Generators')

    def test_mixed_zip_skips_unsupported_state_and_preserves_audio(self):
        self.add_target('Echo', '00112233445566778899AABBCCDDEEFF')
        self.src, self.out = self.src.with_suffix('.zip'), self.out.with_suffix('.zip')
        good = clean(CLAP) | {53: bytes(4) + b'good'}
        bad = clean(CLAP) | {53: b'unreadable'}
        with zipfile.ZipFile(self.src, 'x') as archive:
            archive.writestr('demo.flp', synthetic_flp(saved(good) + saved(bad) + saved(au(session()))))
            archive.writestr('audio.wav', b'sample')
        original = self.src.read_bytes()
        with patch.object(transfer, 'readback', side_effect=lambda path, cid, comp, cont: (comp, cont, [1, 2])):
            receipt = self.convert(try_installed=True)
        self.assertEqual(receipt['format_changes'], 2)
        self.assertEqual(len(receipt['skipped']), 1)
        converted, skipped, unit = records(self.out)
        self.assertEqual(skipped.fields, bad)
        self.assertEqual(port.vst3_preset._sections(converted.fields[53])[0], b'good')
        self.assertEqual(port.vst3_preset._sections(unit.fields[53])[0], session())
        with zipfile.ZipFile(self.out) as archive:
            self.assertEqual(archive.read('audio.wav'), b'sample')
        self.assertEqual(self.src.read_bytes(), original)

    def test_ambiguous_or_changed_destinations_never_run(self):
        with patch.object(transfer, 'readback') as probe:
            self.assertIsNone(self.convert(try_installed=True, reviewed={})['copy'])
            self.catalog['plugins'] *= 2
            plan = port.conversion_plan(port.report_for(self.src, catalog=self.catalog), 'auto')
            self.assertEqual(plan['jobs'][0]['status'], 'state_test_required')
            self.assertEqual(len(plan['jobs'][0]['installed_candidates']), 1)
            self.assertIsNone(self.convert(try_installed=True, reviewed={})['copy'])
            self.catalog['plugins'].pop()
            second = self.root / 'Auto-Tune Pro copy.vst3'
            second.touch()
            fields = clean(VST3) | {50: struct.pack('<4I', 7, 0, 0, 0), 52: UUID(transfer.AUTO_TUNE_CID).bytes_le,
                                    54: b'Auto-Tune Pro', 55: str(second).encode()}
            second.with_suffix('.fst').write_bytes(synthetic_flp(stub(fields)))
            self.catalog['plugins'].append(dict(self.catalog['plugins'][0], binary_path=str(second),
                                                source_metadata=str(second.with_suffix('.nfo'))))
            ambiguous = self.convert(try_installed=True)
            self.assertIsNone(ambiguous['copy'])
            self.assertEqual(len(ambiguous['skipped']), 1)
            self.assertIn('Multiple', ambiguous['skipped'][0]['reason'])
            self.catalog['plugins'].pop()
            self.catalog['plugins'][0]['plugin_id'] = 'A' * 32
            self.assertIsNone(self.convert(try_installed=True)['copy'])
            probe.assert_not_called()

    def test_windows_prompt_explicit_native_opt_in(self):
        with (patch.object(windows_console, 'default_database', return_value=None),
              patch.object(port, 'inventory_plugins', return_value=self.catalog),
              patch.object(transfer, 'readback', return_value=(session(), b'', [0, 1])) as probe,
              patch('builtins.input', side_effect=['', '', '', 'y', 'y']), redirect_stdout(io.StringIO())):
            windows_console.guided(self.src)
            probe.assert_not_called()
            windows_console.guided(self.src)
            probe.assert_called_once()
        self.assertEqual(records(self.root / 'Mix - VST3.flp')[0].format, 'VST3')
