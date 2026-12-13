import json
import tempfile
import unittest
from pathlib import Path

import native_fl
from flp_events import encode_length, events


def record(name, tag=201):
    payload = (name + '\0').encode('utf-16le') if isinstance(name, str) else name
    return bytes([tag]) + encode_length(len(payload)) + payload


class NativeTests(unittest.TestCase):
    def test_inventory_uses_native_metadata_and_preserves_both_roles(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)
            for role in ('Effects', 'Generators'):
                root = db / 'Installed' / role / 'Fruity'
                root.mkdir(parents=True)
                (root / 'a.nfo').write_text('ps_name=Tone 音', encoding='utf-16')
                (root / 'b.nfo').write_text('ps_name=tone 音', encoding='utf-8-sig')
                (root / 'wrapper.nfo').write_text('ps_name=Fruity Wrapper', encoding='utf-8')
                (root / 'bad.nfo').write_bytes(b'\xff')
                (root / 'empty.nfo').write_text('ps_name= ', encoding='utf-8')
                (root / 'extra.fst').write_text('ps_name=Ignored', encoding='utf-8')
            (root / 'voice.nfo').write_text('ps_file_name_0=Voice', encoding='utf-8')
            other = root.parent / 'VST3'
            other.mkdir()
            (other / 'external.nfo').write_text('ps_name=External', encoding='utf-8')
            self.assertEqual(native_fl.inventory(db), [
                {'name': 'Tone 音', 'role': 'Effects'},
                {'name': 'Tone 音', 'role': 'Generators'},
                {'name': 'Voice', 'role': 'Generators'},
            ])

    def test_references_preserve_positions_and_only_report_matching_roles(self):
        plugins = [{'name': 'Voice', 'role': 'Generators'},
                   {'name': 'Tone', 'role': 'Generators'},
                   {'name': 'Tone', 'role': 'Effects'}]
        data = b''.join([record('Voice', 203), record('VOICE'), record('tone'),
                         record('Tone FX'), record('VOICE')])
        rows = native_fl.references(events(data), plugins)
        self.assertEqual(json.loads(json.dumps(rows)), [
            {'event_index': 1, 'name': 'VOICE', 'installed': True, 'matching_roles': ['Generators']},
            {'event_index': 2, 'name': 'tone', 'installed': True,
             'matching_roles': ['Effects', 'Generators']},
            {'event_index': 3, 'name': 'Tone FX', 'installed': False, 'matching_roles': []},
            {'event_index': 4, 'name': 'VOICE', 'installed': True, 'matching_roles': ['Generators']},
        ])

    def test_skip_wrapper_and_malformed_names(self):
        invalid = ['Fruity Wrapper', ' FRUITY WRAPPER ', '', '  ', 'Tone\0Other', 'Tone\n',
                   'dir/Voice', '\ufffd', b'\x00\xd8\0\0', b'X\0\0', b'broken']
        self.assertEqual(native_fl.references(events(b''.join(map(record, invalid))), None), [])

    def test_no_inventory_leaves_installation_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(native_fl.inventory(Path(folder) / 'missing'), [])
        self.assertEqual(native_fl.inventory(None), [])
        for plugins in (None, []):
            self.assertEqual(native_fl.references(events(record('Voice')), plugins), [
                {'event_index': 0, 'name': 'Voice', 'installed': None, 'matching_roles': []},
            ])
