"""Resolve local plugin bundle binaries and inspect Mach-O architecture slices."""

from __future__ import annotations

import os
import plistlib
import struct
import sys
from pathlib import Path


FORMATS = {'VST3': '.vst3', 'CLAP': '.clap', 'AU': '.component'}
_PLATFORMS = {
    'win32': 'win32', 'windows': 'win32',
    'darwin': 'darwin', 'macos': 'darwin', 'mac': 'darwin',
}
MAX_SLICES = 64

CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
CPU_ARM = 0x0000000C
CPU_I386 = 0x00000007
_CPU_NAMES = {CPU_ARM64: 'arm64', CPU_X86_64: 'x86_64', CPU_ARM: 'arm', CPU_I386: 'i386'}
_CPU_TYPES = {name: cpu for cpu, name in _CPU_NAMES.items()}

# The same numeric magic appears in either byte order depending on the file's
# own endianness, so dispatch on the raw bytes instead of one integer parse.
_THIN_HEADERS = {
    b'\xcf\xfa\xed\xfe': ('<', 32),  # 64-bit little-endian
    b'\xce\xfa\xed\xfe': ('<', 28),  # 32-bit little-endian
    b'\xfe\xed\xfa\xcf': ('>', 32),  # 64-bit big-endian
    b'\xfe\xed\xfa\xce': ('>', 28),  # 32-bit big-endian
}
# magic bytes -> (entry endianness, entry size, entry format)
_FAT_HEADERS = {
    b'\xca\xfe\xba\xbe': ('>', 20, 'IIIII'),
    b'\xbe\xba\xfe\xca': ('<', 20, 'IIIII'),
    b'\xca\xfe\xba\xbf': ('>', 32, 'IIQQII'),
    b'\xbf\xba\xfe\xca': ('<', 32, 'IIQQII'),
}


def _is_file(path) -> bool:
    return Path(path).is_file()


def _is_dir(path) -> bool:
    return Path(path).is_dir()


def _read_plist(path):
    try:
        with open(path, 'rb') as stream:
            return plistlib.load(stream)
    except Exception:
        return None


def local_path(path, suffix=None) -> Path:
    """Return an absolute local path or raise ValueError for unsafe input."""
    if isinstance(path, (bytes, bytearray)) or not isinstance(path, (str, os.PathLike)):
        raise ValueError('Invalid plugin path')
    text = os.fspath(path)
    if not isinstance(text, str) or not text or '\0' in text:
        raise ValueError('Invalid plugin path')
    if text.startswith('\\\\') or text.startswith('//'):
        raise ValueError('Expected an absolute local plugin path')
    result = Path(text)
    if not result.is_absolute() or '..' in result.parts or result.anchor.startswith('\\\\'):
        raise ValueError('Expected an absolute local plugin path')
    if suffix is not None and result.suffix.lower() != suffix.lower():
        raise ValueError(f'Expected a local {suffix} plugin path')
    return result


def _format_suffix(format):
    if not isinstance(format, str) or format.upper() not in FORMATS:
        raise ValueError('Unsupported plugin bundle format')
    return FORMATS[format.upper()]


def _platform_name(platform):
    value = sys.platform if platform is None else platform
    if not isinstance(value, str) or value not in _PLATFORMS:
        raise ValueError('Unsupported platform for plugin bundles')
    return _PLATFORMS[value]


def _bundle_executable(bundle: Path, fallback: str) -> str:
    info = _read_plist(bundle / 'Contents' / 'Info.plist')
    if isinstance(info, dict):
        name = info.get('CFBundleExecutable')
        if (isinstance(name, str) and name and len(name) <= 255 and name not in ('.', '..')
                and '/' not in name and '\\' not in name and '\0' not in name):
            return name
    return fallback


def binary_for(bundle, format, platform=None):
    """Return the local plugin binary inside a bundle, or None when it is absent.

    Unsafe or malformed input (NUL bytes, relative paths, '..' parts, UNC paths,
    unknown formats and unknown platforms) raises ValueError. A valid but
    missing bundle or binary returns None.
    """
    path = local_path(bundle)
    suffix = _format_suffix(format)
    name = _platform_name(platform)
    if _is_file(path):
        return path if path.suffix.lower() == suffix else None
    if not _is_dir(path):
        return None
    if name == 'win32':
        if suffix == '.component':
            return None
        candidate = path / 'Contents' / 'x86_64-win' / (path.stem + suffix)
    else:
        executable = _bundle_executable(path, path.stem)
        candidate = path / 'Contents' / 'MacOS' / executable
    return candidate if _is_file(candidate) else None


def cpu_name(cputype: int):
    """Return the architecture name for a Mach-O cputype, or None if unknown."""
    return _CPU_NAMES.get(cputype)


def _read_source(source) -> bytes:
    if isinstance(source, (bytes, bytearray, memoryview)):
        return bytes(source)
    if isinstance(source, (str, os.PathLike)):
        try:
            return Path(source).read_bytes()
        except OSError as exc:
            raise ValueError(f'Cannot read Mach-O file: {exc}') from exc
    raise ValueError('Expected Mach-O bytes or a file path')


def macho_slices(source) -> list[tuple[int, int]]:
    """Return (cputype, cpusubtype) for each Mach-O slice in bytes or a file.

    Thin 32/64-bit Mach-O files in either byte order and fat/fat64 headers in
    either byte order are recognized. Truncated files, out-of-bounds slices
    and unknown magics raise ValueError.
    """
    data = _read_source(source)
    if len(data) < 4:
        raise ValueError('Truncated Mach-O header')
    magic = data[:4]
    thin = _THIN_HEADERS.get(magic)
    if thin is not None:
        endian, header_size = thin
        if len(data) < header_size:
            raise ValueError('Truncated Mach-O header')
        cputype, cpusubtype = struct.unpack_from(endian + 'II', data, 4)
        return [(cputype, cpusubtype)]

    fat = _FAT_HEADERS.get(magic)
    if fat is not None:
        endian, entry_size, entry_format = fat
        if len(data) < 8:
            raise ValueError('Truncated Mach-O fat header')
        count, = struct.unpack_from(endian + 'I', data, 4)
        if not 0 < count <= MAX_SLICES:
            raise ValueError('Invalid Mach-O fat slice count')
        header_end = 8 + entry_size * count
        if len(data) < header_end:
            raise ValueError('Truncated Mach-O fat header')
        slices = []
        for index in range(count):
            values = struct.unpack_from(endian + entry_format, data, 8 + entry_size * index)
            cputype, cpusubtype, start, size = values[:4]
            if size == 0 or start < header_end or start > len(data) or size > len(data) - start:
                raise ValueError('Mach-O fat slice is outside the file bounds')
            slices.append((cputype, cpusubtype))
        return slices

    raise ValueError('Unknown Mach-O magic')


def check_arch(source, arch: str = 'arm64') -> bool:
    """Return whether a Mach-O file or bytes contains a slice for the arch."""
    if not isinstance(arch, str) or arch not in _CPU_TYPES:
        raise ValueError('Unknown architecture name')
    wanted = _CPU_TYPES[arch]
    return any(cputype == wanted for cputype, _subtype in macho_slices(source))
