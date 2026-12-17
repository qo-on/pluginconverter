import os
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

import probe_bundle


CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
CPU_ARM = 0x0000000C
ROOT = Path(os.path.abspath(os.sep)) / 'Plugins'


def thin(cputype, *, bits=64, endian='<'):
    magic = 0xFEEDFACF if bits == 64 else 0xFEEDFACE
    size = 32 if bits == 64 else 28
    return struct.pack(endian + 'I', magic) + struct.pack(endian + 'II', cputype, 0) + bytes(size - 12)


def fat(cputypes, *, fat64=False, endian='>'):
    magic = 0xCAFEBABF if fat64 else 0xCAFEBABE
    entry_size = 32 if fat64 else 20
    offset = 8 + entry_size * len(cputypes)
    table = b''
    body = b''
    for cputype in cputypes:
        if fat64:
            table += struct.pack(endian + 'IIQQII', cputype, 0, offset, 16, 0, 0)
        else:
            table += struct.pack(endian + 'IIIII', cputype, 0, offset, 16, 0)
        body += bytes(16)
        offset += 16
    return (struct.pack(endian + 'I', magic) + struct.pack(endian + 'I', len(cputypes))
            + table + body)


class MachoSlicesTests(unittest.TestCase):
    def test_thin_little_endian_64(self):
        arm = thin(CPU_ARM64)
        self.assertEqual(arm[:4], b'\xcf\xfa\xed\xfe')
        self.assertEqual(probe_bundle.macho_slices(arm), [(CPU_ARM64, 0)])
        self.assertTrue(probe_bundle.check_arch(arm, 'arm64'))
        self.assertFalse(probe_bundle.check_arch(arm, 'x86_64'))

        x86 = thin(CPU_X86_64)
        self.assertEqual(probe_bundle.macho_slices(x86), [(CPU_X86_64, 0)])
        self.assertTrue(probe_bundle.check_arch(x86, 'x86_64'))
        self.assertFalse(probe_bundle.check_arch(x86, 'arm64'))

    def test_thin_little_endian_32(self):
        data = thin(CPU_ARM, bits=32)
        self.assertEqual(data[:4], b'\xce\xfa\xed\xfe')
        self.assertEqual(probe_bundle.macho_slices(data), [(CPU_ARM, 0)])

    def test_thin_big_endian(self):
        arm = thin(CPU_ARM64, endian='>')
        self.assertEqual(arm[:4], b'\xfe\xed\xfa\xcf')
        self.assertEqual(probe_bundle.macho_slices(arm), [(CPU_ARM64, 0)])
        x86 = thin(CPU_X86_64, bits=32, endian='>')
        self.assertEqual(x86[:4], b'\xfe\xed\xfa\xce')
        self.assertEqual(probe_bundle.macho_slices(x86), [(CPU_X86_64, 0)])

    def test_fat_big_endian(self):
        data = fat([CPU_X86_64, CPU_ARM64])
        self.assertEqual(data[:4], b'\xca\xfe\xba\xbe')
        self.assertEqual(probe_bundle.macho_slices(data), [(CPU_X86_64, 0), (CPU_ARM64, 0)])
        self.assertTrue(probe_bundle.check_arch(data, 'arm64'))
        self.assertTrue(probe_bundle.check_arch(data, 'x86_64'))

    def test_fat_little_endian_swapped(self):
        data = fat([CPU_ARM64, CPU_X86_64], endian='<')
        self.assertEqual(data[:4], b'\xbe\xba\xfe\xca')
        self.assertEqual(probe_bundle.macho_slices(data), [(CPU_ARM64, 0), (CPU_X86_64, 0)])

    def test_fat64_both_byte_orders(self):
        big = fat([CPU_X86_64, CPU_ARM64], fat64=True)
        self.assertEqual(big[:4], b'\xca\xfe\xba\xbf')
        self.assertEqual(probe_bundle.macho_slices(big), [(CPU_X86_64, 0), (CPU_ARM64, 0)])
        little = fat([CPU_ARM64, CPU_X86_64], fat64=True, endian='<')
        self.assertEqual(little[:4], b'\xbf\xba\xfe\xca')
        self.assertEqual(probe_bundle.macho_slices(little), [(CPU_ARM64, 0), (CPU_X86_64, 0)])

    def test_truncated_and_unknown_headers_raise(self):
        good_fat = fat([CPU_X86_64, CPU_ARM64])
        # Re-point the first slice beyond the end of the file.
        bad_offset = bytearray(good_fat)
        struct.pack_into('>I', bad_offset, 16, len(good_fat) + 1)
        bad_size = bytearray(good_fat)
        struct.pack_into('>I', bad_size, 20, len(good_fat))
        zero_count = b'\xca\xfe\xba\xbe' + struct.pack('>I', 0)
        too_many = b'\xca\xfe\xba\xbe' + struct.pack('>I', probe_bundle.MAX_SLICES + 1)
        for data in (
            b'', b'\xcf\xfa', b'\xcf\xfa\xed\xfe', thin(CPU_ARM64)[:20],
            b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbe\x00\x00\x00\x02',
            good_fat[:-1], bytes(bad_offset), bytes(bad_size), zero_count, too_many,
            b'\x7fELF\x02\x01\x01\x00', b'not a mach-o header', b'MZ\x90\x00',
        ):
            with self.subTest(data=bytes(data)), self.assertRaises(ValueError):
                probe_bundle.macho_slices(data)

    def test_check_arch_rejects_unknown_arch_name(self):
        for arch in ('amd64', '', None, 'ARM64'):
            with self.subTest(arch=arch), self.assertRaises(ValueError):
                probe_bundle.check_arch(thin(CPU_ARM64), arch)

    def test_cpu_names(self):
        self.assertEqual(probe_bundle.cpu_name(CPU_ARM64), 'arm64')
        self.assertEqual(probe_bundle.cpu_name(CPU_X86_64), 'x86_64')
        self.assertIsNone(probe_bundle.cpu_name(0x12345678))


