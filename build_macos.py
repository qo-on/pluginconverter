"""Build the arm64 macOS application bundle and its release zip.

Run on an arm64 macOS machine with PyInstaller installed (the release workflow
does this on the macos-15 runner). The pure helpers are importable and testable
on any platform.
"""

import argparse
import importlib.metadata
import platform
import plistlib
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


from pluginconverter import VERSION


ROOT = Path(__file__).resolve().parent
APP_NAME = 'pluginconverter'
BUNDLE_ID = 'io.github.qo-on.pluginconverter'
EXECUTABLE_NAME = 'pluginconverter'
MIN_SYSTEM_VERSION = '11.0'
CPU_ARM64 = 0x0100000C
CPU_X86_64 = 0x01000007
CPU_ARM = 0x0000000C
CPU_I386 = 0x00000007
_CPU_NAMES = {CPU_ARM64: 'arm64', CPU_X86_64: 'x86_64', CPU_ARM: 'arm', CPU_I386: 'i386'}

_DUBIAS_NOTICE = """Rain pixel effect adapted from Dubias, https://github.com/Ikaleio/dubias
Copyright (c) 2026 xqy2006
MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def info_plist(version=VERSION):
    """Return the Info.plist dictionary for the application bundle."""
    flp_type = f'{BUNDLE_ID}.flp'
    fst_type = f'{BUNDLE_ID}.fst'
    return {
        'CFBundleName': APP_NAME,
        'CFBundleDisplayName': APP_NAME,
        'CFBundleIdentifier': BUNDLE_ID,
        'CFBundleExecutable': EXECUTABLE_NAME,
        'CFBundlePackageType': 'APPL',
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleShortVersionString': str(version),
        'CFBundleVersion': str(version),
        'NSPrincipalClass': 'NSApplication',
        'LSMinimumSystemVersion': MIN_SYSTEM_VERSION,
        'NSHighResolutionCapable': True,
        'NSRequiresAquaSystemAppearance': False,
        'CFBundleDocumentTypes': [
            {
                'CFBundleTypeName': 'FL Studio project',
                'CFBundleTypeRole': 'Viewer',
                'LSHandlerRank': 'Owner',
                'CFBundleTypeExtensions': ['flp'],
                'LSItemContentTypes': [flp_type],
            },
            {
                'CFBundleTypeName': 'FL Studio plugin state',
                'CFBundleTypeRole': 'Viewer',
                'LSHandlerRank': 'Owner',
                'CFBundleTypeExtensions': ['fst'],
                'LSItemContentTypes': [fst_type],
            },
            {
                'CFBundleTypeName': 'ZIP archive',
                'CFBundleTypeRole': 'Viewer',
                'LSHandlerRank': 'Alternate',
                'CFBundleTypeExtensions': ['zip'],
                'LSItemContentTypes': ['public.zip-archive'],
            },
        ],
        'UTExportedTypeDeclarations': [
            {
                'UTTypeIdentifier': flp_type,
                'UTTypeDescription': 'FL Studio project',
                'UTTypeConformsTo': ['public.data'],
                'UTTypeTagSpecification': {'public.filename-extension': ['flp']},
            },
            {
                'UTTypeIdentifier': fst_type,
                'UTTypeDescription': 'FL Studio plugin state',
                'UTTypeConformsTo': ['public.data'],
                'UTTypeTagSpecification': {'public.filename-extension': ['fst']},
            },
        ],
    }


def merge_info_plist(base, generated):
    """Overlay the generated keys onto PyInstaller's Info.plist, keeping extras."""
    merged = dict(base or {})
    merged.update(generated or {})
    return merged


def _read_text(path):
    try:
        return Path(path).read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        return ''


def _default_python_license():
    text = _read_text(Path(sys.base_prefix) / 'LICENSE.txt')
    if text:
        return text
    return 'Python is distributed under the Python Software Foundation License Version 2.'


def _default_pyinstaller_copying():
    try:
        located = next(path.locate() for path in importlib.metadata.files('pyinstaller')
                       if path.name == 'COPYING.txt')
        text = _read_text(located)
        if text:
            return text
    except Exception:
        pass
    return 'PyInstaller is distributed under GPLv2 with a bootloader exception. See https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt'


def _default_inter_license():
    text = _read_text(ROOT / 'site' / 'assets' / 'fonts' / 'Inter-LICENSE.txt')
    if text:
        return text
    return 'The Inter font is licensed under the SIL Open Font License, Version 1.1.'


def _default_project_license():
    text = _read_text(ROOT / 'LICENSE')
    if not text:
        raise FileNotFoundError(f'The project license is required for the macOS package: {ROOT / "LICENSE"}')
    return text


def _default_dubias():
    text = _read_text(ROOT / 'site' / 'assets' / 'THIRD-PARTY-DUBIAS.txt')
    if text:
        return text
    return _DUBIAS_NOTICE.strip()


