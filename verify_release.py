"""Exercise both release editions and create SHA256SUMS.txt for a clean distribution folder."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from build_release import CORE, EXTRAS, TESTS
from pluginconverter import VERSION


def verify(folder):
    folder = folder.resolve()
    source = folder / 'pluginconverter-source.zip'
    windows = folder / f'pluginconverter-{VERSION}-windows-x64.zip'
    portable = folder / 'pluginconverter.pyz'
    sums = folder / 'SHA256SUMS.txt'
    assets = (windows, portable, source)
    if set(folder.iterdir()) - {sums} != set(assets):
        raise ValueError('Use a clean folder containing only the three expected packages.')
    with tempfile.TemporaryDirectory(prefix='Release test ') as tmp:
        root = Path(tmp)
        for file in assets:
            with zipfile.ZipFile(file) as archive:
                names = archive.namelist()
                if archive.testzip() or len(set(names)) != len(names):
                    raise ValueError(f'Invalid package {file.name}')
                for name in names:
                    if not (root / name).resolve().is_relative_to(root.resolve()):
                        raise ValueError('Unexpected archive path')
                if file == source:
                    expected = {f'pluginconverter/{p}' for p in (*CORE, *EXTRAS)}
                    expected.update(f'pluginconverter/tests/{p}.py' for p in TESTS)
                    if set(names) != expected:
                        raise ValueError('Unexpected source files')
                    archive.extractall(root / 'source')
                elif file == portable:
                    if set(names) != {*CORE, '__main__.py'}:
                        raise ValueError('Unexpected portable files')
                else:
                    allowed = {'pluginconverter/pluginconverter.exe', 'pluginconverter/pluginscanner.exe',
                               'pluginconverter/START-HERE.txt', 'pluginconverter/THIRD-PARTY.txt'}
                    if not allowed.issubset(names) or any(n not in allowed and not n.startswith('pluginconverter/_internal/') for n in names):
                        raise ValueError('Unexpected Windows files')
                    archive.extractall(root / 'windows')
        smoke = root / 'source' / 'pluginconverter' / 'tests' / 'check_release.py'
        for command in (portable, root / 'windows' / 'pluginconverter' / 'pluginconverter.exe'):
            subprocess.run([sys.executable, '-E', '-B', '-S', smoke, command], cwd=root, check=True)
        scanner = root / 'windows' / 'pluginconverter' / 'pluginscanner.exe'
        custom = root / 'Custom plugins'
        custom.mkdir()
        sample = custom / 'Scanner check.clap'
        sample.touch()
        profile = root / 'profile'
        # Windows can report NUL as a console. A redirected file models a non-interactive scan.
        with tempfile.TemporaryFile() as answers:
            subprocess.run([scanner, custom], cwd=root, env={**os.environ, 'LOCALAPPDATA': str(profile)},
                           stdin=answers, stdout=subprocess.DEVNULL, check=True, timeout=120)
        catalog = json.loads((profile / 'pluginconverter' / 'plugins.json').read_text(encoding='utf-8'))
        if not any(row['binary_path'] == str(sample) for row in catalog['plugins']):
            raise ValueError('Scanner did not discover the custom plugin folder')
        with tempfile.TemporaryFile() as log:
            subprocess.run([scanner.with_name('pluginconverter.exe'), 'scan'], cwd=root,
                           env={**os.environ, 'LOCALAPPDATA': str(profile)}, stdin=subprocess.DEVNULL,
                           stdout=log, check=True, timeout=120)
            log.seek(0)
            rescanned = json.load(log)
        if not any(row['binary_path'] == str(sample) for row in rescanned['plugins']):
            raise ValueError('Converter did not reuse the scanner folder')
    lines = [f'{sha256(path.read_bytes()).hexdigest()}  {path.name}\n' for path in assets]
    sums.write_text(''.join(lines), encoding='ascii', newline='\n')
    print(''.join(lines))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    verify(parser.parse_args().folder)