class FakeFS:
    def __init__(self, files=(), dirs=(), plists=None):
        self.files = {Path(path) for path in files}
        self.dirs = {Path(path) for path in dirs}
        self.plists = {Path(path): value for path, value in (plists or {}).items()}

    def is_file(self, path):
        return Path(path) in self.files

    def is_dir(self, path):
        return Path(path) in self.dirs

    def read_plist(self, path):
        return self.plists.get(Path(path))


def binary_for(fs, bundle, format, platform):
    with patch.multiple(probe_bundle, _is_file=fs.is_file, _is_dir=fs.is_dir,
                        _read_plist=fs.read_plist):
        return probe_bundle.binary_for(bundle, format, platform)


class BinaryForTests(unittest.TestCase):
    def test_windows_vst3_and_clap_bundle_layouts(self):
        vst3 = ROOT / 'Synth.vst3'
        vst3_binary = vst3 / 'Contents' / 'x86_64-win' / 'Synth.vst3'
        clap = ROOT / 'Echo.clap'
        clap_binary = clap / 'Contents' / 'x86_64-win' / 'Echo.clap'
        fs = FakeFS(files=[vst3_binary, clap_binary], dirs=[vst3, clap])
        self.assertEqual(binary_for(fs, vst3, 'VST3', 'win32'), vst3_binary)
        self.assertEqual(binary_for(fs, clap, 'CLAP', 'win32'), clap_binary)
        self.assertEqual(binary_for(fs, clap, 'clap', 'windows'), clap_binary)
        self.assertIsNone(binary_for(fs, vst3, 'CLAP', 'win32'))
        self.assertIsNone(binary_for(fs, clap, 'AU', 'win32'))

    def test_macos_layout_uses_cf_bundle_executable(self):
        bundle = ROOT / 'Synth.component'
        executable = bundle / 'Contents' / 'MacOS' / 'SynthBinary'
        plist = bundle / 'Contents' / 'Info.plist'
        fs = FakeFS(files=[executable], dirs=[bundle],
                    plists={plist: {'CFBundleExecutable': 'SynthBinary'}})
        self.assertEqual(binary_for(fs, bundle, 'AU', 'darwin'), executable)
        self.assertEqual(binary_for(fs, bundle, 'AU', 'macos'), executable)

    def test_macos_layout_falls_back_to_bundle_stem(self):
        bundle = ROOT / 'Echo.vst3'
        fallback = bundle / 'Contents' / 'MacOS' / 'Echo'
        fs = FakeFS(files=[fallback], dirs=[bundle])
        self.assertEqual(binary_for(fs, bundle, 'VST3', 'darwin'), fallback)
        for executable in ('', '.', '..', '../evil', 'sub/dir', 'sub\\dir', 'x' * 256, 7):
            with self.subTest(executable=executable):
                fs = FakeFS(files=[fallback], dirs=[bundle],
                            plists={bundle / 'Contents' / 'Info.plist':
                                    {'CFBundleExecutable': executable}})
                self.assertEqual(binary_for(fs, bundle, 'VST3', 'darwin'), fallback)

    def test_missing_bundle_or_binary_returns_none(self):
        bundle = ROOT / 'Absent.vst3'
        self.assertIsNone(binary_for(FakeFS(), bundle, 'VST3', 'win32'))
        self.assertIsNone(binary_for(FakeFS(dirs=[bundle]), bundle, 'VST3', 'win32'))
        self.assertIsNone(binary_for(FakeFS(dirs=[bundle]), bundle, 'VST3', 'darwin'))

    def test_direct_binary_path_is_used_when_suffix_matches(self):
        binary = ROOT / 'Synth.vst3'
        fs = FakeFS(files=[binary])
        self.assertEqual(binary_for(fs, binary, 'VST3', 'win32'), binary)
        self.assertIsNone(binary_for(fs, binary, 'CLAP', 'win32'))

    def test_invalid_inputs_raise(self):
        fs = FakeFS()
        bad_paths = (
            'Plugins/Synth.vst3', str(ROOT / 'Plugins' / '..' / 'Evil.vst3'),
            '\\\\server\\share\\Synth.vst3', '//server/share/Synth.vst3',
            str(ROOT / 'Synth\x00.vst3'), b'C:/Synth.vst3', 5, None, '',
        )
        for path in bad_paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                binary_for(fs, path, 'VST3', 'win32')
        for format in ('VST2', '', None, 12):
            with self.subTest(format=format), self.assertRaises(ValueError):
                binary_for(fs, ROOT / 'Synth.vst3', format, 'win32')
        for platform in ('linux', '', 'darwin-arm64', 3):
            with self.subTest(platform=platform), self.assertRaises(ValueError):
                binary_for(fs, ROOT / 'Synth.vst3', 'VST3', platform)


class LocalPathTests(unittest.TestCase):
    def test_local_path_accepts_absolute_local_paths(self):
        for suffix in ('.vst3', '.clap', '.component'):
            path = ROOT / f'Synth{suffix}'
            self.assertEqual(probe_bundle.local_path(path, suffix), path)
            self.assertEqual(probe_bundle.local_path(str(path), suffix.upper()), path)

    def test_local_path_rejects_unsafe_or_wrong_suffix(self):
        for path, suffix in (
            (ROOT / 'Synth.vst3', '.clap'), (ROOT / 'Synth', '.vst3'),
            (str(ROOT / '..' / 'Evil.vst3'), None), ('\\\\server\\share\\Synth.vst3', None),
            ('relative/Synth.vst3', None), ('', None), (b'C:/Synth.vst3', None),
            (str(ROOT / 'Synth\x00.vst3'), None),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                probe_bundle.local_path(path, suffix)


if __name__ == '__main__':
    unittest.main()