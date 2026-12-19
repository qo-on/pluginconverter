"""Tests for the macOS bundle builder helpers (pure; runnable on any platform)."""

import contextlib
import os
from pathlib import Path
import shutil
import struct
import sys
import unittest
from unittest import mock

import build_macos
import build_release
from pluginconverter import VERSION


REPO = Path(build_macos.__file__).resolve().parent
CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007


def thin_macho(cputype, magic=0xFEEDFACF):
    if magic == 0xFEEDFACF:
        return struct.pack('<IIIIIIII', magic, cputype, 0, 2, 0, 0, 0, 0)
    return struct.pack('<IIIIIII', magic, cputype, 0, 2, 0, 0, 0)


def fat_macho(cputypes):
    """A standard big-endian fat header followed by placeholder slices."""
    header = b'\xca\xfe\xba\xbe' + struct.pack('>I', len(cputypes))
    offset = 8 + 20 * len(cputypes)
    entries, slices = [], []
    for cputype in cputypes:
        entries.append(struct.pack('>IIIII', cputype, 0, offset, 16, 0))
        slices.append(b'\0' * 16)
        offset += 16
    return header + b''.join(entries) + b''.join(slices)


class ScratchDirectories:
    """Small scratch directories inside the tests folder (tempfile is unavailable)."""

    def __init__(self):
        self.counter = 0

    @contextlib.contextmanager
    def __call__(self):
        self.counter += 1
        path = Path(__file__).resolve().parent / f'_build_macos_scratch_{os.getpid()}_{self.counter}'
        path.mkdir()
        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)


scratch = ScratchDirectories()


