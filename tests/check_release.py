"""Run a source script, zipapp or native executable on an isolated synthetic project."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pluginconverter import VERSION
from test_flp_events import CLAP, VST3, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp


_MACHO_MAGICS = (
    b'\xfe\xed\xfa\xce', b'\xce\xfa\xed\xfe',
    b'\xfe\xed\xfa\xcf', b'\xcf\xfa\xed\xfe',
    b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca',
    b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca',
)


def program_kind(program):
    """Classify a program by its magic bytes: 'pe', 'macho' or 'script'."""
    try:
        with Path(program).open('rb') as stream:
            head = stream.read(4)
    except OSError:
        return 'script'
    if head[:2] == b'MZ':
        return 'pe'
    if head in _MACHO_MAGICS:
        return 'macho'
    return 'script'


def _command_for(program, kind):
    if kind != 'script':
        return [str(program)]
    if program.suffix.lower() == '.py':
        return [sys.executable, '-E', '-B', '-S', str(program)]
    return [sys.executable, '-I', '-B', '-S', str(program)]


def check(program):
    program = program.resolve(strict=True)
    kind = program_kind(program)
    command = _command_for(program, kind)

    with tempfile.TemporaryDirectory(prefix='pluginconverter check ') as tmp:
        root = Path(tmp).resolve()

        def invoke(*args, expected=0):
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                result = subprocess.run([*command, *args], cwd=root, stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=err, timeout=90)
                out.seek(0)
                err.seek(0)
                data, errors = out.read(), err.read()
            if result.returncode != expected or (not expected and errors):
                raise RuntimeError(f'{args} exited {result.returncode}: {errors!r} {data[:500]!r}')
            return data, errors

        def run(*args, expected=0):
            return invoke(*args, expected=expected)[0]

        assert run('--version').strip() == f'pluginconverter {VERSION}'.encode()
        assert b'export-saturn' in run('--help') and b'--convert-saturn' in run('relink', '--help')
        assert b'--root' in run('coverage', '--help') and b'--replace-with' in run('relink', '--help')
        assert b'--root' in run('scan', '--help')
        assert b'--try-installed' in run('convert', '--help')
        assert b'--to-format' in run('convert', '--help') and b'--to-format' in run('plan', '--help')
        if kind != 'script':
            assert b'PyInstaller bootloader' in run('--licenses')
            menu = run('--menu')
            assert b'Choose an action' in menu, menu
            assert b'Convert compatible instances to installed formats and repair plugin paths' in menu, menu

        targets = root / 'targets.json'
        plugins = []
        for name, cid in [('Echo', '00112233445566778899AABBCCDDEEFF'),
                          ('Saturn 2', '8D067533D8A0491DBAA36C064C6ABBFB')]:
            binary = root / f'{name} \u97f3.vst3'
            binary.touch()
            plugins.append(dict(name=name, format='VST3', binary_path=str(binary), binary_exists=True,
                                plugin_id=cid, plugin_id_namespace='VST3 CID'))
        targets.write_text(json.dumps({'plugins': plugins}), encoding='utf-8')

        values = struct.pack('<951f', *(i / 951 for i in range(951)))
        state = (struct.pack('<I4sII', 0, b'FFBS', 1, 951) + values
                 + struct.pack('<4sII', b'FS2a', 3, 4) + b'Test'
                 + struct.pack('<iIII4sIII', -1, 1, 0, 1, b'CuSV', 1, 1, 14)
                 + b'_PerTrackIndex\x02\0\0\0-1')
        clap = CLAP | {53: state, 54: b'Saturn 2', 55: b'/Mac/Saturn 2.clap', 56: b'FabFilter',
                       58: b'com.FabFilter.preset-discovery.Saturn.2'}
        source = root / 'Test project.zip'
        with zipfile.ZipFile(source, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('song.flp', synthetic_flp(wrapper_events(wrapper_payload(VST3))
                                                       + wrapper_events(wrapper_payload(clap))))
            archive.writestr('samples/\u97f3.wav', bytes(range(256)))
        original = source.read_bytes()
        report = json.loads(run('inspect', source))
        assert report['projects'][0]['event_stream']['recognized_wrappers'] == 2

        plan = json.loads(run('plan', source, '--targets', targets, '--to-format', 'VST3'))
        assert plan['plan_version'] == 2, plan.get('plan_version')
        assert plan['tool_version'] == VERSION, plan.get('tool_version')
        assert isinstance(plan['readback_available'], bool), plan.get('readback_available')
        assert isinstance(plan['missing'], list), plan.get('missing')
        assert isinstance(plan['missing_count'], int), plan.get('missing_count')
        assert plan['status_counts'] == {'relink_available': 1, 'conversion_available': 1}, plan['status_counts']
        jobs = plan['jobs']
        assert jobs[0]['action'] == 'relink', jobs[0]
        assert jobs[1]['action'] == 'convert' and jobs[1]['target_format'] == 'VST3', jobs[1]
        assert jobs[1]['target_candidates'][0]['binary_path'] == plugins[1]['binary_path']
        for job in jobs:
            for key in ('action', 'target_format', 'target_identity', 'operation', 'verification',
                        'requires_readback', 'missing', 'installed_formats', 'installed_candidates',
                        'saved_version_hint', 'installed_version', 'version_diff', 'version_source'):
                assert key in job, (key, sorted(job))
            assert job['action'] in {'convert', 'relink', 'already_linked', 'blocked'}, job['action']
            assert isinstance(job['requires_readback'], bool)
            assert isinstance(job['installed_formats'], list)
            assert isinstance(job['installed_candidates'], list)
        invalid_output = root / 'invalid.zip'
        _, errors = invoke('convert', source, '--targets', targets, '-o', invalid_output,
                           '--to-format', 'vst2', expected=2)
        assert b'Invalid --to-format value: vst2. Choose auto, vst3' in errors, errors
        assert (b'Choose auto, vst3 or clap.' in errors
                or b'Choose auto, vst3, clap or au.' in errors), errors
        assert not invalid_output.exists()
        _, errors = invoke('plan', source, '--to-format', 'bogus', expected=2)
        assert b'Invalid --to-format value: bogus. Choose auto, vst3' in errors, errors
        assert (b'Choose auto, vst3 or clap.' in errors
                or b'Choose auto, vst3, clap or au.' in errors), errors

        preset = root / 'Saturn 2.vstpreset'
        receipt = json.loads(run('export-saturn', source, '-o', preset))
        saved = preset.read_bytes()
        assert saved[60:3864] == values and receipt['parameter_sha256'] == sha256(values).hexdigest()
        run('export-saturn', source, '-o', preset, expected=2)
        assert preset.read_bytes() == saved

        for convert in (False, True):
            output = root / ('converted.zip' if convert else 'relinked.zip')
            args = ['relink', source, '--targets', targets, '-o', output]
            if convert:
                args.append('--convert-saturn')
            receipt = json.loads(run(*args))
            assert receipt['format_changes'] == int(convert)
            result = json.loads(run('inspect', output))['projects'][0]['references']
            assert result[0]['path'] == plugins[0]['binary_path']
            assert result[1]['path'] == (plugins[1]['binary_path'] if convert else clap[55].decode())
            assert result[1]['format'] == ('VST3' if convert else 'CLAP')
            with zipfile.ZipFile(output) as archive:
                assert archive.read('samples/\u97f3.wav') == bytes(range(256))
                assert (saved[48:3876] if convert else state) in archive.read('song.flp')
            if convert:
                recovered = root / 'Recovered.vstpreset'
                index = str(result[1]['wrapper']['event_index'])
                run('export-vst3', output, '--event-index', index, '-o', recovered)
                assert recovered.read_bytes() == saved
            before = output.read_bytes()
            run(*args, expected=2)
            assert output.read_bytes() == before
        assert source.read_bytes() == original
        copy = root / 'Format conversion.zip'
        receipt = json.loads(run('convert', source, '--targets', targets, '-o', copy))
        assert receipt['format_changes'] == 1 and not receipt['skipped']
        assert receipt['changes'][-1]['verification'] == 'source_state_reconstructed'
        with zipfile.ZipFile(copy) as archive:
            assert archive.read('samples/\u97f3.wav') == bytes(range(256))
            assert values in archive.read('song.flp')
        if kind == 'pe' and sys.platform == 'win32':
            # A synthetic bundle is sufficient for the built-in conversion. Never load native code here.
            folder = root / 'Fixtures' / 'Effect.vst3' / 'Contents' / 'Resources'
            folder.mkdir(parents=True)
            metadata = {'Factory Info': {'Vendor': 'FabFilter'}, 'Classes': [
                {'Name': 'Saturn 2', 'CID': plugins[1]['plugin_id'], 'Category': 'Audio Module Class',
                 'Sub Categories': ['Fx']}]}
            (folder / 'moduleinfo.json').write_text(json.dumps(metadata), encoding='utf-8')
            with tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as answers:
                answers.write(b'no input expected\n')
                answers.seek(0)
                subprocess.run([*command, source], cwd=root, stdin=answers, stdout=log, timeout=120,
                               env=dict(os.environ, VST3_PATH=str(root / 'Fixtures')), check=True)
                log.seek(0)
                text = log.read()
                assert answers.tell() == 0 and b'Choose an action' not in text and b'Export ' not in text
            dropped = root / 'Test project - VST3.zip'
            if dropped.exists():
                first, second = json.loads(run('inspect', dropped))['projects'][0]['references']
                assert first['path'] == VST3[55].decode() and first['format'] == 'VST3'
                assert second['format'] == 'VST3' and second['path'] == str(folder.parents[1])
                with zipfile.ZipFile(dropped) as archive:
                    assert values in archive.read('song.flp')
                    assert archive.read('samples/\u97f3.wav') == bytes(range(256))
            else:
                # A real installation on the build computer can make this test class ambiguous;
                # the drop then leaves the project unchanged and says why.
                assert b'Multiple matching VST3' in text or b'No copy created' in text, text
            assert source.read_bytes() == original
    print(f'{program.name} passed release checks')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run the checks without -O so assertions are enabled.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('program', type=Path)
    check(parser.parse_args().program)
