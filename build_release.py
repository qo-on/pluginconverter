"""Build and verify a source archive and a standard-library Python zipapp."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent
CORE = ('pluginconverter.py', 'flp_events.py', 'package_copy.py', 'saturn_preset.py', 'fl_database.py',
        'native_fl.py', 'vst3_preset.py', 'preset_transfer.py', 'vst3_probe.py',
        'probe_bundle.py', 'clap_probe.py', 'clap_transfer.py', 'au_probe.py', 'au_transfer.py',
        'worker_desktop.py')
EXTRAS = ('README.md', 'README.ru.md', 'CONVERSION-ARCHITECTURE.md', 'build_release.py',
          'windows_console.py', 'gui.py', 'gui_model.py', 'build_windows.py', 'requirements-build.txt',
          'WINDOWS.txt', 'RELEASE.md', 'CHANGELOG.md', '.gitignore', '.gitattributes',
          '.github/workflows/release.yml', '.github/workflows/pages.yml', '.github/ISSUE_TEMPLATE/bug_report.md',
          'site/index.html', 'site/ru/index.html', 'site/.nojekyll',
          'site/assets/styles.css', 'site/assets/site.js', 'site/assets/desktop-window.png',
          'site/assets/fonts/inter-latin-wght-normal.woff2', 'site/assets/fonts/inter-cyrillic-wght-normal.woff2',
          'site/assets/fonts/Inter-LICENSE.txt',
          'tests/check_release.py', 'verify_release.py',
          'tests/native/clap_fixture.c',
          'gui_theme.py', 'macos_app.py', 'build_macos.py', 'MACOS.txt',
          'site/assets/THIRD-PARTY-DUBIAS.txt', 'site/assets/favicon.svg', 'LICENSE')
TESTS = ('test_fl_database', 'test_flp_events', 'test_inspection_paths', 'test_package_copy',
         'test_platform_paths', 'test_pluginconverter', 'test_relink', 'test_saturn_preset', 'test_wrapper_metadata',
         'test_guided', 'test_native_fl', 'test_vst3_preset', 'test_mixed', 'test_transfer', 'test_convert',
         'test_pro_q', 'test_generic_matching', 'test_gui_model', 'test_site',
         'test_auto_targets', 'test_missing', 'test_waves_repair', 'test_probe_bundle', 'test_clap_probe',
         'test_clap_transfer', 'test_au_probe', 'test_au_wrapper', 'test_worker_desktop', 'test_drop_silent',
          'test_macos_app', 'test_build_macos', 'test_gui_theme', 'test_rain_port', 'test_macos_native',
          'test_build_release')


def build_archive(path, members):
    with zipfile.ZipFile(path, 'x') as archive:
        for name, data in sorted(members.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(path) as archive:
        if archive.namelist() != sorted(members) or any(archive.read(k) != v for k, v in members.items()):
            raise ValueError(f'Archive verification failed for {path}')


def app_members():
    """Return the portable zipapp payload, including its project license."""
    return {**{name: (ROOT / name).read_bytes() for name in CORE},
            'LICENSE': (ROOT / 'LICENSE').read_bytes(),
            '__main__.py': b'from pluginconverter import main\nraise SystemExit(main())\n'}


def source_members():
    """Return the source archive payload, including every declared test."""
    files = (*CORE, *EXTRAS, *(f'tests/{name}.py' for name in TESTS))
    return {f'pluginconverter/{name}': (ROOT / name).read_bytes() for name in files}


def build(destination):
    destination.mkdir(parents=True, exist_ok=True)
    app = app_members()
    source = source_members()
    with tempfile.TemporaryDirectory(prefix='pluginconverter test ') as temp:
        staging = Path(temp) / 'Portable \u97f3'
        staging.mkdir()
        bundle, executable = staging / 'pluginconverter-source.zip', staging / 'pluginconverter.pyz'
        build_archive(bundle, source)
        build_archive(executable, app)
        with zipfile.ZipFile(bundle) as archive:
            archive.extractall(staging)
        python = [sys.executable, '-E', '-B', '-S', '-W', 'error']
        subprocess.run([*python, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=staging / 'pluginconverter', check=True)
        subprocess.run([*python, executable, '--help'], cwd=temp, check=True)
        for archive in (bundle, executable):
            if (destination / archive.name).exists():
                raise FileExistsError(f'Choose a fresh output directory. {archive.name} already exists.')
        for archive in (bundle, executable):
            output = destination / archive.name
            payload = archive.read_bytes()
            with output.open('xb') as stream:
                stream.write(payload)
            if output.read_bytes() != payload:
                raise ValueError(f'Publication failed for {output}')
            print(f'{hashlib.sha256(payload).hexdigest()}  {output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    build(parser.parse_args().destination)