def notices_text(python_license=None, pyinstaller_copying=None, inter_license=None, dubias=None,
                 project_license=None):
    """Assemble the third-party notices shipped as THIRD-PARTY.txt."""
    sections = [
        ('CPython and bundled libraries', python_license if python_license is not None else _default_python_license()),
        ('PyInstaller bootloader', pyinstaller_copying if pyinstaller_copying is not None else _default_pyinstaller_copying()),
        ('Inter font', inter_license if inter_license is not None else _default_inter_license()),
        ('Dubias rain pixel effect', dubias if dubias is not None else _default_dubias()),
        ('pluginconverter project license (GNU GPL v2)',
         project_license if project_license is not None else _default_project_license()),
    ]
    parts = ['pluginconverter third-party notices']
    for title, body in sections:
        parts.append('')
        parts.append(title)
        parts.append('')
        parts.append(str(body).strip())
    return '\n'.join(parts) + '\n'


def pyinstaller_command(work, entry, notices, add_data_sep=':'):
    """Command that builds the windowed one-dir application bundle."""
    work = Path(work)
    return [
        sys.executable, '-m', 'PyInstaller',
        '--windowed', '--onedir', '--noupx',
        '--name', APP_NAME,
        '--specpath', str(work),
        '--workpath', str(work / 'build'),
        '--distpath', str(work / 'dist'),
        '--add-data', f'{notices}{add_data_sep}.',
        '--log-level', 'WARN',
        str(entry),
    ]


def codesign_commands(app, identifier=BUNDLE_ID):
    """Ad-hoc sign the patched bundle and verify the signature."""
    app = str(app)
    return [
        ['codesign', '--force', '--deep', '--sign', '-', '--identifier', identifier, app],
        ['codesign', '--verify', '--deep', '--strict', app],
    ]


def ditto_command(app, zip_path):
    """Archive the application with ditto, keeping the bundle wrapper folder."""
    return ['ditto', '-c', '-k', '--sequesterRsrc', '--keepParent', str(app), str(zip_path)]


def zip_layout():
    """The release zip holds pluginconverter.app/... and MACOS.txt at its root."""
    return {'app': f'{APP_NAME}.app', 'root_files': ['MACOS.txt']}


def smoke_commands(exe):
    """Commands run against the built inner executable before publishing."""
    exe = str(exe)
    return [[exe, '--version'], [exe, '--licenses'], [exe, '--help'], [exe, '--self-test']]


_MAGICS = (
    b'\xfe\xed\xfa\xce', b'\xce\xfa\xed\xfe',
    b'\xfe\xed\xfa\xcf', b'\xcf\xfa\xed\xfe',
    b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca',
    b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca',
)


