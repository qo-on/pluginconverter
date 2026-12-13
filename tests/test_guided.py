import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import windows_console as console
from test_flp_events import VST3, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp


class GuidedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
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
