import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pluginconverter as port


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.database = self.root / 'Plugin database'
        self.shell = self.root / 'Plugins' / '音=Shell.vst3'
        self.shell.parent.mkdir()
        self.shell.touch()
        self.guid = '00112233-4455-6677-8899-AABBCCDDEEFF'
        self.second = '11112233-4455-6677-8899-AABBCCDDEEFF'

    def nfo(self, role='Effects', kind=7, guid=None, encoding='utf-8-sig', name='Echo'):
        meta = self.database / 'Installed' / role / 'VST3' / (name + '.nfo')
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(f'ps_name={name}\nps_file_filename_0={self.shell}\n'
                        f'ps_file_guid_0={{{guid or self.guid}}}\nps_file_plugclass_0={kind}\n'
                        f'ps_compatibility_0={{{self.second}}}\n', encoding=encoding)
        return meta

    def inventory(self):
        with patch.object(port, 'standard_plugin_roots', return_value=[]):
            return port.inventory_plugins([self.shell.parent], self.database)

    def test_distinct_shell_classes_and_no_extra_name_only_entry(self):
        self.nfo()
        self.nfo('Generators', 8, self.second, 'utf-16')
        result = self.inventory()
        self.assertEqual(result['warnings'], [])
        self.assertEqual(result['target_count'], 2)
        self.assertEqual({port.catalog_guid(p) for p in result['plugins']}, {self.guid, self.second})
        self.assertTrue(all(p['binary_exists'] for p in result['plugins']))

    def test_bundle_and_fl_database_share_a_canonical_id(self):
        self.nfo()
        self.shell.unlink()
        folder = self.shell / 'Contents' / 'Resources'
        folder.mkdir(parents=True)
        metadata = {'Classes': [{'Name': 'Different', 'CID': self.guid.replace('-', '')},
                                {'Name': 'Extra', 'CID': self.second}]}
        (folder / 'moduleinfo.json').write_text(json.dumps(metadata), encoding='utf-8')
        result = self.inventory()
        self.assertEqual(result['target_count'], 2)
        self.assertEqual({p['name'] for p in result['plugins']}, {'Echo', 'Extra'})

    def test_unverified_kind_and_compatibility_id_cannot_authorize_a_write(self):
        self.nfo(kind=11)
        result = self.inventory()
        self.assertEqual(len(result['warnings']), 1)
        self.assertIsNone(port.catalog_guid(result['plugins'][0]))

    def test_invalid_database_and_conflicting_fields(self):
        with self.assertRaisesRegex(ValueError, 'Installed'):
            self.inventory()
        meta = self.nfo()
        with meta.open('a', encoding='utf-8') as stream:
            stream.write(f'ps_file_guid_0={self.second}\n')
        result = self.inventory()
        self.assertIn('Conflicting metadata', result['warnings'][0])
        self.assertIsNone(port.catalog_guid(result['plugins'][0]))