def _own_cputypes(data):
    """Parse Mach-O cputypes from raw bytes; unknown data gives an empty list."""
    if len(data) < 8:
        return []
    try:
        magic = data[:4]
        if magic in (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe'):
            return [struct.unpack_from('<I', data, 4)[0]]
        if magic in (b'\xfe\xed\xfa\xcf', b'\xfe\xed\xfa\xce'):
            return [struct.unpack_from('>I', data, 4)[0]]
        if magic in (b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca'):
            endian = '>' if magic == b'\xca\xfe\xba\xbe' else '<'
            count = struct.unpack_from(endian + 'I', data, 4)[0]
            if not 0 < count <= 64 or len(data) < 8 + 20 * count:
                return []
            return [struct.unpack_from(endian + 'I', data, 8 + 20 * index)[0] for index in range(count)]
        if magic in (b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca'):
            endian = '>' if magic == b'\xca\xfe\xba\xbf' else '<'
            count = struct.unpack_from(endian + 'I', data, 4)[0]
            if not 0 < count <= 64 or len(data) < 8 + 32 * count:
                return []
            return [struct.unpack_from(endian + 'I', data, 8 + 32 * index)[0] for index in range(count)]
    except (struct.error, IndexError):
        return []
    return []


def macho_cputypes(source):
    """Return the cputype of every Mach-O slice in a path or bytes."""
    data = source if isinstance(source, (bytes, bytearray)) else None
    try:
        import probe_bundle
        slices = probe_bundle.macho_slices(source)
        return [int(cputype) for cputype, _subtype in slices]
    except Exception:
        pass
    if data is None:
        try:
            data = Path(source).read_bytes()
        except OSError:
            return []
    return _own_cputypes(bytes(data))


def is_macho(source):
    """Whether the first bytes of source look like a Mach-O or fat binary."""
    if isinstance(source, (bytes, bytearray)):
        data = bytes(source[:4])
    else:
        try:
            with Path(source).open('rb') as stream:
                data = stream.read(4)
        except OSError:
            return False
    return data in _MAGICS


def macho_files(root):
    """Every Mach-O/fat file below root, sorted by path."""
    root = Path(root)
    return [path for path in sorted(root.rglob('*')) if path.is_file() and is_macho(path)]


def lipo_arches(path):
    """Architecture names present in a Mach-O file (thin or fat)."""
    names = set()
    for cputype in macho_cputypes(Path(path)):
        names.add(_CPU_NAMES.get(cputype, f'0x{cputype:08x}'))
    return names


def verify_archs(app):
    """Require an arm64 slice in every Mach-O file in the bundle; returns those files."""
    app = Path(app)
    files = macho_files(app)
    if not files:
        raise ValueError(f'No Mach-O files were found in {app}')
    problems = []
    for path in files:
        arches = lipo_arches(path)
        if 'arm64' not in arches:
            problems.append(f'{path}: {", ".join(sorted(arches)) or "unrecognized Mach-O"}')
    if problems:
        raise ValueError('Every Mach-O in the macOS build must contain an arm64 slice:\n'
                         + '\n'.join(problems))
    return files


def _smoke(exe, work):
    """Run the built executable's read-only commands and validate their output."""
    outputs = {}
    for command in smoke_commands(exe):
        result = subprocess.run(command, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, timeout=120)
        if result.returncode != 0:
            raise RuntimeError(f'{command} exited {result.returncode}: {result.stderr}')
        outputs[command[1]] = result.stdout
    expected = f'pluginconverter {VERSION}'
    if outputs['--version'].strip() != expected:
        raise RuntimeError(f'Unexpected --version output: {outputs["--version"]!r}')
    if 'PyInstaller bootloader' not in outputs['--licenses']:
        raise RuntimeError('The bundled --licenses output is missing the PyInstaller notice')
    if _default_project_license() not in outputs['--licenses']:
        raise RuntimeError('The bundled --licenses output is missing the pluginconverter GPL v2 license')
    if 'export-saturn' not in outputs['--help']:
        raise RuntimeError('The bundled --help output is missing the command list')
    if 'self-test ok' not in outputs['--self-test']:
        raise RuntimeError(f'Unexpected --self-test output: {outputs["--self-test"]!r}')


def build(destination):
    if sys.platform != 'darwin' or platform.machine() != 'arm64' or sys.maxsize <= 2**32:
        raise SystemExit('Build the macOS package on an arm64 macOS machine.')
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    name = f'pluginconverter-{VERSION}-macos-arm64.zip'
    target = destination / name
    if target.exists():
        raise FileExistsError(f'Choose a fresh output directory. {name} already exists.')
    readme = ROOT / 'MACOS.txt'
    if not readme.is_file():
        raise SystemExit(f'MACOS.txt is required in the zip root but is missing: {readme}')
    entry = ROOT / 'macos_app.py'
    with tempfile.TemporaryDirectory(prefix='pluginconverter-build-') as tmp:
        work = Path(tmp)
        notices = work / 'THIRD-PARTY.txt'
        notices.write_text(notices_text(), encoding='utf-8')
        subprocess.run(pyinstaller_command(work, entry, notices), cwd=ROOT, check=True)
        app = work / 'dist' / f'{APP_NAME}.app'
        if not app.is_dir():
            raise RuntimeError(f'PyInstaller did not create {app}')
        plist_path = app / 'Contents' / 'Info.plist'
        with plist_path.open('rb') as stream:
            base = plistlib.load(stream)
        with plist_path.open('wb') as stream:
            plistlib.dump(merge_info_plist(base, info_plist(VERSION)), stream,
                          fmt=plistlib.FMT_BINARY, sort_keys=False)
        for command in codesign_commands(app):
            subprocess.run(command, cwd=ROOT, check=True)
        verify_archs(app)
        exe = app / 'Contents' / 'MacOS' / EXECUTABLE_NAME
        if not exe.is_file():
            raise RuntimeError(f'The built bundle has no inner executable: {exe}')
        _smoke(exe, work)
        check_release = ROOT / 'tests' / 'check_release.py'
        subprocess.run([sys.executable, '-B', '-S', str(check_release), str(exe)], cwd=ROOT, check=True)
        zip_path = work / 'dist' / name
        if zip_path.exists():
            zip_path.unlink()
        subprocess.run(ditto_command(app, zip_path), cwd=ROOT, check=True)
        layout = zip_layout()
        with zipfile.ZipFile(zip_path, 'a', compression=zipfile.ZIP_DEFLATED) as archive:
            for member in layout['root_files']:
                archive.write(ROOT / member, member)
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            expected_prefix = layout['app'] + '/'
            if not any(entry.startswith(expected_prefix) for entry in names):
                raise ValueError('The macOS zip must contain pluginconverter.app/')
            if any(member not in names for member in layout['root_files']):
                raise ValueError('The macOS zip must contain MACOS.txt at its root')
        payload = zip_path.read_bytes()
        with target.open('xb') as stream:
            stream.write(payload)
        if target.read_bytes() != payload:
            raise ValueError(f'Publication failed for {target}')
    print(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    build(parser.parse_args().destination)
