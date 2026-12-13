"""Run a source script, zipapp or Windows executable on an isolated synthetic project."""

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


def check(program):
    program = program.resolve(strict=True)
    command = [program] if program.suffix.lower() == '.exe' else [sys.executable, '-I', '-B', '-S', program]
    if program.suffix.lower() == '.py':
        command = [sys.executable, '-E', '-B', '-S', program]

    with tempfile.TemporaryDirectory(prefix='pluginconverter check ') as tmp:
        root = Path(tmp).resolve()

        def run(*args, expected=0):
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                result = subprocess.run([*command, *args], cwd=root, stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=err, timeout=60)
                out.seek(0)
                err.seek(0)
                data, errors = out.read(), err.read()
            if result.returncode != expected or (not expected and errors):
                raise RuntimeError(f'{args} exited {result.returncode}: {errors!r} {data[:500]!r}')
            return data

        assert run('--version').strip() == f'pluginconverter {VERSION}'.encode()
        assert b'export-saturn' in run('--help') and b'--convert-saturn' in run('relink', '--help')
        assert b'--root' in run('coverage', '--help') and b'--replace-with' in run('relink', '--help')
        assert b'--root' in run('scan', '--help')
        assert b'--try-installed' in run('convert', '--help')
        if program.suffix.lower() == '.exe':
            assert b'PyInstaller bootloader' in run('--licenses')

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
        assert plan['status_counts'] == {'relink_available': 1, 'conversion_available': 1}
        assert plan['jobs'][1]['target_candidates'][0]['binary_path'] == plugins[1]['binary_path']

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
        if program.suffix.lower() == '.exe':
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
                subprocess.run([*command, source], cwd=root, stdin=answers, stdout=log, timeout=90,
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
                # A real installation on the build computer can make this test class ambiguous.
                assert b'Multiple matching VST3' in text, text
            assert source.read_bytes() == original
    print(f'{program.name} passed release checks')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run the checks without -O so assertions are enabled.')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('program', type=Path)
    check(parser.parse_args().program)
