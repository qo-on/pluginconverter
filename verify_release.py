"""Exercise both release editions and create SHA256SUMS.txt for a clean distribution folder."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from build_release import CORE, EXTRAS, TESTS
from pluginconverter import VERSION


def contains_project_license(notices, project_license):
    """Check complete UTF-8 license text across platform newline conventions."""
    normalize = lambda data: data.replace(b'\r\n', b'\n')
    return normalize(project_license) in normalize(notices)


def verify(folder):
    folder = folder.resolve()
    source = folder / 'pluginconverter-source.zip'
    windows = folder / f'pluginconverter-{VERSION}-windows-x64.zip'
    portable = folder / 'pluginconverter.pyz'
    sums = folder / 'SHA256SUMS.txt'
    project_license = (Path(__file__).resolve().parent / 'LICENSE').read_bytes()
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
                    if archive.read('pluginconverter/LICENSE') != project_license:
                        raise ValueError('The source archive has an unexpected project license')
                    archive.extractall(root / 'source')
                elif file == portable:
                    if set(names) != {*CORE, 'LICENSE', '__main__.py'}:
                        raise ValueError('Unexpected portable files')
                    if archive.read('LICENSE') != project_license:
                        raise ValueError('The portable CLI has an unexpected project license')
                else:
                    allowed = {'pluginconverter/pluginconverter.exe',
                               'pluginconverter/START-HERE.txt', 'pluginconverter/THIRD-PARTY.txt'}
                    if [n for n in names if n.lower().endswith('.exe')] != ['pluginconverter/pluginconverter.exe']:
                        raise ValueError('Expected exactly one converter executable')
                    if any(n.lower().endswith('.pyz') for n in names):
                        raise ValueError('The Windows edition must run without a separate Python application')
                    if not allowed.issubset(names) or any(n not in allowed and not n.startswith('pluginconverter/_internal/') for n in names):
                        raise ValueError('Unexpected Windows files')
                    notices = archive.read('pluginconverter/THIRD-PARTY.txt')
                    if not contains_project_license(notices, project_license):
                        raise ValueError('The Windows edition is missing the pluginconverter GPL v2 license')
                    archive.extractall(root / 'windows')
        smoke = root / 'source' / 'pluginconverter' / 'tests' / 'check_release.py'
        for command in (portable, root / 'windows' / 'pluginconverter' / 'pluginconverter.exe'):
            subprocess.run([sys.executable, '-E', '-B', '-S', smoke, command], cwd=root, check=True)
        project = root / 'Scan test.flp'
        project.write_bytes(b'FLhd\x06\0\0\0' + bytes(6) + b'FLdt' + bytes(4))
        program = root / 'windows' / 'pluginconverter' / 'pluginconverter.exe'
        with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as answers:
            answers.write(b'0\n')
            answers.seek(0)
            subprocess.run([program, project, project], cwd=root, stdin=answers, stdout=log, check=True, timeout=120)
            log.seek(0)
            text = log.read()
            if (answers.tell() or text.count(b'Scanning this PC for installed plugins') != 2
                    or text.count(b'No compatible changes. No copy created.') != 2
                    or b'Choose an action' in text):
                raise ValueError('Dropping projects must scan each one without prompting')
            if any(path.name == 'drop.log' for path in root.rglob('drop.log')):
                raise ValueError('Dropping projects must not write drop.log beside the projects')
            log.seek(0)
            log.truncate()
            subprocess.run([program, '--menu'], cwd=root, stdin=answers, stdout=log, check=True, timeout=30)
            log.seek(0)
            text = log.read()
            if (b'Choose an action' not in text or b'Convert compatible instances' not in text
                    or b'Scanning this PC' in text or b'Saturn' in text):
                raise ValueError('Opening the converter without a project must show the menu')
    if any(path.name == 'drop.log' for path in folder.iterdir()):
        raise ValueError('The release folder must not contain drop.log')
    lines = [f'{sha256(path.read_bytes()).hexdigest()}  {path.name}\n' for path in assets]
    sums.write_text(''.join(lines), encoding='ascii', newline='\n')
    print(''.join(lines))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    verify(parser.parse_args().folder)
