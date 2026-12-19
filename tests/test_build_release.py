"""Focused checks for release payload manifests and project licensing."""

from pathlib import Path
import unittest

import build_release
import build_windows
import macos_app
import verify_release


ROOT = Path(build_release.__file__).resolve().parent


class ReleasePayloadTests(unittest.TestCase):
    def test_release_manifests_have_no_duplicate_paths(self):
        source_paths = (*build_release.CORE, *build_release.EXTRAS,
                        *(f'tests/{name}.py' for name in build_release.TESTS))
        self.assertEqual(len(source_paths), len(set(source_paths)))
        app_paths = (*build_release.CORE, 'LICENSE', '__main__.py')
        self.assertEqual(len(app_paths), len(set(app_paths)))

    def test_declared_source_members_exist(self):
        members = build_release.source_members()
        for member in members:
            with self.subTest(member=member):
                self.assertTrue((ROOT / member.removeprefix('pluginconverter/')).is_file())

    def test_source_and_zipapp_include_the_full_project_license(self):
        expected = (ROOT / 'LICENSE').read_bytes()
        self.assertIn('pluginconverter/LICENSE', build_release.source_members())
        self.assertEqual(build_release.source_members()['pluginconverter/LICENSE'], expected)
        self.assertEqual(build_release.app_members()['LICENSE'], expected)
        self.assertIn(b'GNU GENERAL PUBLIC LICENSE', expected)
        self.assertIn(b'Version 2, June 1991', expected)

    def test_dynamically_dispatched_macos_workers_are_in_the_zipapp_core(self):
        core = set(build_release.CORE)
        for module_name, _function_name in macos_app.WORKER_FUNCTIONS.values():
            with self.subTest(module=module_name):
                self.assertIn(f'{module_name}.py', core)

    def test_windows_notice_assembles_project_license_with_dependency_notices(self):
        license_text = (ROOT / 'LICENSE').read_text(encoding='utf-8')
        text = build_windows.notices_text('PYTHON-LICENSE', 'PYINSTALLER-BOOTLOADER', license_text)
        self.assertIn('PYTHON-LICENSE', text)
        self.assertIn('PYINSTALLER-BOOTLOADER', text)
        self.assertIn('pluginconverter project license (GNU GPL v2)', text)
        self.assertIn(license_text.strip(), text)

    def test_release_verifier_requires_the_complete_license_text(self):
        license_bytes = (ROOT / 'LICENSE').read_bytes()
        windows_newlines = license_bytes.replace(b'\n', b'\r\n')
        self.assertTrue(verify_release.contains_project_license(windows_newlines, license_bytes))
        self.assertFalse(verify_release.contains_project_license(windows_newlines[:-20], license_bytes))


if __name__ == '__main__':
    unittest.main()
