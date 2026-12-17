"""Create the x64 Windows executable in a fresh destination directory."""

import argparse
import importlib.metadata
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import zipfile

from pluginconverter import VERSION


ROOT = Path(__file__).resolve().parent


def build(destination, single_file=False):
    if sys.platform != 'win32' or platform.machine().lower() != 'amd64' or sys.maxsize <= 2**32:
        raise SystemExit('Use an x64 Python installation on x64 Windows.')
    name = f'pluginconverter-{VERSION}-windows-x64'
    destination = destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / (name + ('.exe' if single_file else '.zip'))
    if target.exists():
        raise FileExistsError(target)
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    bootloader_license = next(p.locate() for p in importlib.metadata.files('pyinstaller')
                              if p.name == 'COPYING.txt')
    with tempfile.TemporaryDirectory(prefix='pluginconverter-build-') as tmp:
        work = Path(tmp)
        notices = work / 'THIRD-PARTY.txt'
        notices.write_text('CPython and bundled libraries\n\n' + python_license.read_text(encoding='utf-8')
                           + '\n\nPyInstaller bootloader\n\n' + bootloader_license.read_text(encoding='utf-8'),
                           encoding='utf-8')
        mode = '--onefile' if single_file else '--onedir'
        # PyInstaller 6.x: console subsystem, but the console is hidden when the
        # process owns it (Explorer drop or double-click). A shared cmd console stays visible.
        subprocess.run([sys.executable, '-m', 'PyInstaller', mode, '--console', '--hide-console', 'hide-early', '--noupx',
                        '--name', 'pluginconverter', '--specpath', work, '--workpath', work / 'build',
                        '--distpath', work / 'dist', '--add-data', f'{notices}:.',
                        '--log-level', 'WARN', ROOT / 'windows_console.py'], cwd=ROOT, check=True)
        folder = work / 'dist' / 'pluginconverter'
        built = (work / 'dist' if single_file else folder) / 'pluginconverter.exe'
        subprocess.run([built, '--version'], cwd=work, check=True)
        subprocess.run([built, '--licenses'], cwd=work, stdout=subprocess.DEVNULL, check=True)
        if single_file:
            with target.open('xb') as stream:
                stream.write(built.read_bytes())
        else:
            with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted(folder.rglob('*')):
                    if path.is_file():
                        archive.write(path, path.relative_to(folder.parent))
                archive.write(ROOT / 'WINDOWS.txt', 'pluginconverter/START-HERE.txt')
                archive.write(notices, 'pluginconverter/THIRD-PARTY.txt')
    print(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--single-file', action='store_true', help='Needs writable executable temp storage on startup')
    args = parser.parse_args()
    build(args.destination, args.single_file)
