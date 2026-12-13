import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pluginconverter as port
import preset_transfer
from test_convert import au
from test_flp_events import CLAP
from test_mixed import clean, stub
from test_pluginconverter import synthetic_flp as flp_file
from test_transfer import preset_container, record


CID = '00112233-4455-6677-8899-AABBCCDDEEFF'
RAW = b'opaque processor state'


def vst3_preset(cid=CID):
    return preset_container([(b'Comp', RAW)], cid=UUID(cid).hex.upper())


def moduleinfo(name='Echo', vendor='Acme', cid=CID, subcategories=('Fx',)):
    return json.dumps({'Factory Info': {'Vendor': vendor}, 'Version': '1.2', 'Classes': [{
        'Category': 'Audio Module Class', 'Sub Categories': list(subcategories), 'CID': cid, 'Name': name,
    }]}).encode()


def clap(name='Echo', vendor='Acme', data=RAW):
    fields = {**clean(CLAP), 53: bytes(4) + data, 54: name.encode(), 56: vendor.encode(),
              58: b'com.' + vendor.encode() + b'.' + name.encode().replace(b' ', b'')}
    return record(fields)


def audio_unit(name='Echo', manufacturer=b'Makr', kind=b'aufx', subtype=b'Test', data=RAW, vendor=None):
    fields = au(data, manufacturer=manufacturer, kind=kind, subtype=subtype, name=name.encode())
    if vendor is not None:
        fields[56] = vendor.encode()
    return record(fields)


class GenericMatchingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.bundle = self.root / 'Echo.vst3'
        metadata = self.bundle / 'Contents' / 'Resources' / 'moduleinfo.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_bytes(moduleinfo())
        self.catalog = self.scan()

    def scan(self, *roots):
        with patch.object(port, 'standard_plugin_roots', return_value=[]):
            return port.inventory_plugins(list(roots or (self.root,)), database=None)

    def test_moduleinfo_requires_exact_role_tokens_and_verified_identity(self):
        parsed = port.parse_vst3_moduleinfo(moduleinfo(subcategories=('Stereo', 'Fx|Analyzer')))
        self.assertTrue(parsed[0]['vst3_metadata_verified'])
        self.assertEqual(parsed[0]['role'], 'Effects')
        for categories in (('Effects',), ('FxInstrument',), ('Fx', 'Instrument'), ('Instrumental',)):
            with self.subTest(categories=categories):
                identity, = port.parse_vst3_moduleinfo(moduleinfo(subcategories=categories))
                self.assertFalse(identity['vst3_metadata_verified'])
                self.assertIsNone(identity['role'])
        identity, = port.parse_vst3_moduleinfo(moduleinfo(vendor='', cid='00000000-0000-0000-0000-000000000000'))
        self.assertFalse(identity['vst3_metadata_verified'])

    def test_scanner_catalogs_local_bundle_class_without_fl_database(self):
        item, = self.catalog['plugins']
        self.assertEqual(item['plugin_id'], CID)
        self.assertEqual(item['plugin_id_namespace'], 'VST3 CID')
        self.assertEqual(item['role'], 'Effects')
        self.assertEqual(item['vst3_metadata_name'], 'Echo')
        self.assertTrue(item['vst3_metadata_verified'])
        self.assertEqual(item['vst3_metadata_path'], str(self.bundle / 'Contents' / 'Resources' / 'moduleinfo.json'))

    def test_generic_clap_converts_from_verified_metadata_and_readback(self):
        source = clap()
        option = port.format_option(source, self.catalog)
        self.assertEqual(option['identity_source'], 'vst3_moduleinfo')
        with patch.object(preset_transfer, 'readback', return_value=(RAW, b'', [1, 2])) as readback:
            fields, proof = port.convert_instance(source, option, self.catalog, True, False)
        readback.assert_called_once_with(option['binary_path'], CID, RAW, b'')
        self.assertEqual(proof['verification'], 'installed_vst3_state_readback')
        self.assertEqual(port.vst3_preset._sections(fields[53])[0], RAW)

    def test_generic_au_uses_exact_vendor_product_and_role_with_readback(self):
        source = audio_unit(vendor='Acme')
        option = port.format_option(source, self.catalog)
        with patch.object(preset_transfer, 'readback', return_value=(RAW, b'', [7])) as readback:
            fields, proof = port.convert_instance(source, option, self.catalog, True, False)
        readback.assert_called_once_with(option['binary_path'], CID, RAW, b'')
        self.assertEqual(proof['verification'], 'installed_vst3_state_readback')
        self.assertEqual(port.vst3_preset._sections(fields[53])[0], RAW)
        with self.assertRaisesRegex(ValueError, 'No verified'):
            port.format_option(audio_unit(), self.catalog)

    def test_embedded_preset_cid_selects_au_target_without_fourcc_guess(self):
        preset = vst3_preset()
        source = audio_unit(name='Echo', manufacturer=b'Othr', subtype=b'Else', data=preset)
        option = port.format_option(source, self.catalog)
        self.assertEqual(option['cid'], CID)
        with patch.object(preset_transfer, 'readback', return_value=(RAW, b'', [1])) as readback:
            fields, _ = port.convert_instance(source, option, self.catalog, True, False)
        readback.assert_called_once_with(option['binary_path'], CID, RAW, b'')
        self.assertEqual(port.vst3_preset._sections(fields[53])[0], RAW)

    def test_embedded_cid_and_role_conflicts_are_blocked(self):
        source = clap(data=vst3_preset(cid='10213243-5465-7687-98A9-BACBDCEDFE0F'))
        with self.assertRaisesRegex(ValueError, 'No verified'):
            port.format_option(source, self.catalog)
        instrument = self.root / 'Instrument.vst3'
        metadata = instrument / 'Contents' / 'Resources' / 'moduleinfo.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_bytes(moduleinfo('Echo', 'Acme', '10213243-5465-7687-98A9-BACBDCEDFE0F', ('Instrument',)))
        catalog = self.scan()
        with self.assertRaisesRegex(ValueError, 'No verified'):
            port.format_option(source, catalog)

    def test_ambiguous_and_duplicate_supplied_candidates_are_rejected(self):
        second = self.root / 'Second.vst3' / 'Contents' / 'Resources' / 'moduleinfo.json'
        second.parent.mkdir(parents=True)
        second.write_bytes(moduleinfo(cid='10213243-5465-7687-98A9-BACBDCEDFE0F'))
        with self.assertRaisesRegex(ValueError, 'Multiple matching'):
            port.format_option(clap(), self.scan())
        with self.assertRaisesRegex(ValueError, 'Multiple matching'):
            port.format_option(clap(), {'plugins': self.catalog['plugins'] * 2})

    def test_inventory_deduplicates_repeated_roots_by_path_and_cid(self):
        catalog = self.scan(self.root, self.root)
        self.assertEqual(len(catalog['plugins']), 1)

    def test_metadata_changed_since_review_never_runs_the_plugin(self):
        source = clap()
        option = port.format_option(source, self.catalog)
        metadata = Path(self.catalog['plugins'][0]['vst3_metadata_path'])
        metadata.write_bytes(moduleinfo(name='Other'))
        with patch.object(preset_transfer, 'readback') as readback:
            with self.assertRaises(ValueError):
                port.convert_instance(source, option, self.catalog, True, False)
            readback.assert_not_called()

    def test_conflicting_database_and_bundle_roles_block_readback(self):
        entry = self.catalog['plugins'][0] | {'role': 'Generators', 'source_metadata': str(self.root / 'Echo.nfo')}
        with (patch.object(port, 'standard_plugin_roots', return_value=[]),
              patch('fl_database.installed_entries', return_value=[entry]),
              patch.object(port.native_fl, 'inventory', return_value=[])):
            catalog = port.inventory_plugins([self.root], database=self.root)
        self.assertTrue(catalog['plugins'][0]['vst3_identity_conflict'])
        with self.assertRaisesRegex(ValueError, 'No verified'):
            port.format_option(clap(), catalog)

    def test_confirmed_stub_allows_real_metadata_name_when_stub_label_differs(self):
        manufacturer, subtype = b'Antr', b'AKey'
        cid = str(UUID(bytes=bytes.fromhex('ABCDEF019182FAEB') + manufacturer + subtype)).upper()
        bundle = self.root / 'Auto-Key.vst3'
        metadata = bundle / 'Contents' / 'Resources' / 'moduleinfo.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_bytes(moduleinfo('Auto-Key 2', 'Antares', cid))
        binary = bundle
        nfo = self.root / 'Installed.nfo'
        stub_fields = {50: struct.pack('<4I', 7, 0, 0, 0), 52: UUID(cid).bytes_le,
                       54: b'Auto-Key', 55: str(binary).encode(), 56: b'Antares'}
        nfo.with_suffix('.fst').write_bytes(flp_file(stub(stub_fields)))
        entry = {'name': 'Auto-Key 2', 'plugin_name': 'Auto-Key 2', 'vendor': 'Antares', 'format': 'VST3',
                 'role': 'Effects', 'binary_path': str(binary), 'binary_exists': True, 'plugin_id': cid,
                 'plugin_id_namespace': 'VST3 CID', 'source_metadata': str(nfo),
                 'vst3_metadata_verified': True, 'vst3_metadata_name': 'Auto-Key 2',
                 'vst3_metadata_path': str(metadata)}
        source = audio_unit(name='Auto-Key 2', manufacturer=manufacturer, subtype=subtype)
        option = port.format_option(source, {'plugins': [entry]})
        self.assertEqual(option['identity_source'], 'vst3_moduleinfo')
        self.assertEqual(option['cid'], cid)

    def test_invalid_autotune_state_cannot_use_generic_name_fallback(self):
        binary = self.root / 'Auto-Tune Pro.vst3'
        info = binary / 'Contents' / 'Resources' / 'moduleinfo.json'
        info.parent.mkdir(parents=True)
        info.write_bytes(moduleinfo('Auto-Tune Pro', 'Antares', preset_transfer.AUTO_TUNE_CID))
        source = audio_unit('Auto-Tune Pro', manufacturer=b'VST ', kind=b'aumf', subtype=b'AT81', data=b'invalid')
        with self.assertRaisesRegex(ValueError, 'Auto-Tune'):
            port.format_option(source, self.scan())