class InfoPlistTests(unittest.TestCase):
    def test_identity_and_versions(self):
        info = build_macos.info_plist()
        self.assertEqual(info['CFBundleName'], 'pluginconverter')
        self.assertEqual(info['CFBundleDisplayName'], 'pluginconverter')
        self.assertEqual(info['CFBundleIdentifier'], 'io.github.qo-on.pluginconverter')
        self.assertEqual(info['CFBundleExecutable'], 'pluginconverter')
        self.assertEqual(info['CFBundlePackageType'], 'APPL')
        self.assertEqual(info['CFBundleInfoDictionaryVersion'], '6.0')
        self.assertEqual(info['CFBundleShortVersionString'], VERSION)
        self.assertEqual(info['CFBundleVersion'], VERSION)
        self.assertEqual(info['NSPrincipalClass'], 'NSApplication')
        self.assertEqual(info['LSMinimumSystemVersion'], '11.0')
        self.assertIs(info['NSHighResolutionCapable'], True)
        self.assertIs(info['NSRequiresAquaSystemAppearance'], False)

    def test_version_override(self):
        info = build_macos.info_plist('9.8.7')
        self.assertEqual(info['CFBundleShortVersionString'], '9.8.7')
        self.assertEqual(info['CFBundleVersion'], '9.8.7')

    def test_document_types(self):
        info = build_macos.info_plist()
        kinds = {ext: kind for kind in info['CFBundleDocumentTypes']
                 for ext in kind['CFBundleTypeExtensions']}
        self.assertEqual(set(kinds), {'flp', 'fst', 'zip'})
        for ext in ('flp', 'fst'):
            kind = kinds[ext]
            self.assertEqual(kind['LSHandlerRank'], 'Owner')
            self.assertEqual(kind['CFBundleTypeRole'], 'Viewer')
            self.assertEqual(kind['LSItemContentTypes'], [f'io.github.qo-on.pluginconverter.{ext}'])
        self.assertEqual(kinds['zip']['LSHandlerRank'], 'Alternate')
        self.assertIn('public.zip-archive', kinds['zip']['LSItemContentTypes'])

    def test_exported_type_declarations(self):
        info = build_macos.info_plist()
        declared = {item['UTTypeIdentifier']: item for item in info['UTExportedTypeDeclarations']}
        self.assertEqual(set(declared), {'io.github.qo-on.pluginconverter.flp',
                                         'io.github.qo-on.pluginconverter.fst'})
        for ext, item in (('flp', declared['io.github.qo-on.pluginconverter.flp']),
                          ('fst', declared['io.github.qo-on.pluginconverter.fst'])):
            self.assertIn('public.data', item['UTTypeConformsTo'])
            self.assertEqual(item['UTTypeTagSpecification']['public.filename-extension'], [ext])

    def test_not_an_agent_and_not_sandboxed(self):
        info = build_macos.info_plist()
        self.assertNotIn('LSUIElement', info)
        self.assertNotIn('LSBackgroundOnly', info)

        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield str(key)
                    yield from walk(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    yield from walk(item)
            else:
                yield str(value)

        text = ' '.join(walk(info)).lower()
        self.assertNotIn('sandbox', text)
        self.assertNotIn('com.apple.security', text)

    def test_merge_keeps_base_keys_and_overrides_generated(self):
        base = {'CFBundleIdentifier': 'old.id', 'CFBundleIconFile': 'icon.icns', 'Extra': 1}
        generated = {'CFBundleIdentifier': 'io.github.qo-on.pluginconverter', 'New': 2}
        merged = build_macos.merge_info_plist(base, generated)
        self.assertEqual(merged, {'CFBundleIdentifier': 'io.github.qo-on.pluginconverter',
                                  'CFBundleIconFile': 'icon.icns', 'Extra': 1, 'New': 2})
        self.assertEqual(build_macos.merge_info_plist(None, generated), generated)


class NoticeTests(unittest.TestCase):
    def test_injected_licenses_are_all_included(self):
        text = build_macos.notices_text(
            python_license='CPYTHON-LICENSE-TEXT',
            pyinstaller_copying='PYINSTALLER-COPYING-TEXT',
            inter_license='INTER-LICENSE-TEXT',
            dubias='DUBIAS-NOTICE-TEXT',
            project_license='PROJECT-GPL-LICENSE-TEXT')
        for value in ('CPYTHON-LICENSE-TEXT', 'PYINSTALLER-COPYING-TEXT', 'INTER-LICENSE-TEXT',
                      'DUBIAS-NOTICE-TEXT', 'PROJECT-GPL-LICENSE-TEXT'):
            self.assertIn(value, text)
        for heading in ('CPython and bundled libraries', 'PyInstaller bootloader', 'Inter font',
                        'Dubias rain pixel effect', 'pluginconverter project license (GNU GPL v2)'):
            self.assertIn(heading, text)

    def test_defaults_include_dubias_copyright_and_pyinstaller(self):
        text = build_macos.notices_text(python_license='P', pyinstaller_copying='X', inter_license='I')
        self.assertIn('PyInstaller bootloader', text)
        self.assertIn('Copyright (c) 2026 xqy2006', text)
        self.assertIn('Dubias', text)
        self.assertIn('pluginconverter project license (GNU GPL v2)', text)
        self.assertIn((REPO / 'LICENSE').read_text(encoding='utf-8').strip(), text)

    def test_built_in_dubias_fallback_is_the_full_mit_text(self):
        notice = build_macos._DUBIAS_NOTICE
        self.assertIn('Dubias', notice)
        self.assertIn('https://github.com/Ikaleio/dubias', notice)
        self.assertIn('Copyright (c) 2026 xqy2006', notice)
        self.assertIn('MIT License', notice)
        self.assertIn('Permission is hereby granted, free of charge', notice)
        self.assertIn('THE SOFTWARE IS PROVIDED "AS IS"', notice)


class CommandBuilderTests(unittest.TestCase):
    def test_pyinstaller_command(self):
        work = Path('/build/work')
        entry = Path('/build/macos_app.py')
        notices = Path('/build/THIRD-PARTY.txt')
        command = build_macos.pyinstaller_command(work, entry, notices)
        self.assertEqual(command[:3], [sys.executable, '-m', 'PyInstaller'])
        for flag in ('--windowed', '--onedir', '--noupx'):
            self.assertIn(flag, command)
        for absent in ('--console', '--argv-emulation', '--icon', '--onefile'):
            self.assertNotIn(absent, command)
        self.assertEqual(command[command.index('--name') + 1], 'pluginconverter')
        self.assertEqual(command[command.index('--specpath') + 1], str(work))
        self.assertEqual(command[command.index('--workpath') + 1], str(work / 'build'))
        self.assertEqual(command[command.index('--distpath') + 1], str(work / 'dist'))
        self.assertEqual(command[command.index('--add-data') + 1], f'{notices}:.')
        self.assertEqual(command[command.index('--log-level') + 1], 'WARN')
        self.assertEqual(command[-1], str(entry))

    def test_pyinstaller_command_separator(self):
        command = build_macos.pyinstaller_command('w', 'e.py', 'notices.txt', add_data_sep=';')
        self.assertEqual(command[command.index('--add-data') + 1], 'notices.txt;.')
        self.assertEqual(command[command.index('--specpath') + 1], 'w')
        self.assertEqual(command[command.index('--workpath') + 1], str(Path('w') / 'build'))

    def test_codesign_commands(self):
        app = Path('/tmp/pluginconverter.app')
        self.assertEqual(build_macos.codesign_commands(app), [
            ['codesign', '--force', '--deep', '--sign', '-', '--identifier',
             'io.github.qo-on.pluginconverter', str(app)],
            ['codesign', '--verify', '--deep', '--strict', str(app)],
        ])
        self.assertEqual(build_macos.codesign_commands(app, identifier='test.id')[0][-2:],
                         ['test.id', str(app)])

    def test_ditto_command(self):
        self.assertEqual(build_macos.ditto_command('/tmp/pluginconverter.app', Path('/tmp/out.zip')), [
            'ditto', '-c', '-k', '--sequesterRsrc', '--keepParent',
            '/tmp/pluginconverter.app', str(Path('/tmp/out.zip')),
        ])

    def test_smoke_commands(self):
        self.assertEqual(build_macos.smoke_commands('/tmp/pluginconverter'), [
            ['/tmp/pluginconverter', '--version'],
            ['/tmp/pluginconverter', '--licenses'],
            ['/tmp/pluginconverter', '--help'],
            ['/tmp/pluginconverter', '--self-test'],
        ])

    def test_zip_layout(self):
        layout = build_macos.zip_layout()
        self.assertEqual(layout['app'], 'pluginconverter.app')
        self.assertEqual(layout['root_files'], ['MACOS.txt'])


class MachoTests(unittest.TestCase):
    def test_own_parser_thin_and_fat(self):
        arm = thin_macho(CPU_ARM64)
        x86 = thin_macho(CPU_X86_64)
        self.assertEqual(build_macos._own_cputypes(arm), [CPU_ARM64])
        self.assertEqual(build_macos._own_cputypes(x86), [CPU_X86_64])
        fat = fat_macho([CPU_ARM64, CPU_X86_64])
        self.assertEqual(build_macos._own_cputypes(fat), [CPU_ARM64, CPU_X86_64])
        self.assertEqual(build_macos._own_cputypes(b'not a mach-o'), [])
        self.assertEqual(build_macos._own_cputypes(b''), [])

    def test_macho_cputypes_bytes(self):
        arm = thin_macho(CPU_ARM64)
        self.assertEqual(build_macos.macho_cputypes(arm), [CPU_ARM64])
        fat = fat_macho([CPU_ARM64, CPU_X86_64])
        self.assertEqual(build_macos.macho_cputypes(fat), [CPU_ARM64, CPU_X86_64])

    def test_is_macho(self):
        self.assertTrue(build_macos.is_macho(thin_macho(CPU_ARM64)))
        self.assertTrue(build_macos.is_macho(fat_macho([CPU_ARM64])))
        self.assertFalse(build_macos.is_macho(b'MZ\x90\x00'))
        self.assertFalse(build_macos.is_macho(b''))

    def test_macho_files_lipo_and_verify_archs(self):
        with scratch() as root:
            (root / 'Contents' / 'MacOS').mkdir(parents=True)
            binary = root / 'Contents' / 'MacOS' / 'pluginconverter'
            binary.write_bytes(thin_macho(CPU_ARM64))
            fat = root / 'fat'
            fat.write_bytes(fat_macho([CPU_ARM64, CPU_X86_64]))
            (root / 'notes.txt').write_text('not a binary', encoding='utf-8')
            found = build_macos.macho_files(root)
            self.assertEqual(set(found), {binary, fat})
            self.assertEqual(build_macos.lipo_arches(binary), {'arm64'})
            self.assertEqual(build_macos.lipo_arches(fat), {'arm64', 'x86_64'})
            self.assertEqual(set(build_macos.verify_archs(root)), {binary, fat})
            (root / 'x86-only').write_bytes(thin_macho(CPU_X86_64))
            with self.assertRaisesRegex(ValueError, 'arm64'):
                build_macos.verify_archs(root)
        with scratch() as empty:
            with self.assertRaisesRegex(ValueError, 'No Mach-O'):
                build_macos.verify_archs(empty)

    def test_verify_archs_rejects_x86_only_bundle(self):
        with scratch() as root:
            (root / 'Contents' / 'MacOS').mkdir(parents=True)
            (root / 'Contents' / 'MacOS' / 'pluginconverter').write_bytes(thin_macho(CPU_X86_64))
            with self.assertRaisesRegex(ValueError, 'arm64'):
                build_macos.verify_archs(root)


class BuildGuardTests(unittest.TestCase):
    def test_refuses_non_darwin(self):
        with mock.patch.object(build_macos.sys, 'platform', 'linux'):
            with self.assertRaisesRegex(SystemExit, 'arm64 macOS machine'):
                build_macos.build(Path('dist'))

    def test_refuses_intel_mac(self):
        with mock.patch.object(build_macos.sys, 'platform', 'darwin'), \
                mock.patch.object(build_macos.platform, 'machine', return_value='x86_64'):
            with self.assertRaisesRegex(SystemExit, 'arm64 macOS machine'):
                build_macos.build(Path('dist'))


class ReleaseListTests(unittest.TestCase):
    def test_core_members(self):
        for name in ('probe_bundle.py', 'clap_probe.py', 'clap_transfer.py', 'au_probe.py',
                     'au_transfer.py', 'worker_desktop.py'):
            self.assertIn(name, build_release.CORE)
        self.assertNotIn('vst2_probe.py', build_release.CORE)

    def test_extras_members(self):
        for name in ('gui_theme.py', 'macos_app.py', 'build_macos.py', 'MACOS.txt',
                     'site/assets/THIRD-PARTY-DUBIAS.txt', 'site/assets/favicon.svg', 'LICENSE'):
            self.assertIn(name, build_release.EXTRAS)

    def test_test_members(self):
        for name in ('test_auto_targets', 'test_missing', 'test_waves_repair', 'test_probe_bundle',
                     'test_clap_probe', 'test_clap_transfer', 'test_au_probe', 'test_au_wrapper',
                     'test_worker_desktop', 'test_drop_silent', 'test_macos_app', 'test_build_macos',
                     'test_gui_theme', 'test_rain_port'):
            self.assertIn(name, build_release.TESTS)
        self.assertNotIn('test_vst2_framing', build_release.TESTS)


class RequirementsTests(unittest.TestCase):
    def read_lines(self):
        text = (REPO / 'requirements-build.txt').read_text(encoding='utf-8')
        return {line.split('==')[0].strip(): line.strip() for line in text.splitlines() if line.strip()}

    def test_windows_only_packages_are_marked(self):
        lines = self.read_lines()
        for name in ('pefile', 'pywin32-ctypes'):
            self.assertIn('sys_platform == "win32"', lines[name])

    def test_cross_platform_build_tools_stay_unmarked(self):
        lines = self.read_lines()
        for name in ('pyinstaller', 'pyinstaller-hooks-contrib', 'altgraph', 'packaging', 'setuptools'):
            self.assertIn(name, lines)
            self.assertNotIn('sys_platform', lines[name])


if __name__ == '__main__':
    unittest.main()
