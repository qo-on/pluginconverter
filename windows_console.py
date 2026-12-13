"""Interactive Windows entry point. Explicit commands use the regular CLI."""

import json
from pathlib import Path
import sys
import tempfile
import zipfile

import pluginconverter as port


def default_database():
    documents = Path.home() / 'Documents'
    if sys.platform == 'win32':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Image-Line\Shared\Paths') as key:
                base = Path(winreg.QueryValueEx(key, 'Shared data')[0])
        except OSError:
            base = documents / 'Image-Line'
    else:
        base = documents / 'Image-Line'
    database = base / 'FL Studio' / 'Presets' / 'Plugin database'
    return database if (database / 'Installed').is_dir() else None


def available_path(project, label, suffix):
    first = project.with_name(project.stem + label + suffix)
    result = first
    number = 1
    while result.exists() or result.is_symlink():
        number += 1
        result = first.with_name(f'{first.stem} ({number}){suffix}')
    return result


def confirm(question):
    return input(question + ' [y/N] ').strip().casefold() in {'y', 'yes'}


def guided(project):
    if not project.is_file() or project.suffix.lower() not in {'.flp', '.zip'}:
        raise ValueError('Choose an existing FLP or ZIP file.')
    database = default_database()
    print('Reading installed plugin metadata. No plugins will be opened.')
    if database:
        print(f'Using {database}')
    else:
        print('FL Studio database unavailable. Some installed plugins may lack class IDs.')
    catalog = port.inventory_plugins(database=database)
    with tempfile.TemporaryDirectory(prefix='pluginconverter-') as folder:
        targets = Path(folder) / 'local.json'
        targets.write_text(json.dumps(catalog), encoding='utf-8')
        report = port.report_for(project, targets)
        if report['projects_found'] != 1:
            raise ValueError('Choose one FLP or a ZIP containing exactly one FLP.')
        details = report['projects'][0]
        if not details['event_stream']['byte_identical_round_trip']:
            raise ValueError('This project layout could not be verified. Use the inspect command for details.')
        plan = port.conversion_plan(report, 'VST3')
        print(f"\n{project.name}    {len(plan['jobs'])} plugin references")
        if catalog['warnings']:
            print(f"Skipped or incomplete database records: {len(catalog['warnings'])}")
        presets = []
        saturn_targets = []
        for job in plan['jobs']:
            wrapper = job.get('wrapper') or {}
            hint = wrapper.get('mixer_hint')
            location = f"Insert {hint['insert_index']}, slot {hint['slot_number']}" if hint else 'Location unknown'
            status = job['status']
            name = job['source_plugin']
            action = {'already_linked': 'Already linked', 'relink_available': 'Can relink',
                      'no_name_match': 'No installed match', 'ambiguous_target': 'Multiple matches'}.get(status, job['reason'])
            if wrapper.get('preset_export'):
                presets.append(wrapper['event_index'])
                action = 'Separate Saturn 2 preset available'
                if job.get('experimental_saturn_target'):
                    saturn_targets.append(job['experimental_saturn_target'])
                    action = 'CLAP to VST3 available (experimental)'
            print(f'  {location}   {name}   {action}')
            if status == 'relink_available':
                print(f"    {job['source_path']}  ->  {job['target_candidates'][0]['binary_path']}")
            if job.get('experimental_saturn_target'):
                print(f"    {job['source_path']}  ->  {job['experimental_saturn_target']}")
        print('\nThe original stays unchanged. Unmatched plugins and automation stay in place.')
        count = plan['status_counts'].get('relink_available', 0)
        convert = False
        if saturn_targets and len(saturn_targets) == len(presets):
            print('Experimental Saturn 2.1.3 conversion. Verify sound and automation in FL Studio.')
            convert = confirm(f'Replace {len(presets)} Saturn 2 CLAP instance(s) with VST3 inside the new project?')
        if count or convert:
            label = ' - Saturn VST3 test' if convert else ' - relinked'
            output = available_path(project, label, project.suffix)
            print(f'VST3 paths to update: {count}. Saturn CLAP instances to replace: {len(presets) if convert else 0}.')
            if presets and not convert:
                print('Saturn 2 will remain CLAP in this copy.')
            if confirm(f'Save a new copy named {output.name}?'):
                port.relink_project(project, targets, output, expected_flp=details['flp_sha256'], convert_saturn=convert)
                print(f'Saved {output}\nCheck the new copy in FL Studio before use.')
        for event in presets:
            output = available_path(project, f' - Saturn 2 ({event})', '.vstpreset')
            if confirm(f'Export {output.name} separately?'):
                port.export_saturn(project, None, output, event, expected_flp=details['flp_sha256'])
                print(f'Saved {output}. Preset export creates a separate file.')


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    args = sys.argv[1:]
    if args == ['--licenses'] and getattr(sys, 'frozen', False):
        print((Path(__file__).parent / 'THIRD-PARTY.txt').read_text(encoding='utf-8'))
        return 0
    dropped = len(args) == 1 and Path(args[0]).suffix.lower() in {'.flp', '.zip'}
    if args and not dropped:
        return port.main(args)
    print(f'pluginconverter {port.VERSION}   |   FL Studio project check\n')
    result = 0
    try:
        name = args[0] if dropped else input('Drag one FLP or ZIP here and press Enter. ').strip().strip('"')
        if name:
            guided(Path(name).absolute())
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        print(f'Could not finish. {error}')
        result = 2
    except (EOFError, KeyboardInterrupt):
        print('\nCancelled.')
        return 1
    if sys.stdin.isatty():
        try:
            input('\nPress Enter to close. ')
        except (EOFError, KeyboardInterrupt):
            pass
    return result


if __name__ == '__main__':
    raise SystemExit(main())
