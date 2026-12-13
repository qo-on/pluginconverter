"""Interactive Windows entry point. Explicit commands use the regular CLI."""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

import pluginconverter as port
from fl_database import default_database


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


def save_local(name, data):
    directory = port.user_data()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    stream = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=directory, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def scanner(folders=()):
    roots = port.saved_roots()
    for folder in folders:
        if not folder.is_dir() or folder.parent == folder:
            raise ValueError('Drop a plugin folder, not a file or an entire drive.')
        if folder not in roots:
            roots.append(folder)
    print('Local plugin scan. No plugin code runs. Reports stay on this PC.')
    while True:
        catalog = port.inventory_plugins(roots, default_database())
        report = port.coverage(catalog)
        formats = Counter(item['format'] for item in catalog['plugins'])
        for item in report['plugins']:
            print(f"  {item['format']}   {item['name']}   {item['status'].replace('_', ' ')}")
        print('\n' + ', '.join(f'{fmt}: {count}' for fmt, count in sorted(formats.items())))
        print(f"Native FL entries: {report['native_count']}. Verified FL identities: {report['status_counts'].get('verified_identity', 0)}.")
        if not catalog['fl_database']:
            print('FL database unavailable. Use Find installed plugins in FL Studio to refresh plugin IDs.')
        elif any(item['status'] == 'discovery_only' and item['format'] in ('VST3', 'CLAP', 'VST2 or helper DLL')
                 for item in report['plugins']):
            print('Some files lack IDs. Run Find installed plugins in FL Studio, then scan again.')
        if not formats:
            print('No external plugins found. Add a custom folder below.')
        if report['warnings']:
            print(f"Scan warnings: {len(report['warnings'])}. See the saved catalog for details.")
        print('Private catalog:', save_local('plugins.json', catalog))
        print('Identity report:', save_local('coverage.json', report))
        if roots:
            print('Additional folders:', ', '.join(map(str, roots)))
        if roots != port.saved_roots():
            save_local('folders.json', [str(root) for root in roots])
        if not sys.stdin.isatty():
            return
        while True:
            entry = input('Drop an extra plugin folder to remember and rescan, type reset to clear folders, or Enter to finish. ').strip().strip('"')
            if not entry:
                return
            if entry.casefold() == 'reset':
                roots = []
                break
            folder = Path(entry).expanduser().absolute()
            if folder.is_dir() and folder.parent != folder and folder not in roots:
                roots.append(folder)
                break
            print('Choose a new existing plugin folder, not a whole drive.')


def guided(project):
    if not project.is_file() or project.suffix.lower() not in {'.flp', '.fst', '.zip'}:
        raise ValueError('Choose an existing FLP, FST or ZIP file.')
    database = default_database()
    print('Reading installed plugin metadata. No plugins will be opened.')
    if database:
        print(f'Using {database}')
    else:
        print('FL Studio database unavailable. Some installed plugins may lack class IDs.')
    catalog = port.inventory_plugins(port.saved_roots(), database=database)
    print(f"Found {len(catalog['plugins'])} external entries. Use pluginscanner.exe to add custom folders.")
    report = port.report_for(project, catalog=catalog)
    if report['projects_found'] != 1:
        raise ValueError('Choose one FLP, one FST or a ZIP containing exactly one FLP.')
    details = report['projects'][0]
    if not details['event_stream']['byte_identical_round_trip']:
        raise ValueError('This project layout could not be verified. Use inspect for details.')
    plan = port.conversion_plan(report, 'auto')
    native = details['native_plugins']
    print(f"\n{project.name}    {len(plan['jobs'])} external references, {len(native)} native instances")
    for name in sorted({row['name'] for row in native if row['installed'] is False}):
        print(f'  Native plugin absent from this database: {name}')
    if catalog['warnings']:
        print(f"Skipped or incomplete database records: {len(catalog['warnings'])}")
    presets, recoverable, unresolved = [], {}, {}
    saturn_count = 0
    for job in plan['jobs']:
        wrapper = job.get('wrapper') or {}
        event = wrapper.get('event_index')
        hint = wrapper.get('mixer_hint')
        location = f"Insert {hint['insert_index']}, slot {hint['slot_number']}" if hint else wrapper.get('role', 'Unverified path')
        status = job['status']
        name = job['source_plugin']
        action = {'already_linked': 'Already linked', 'relink_available': 'Can relink',
                  'no_name_match': 'No installed match', 'ambiguous_target': 'Multiple matches'}.get(status, job['reason'])
        if wrapper.get('preset_export'):
            presets.append(event)
            if job.get('experimental_saturn_target'):
                saturn_count += 1
                action = 'CLAP to VST3 available (experimental)'
        if wrapper.get('vst3_preset'):
            recoverable[event] = name
        if wrapper.get('wrapper_version') == 12 and status not in ('relink_available', 'already_linked') and not job.get('experimental_saturn_target'):
            unresolved[event] = name
        print(f"  [{event if event is not None else '?'}] {location}   {name} ({job['source_format']})   {action}")
        if status in ('blocked_unverified_identity', 'ambiguous_target'):
            for candidate in job['target_candidates']:
                print(f"    Check in FL Studio: {candidate['binary_path']}")
        destination = (job['target_candidates'][0]['binary_path'] if status == 'relink_available'
                       else job.get('experimental_saturn_target'))
        if destination:
            print(f"    {job['source_path']}  ->  {destination}")
        if status == 'relink_available' and job.get('experimental_saturn_target'):
            print(f"    Optional VST3 replacement: {job['experimental_saturn_target']}")
    print('\nOnly new copies are written. Check sound and automation in FL Studio.')
    count = plan['status_counts'].get('relink_available', 0)
    convert = False
    if saturn_count and saturn_count == len(presets):
        convert = confirm(f'Experimentally convert {saturn_count} Saturn 2 CLAP instance(s) to VST3?')
        if convert:
            count -= sum(job['status'] == 'relink_available' and bool(job.get('experimental_saturn_target'))
                         for job in plan['jobs'])
    templates = {}
    template_hashes = {}
    confirmed_paths = {}
    if unresolved:
        _, data = port.single_project(project)
        if sha256(data).hexdigest() != details['flp_sha256']:
            raise ValueError('The project changed during review. Please start again.')
        records = {w.event_index: w for w in port.flp.wrappers(port.parse_stream(port.parse_flp_container(data)))}
        for index in list(unresolved):
            candidate = port.filename_candidate(records[index], catalog)
            if candidate:
                print(f'Event {index}: one file has the same name, but its plugin ID is unknown.\n  {candidate}')
                print('Only choose a trusted installation of the same product. FL Studio may reject this path.')
                if confirm('Try this path in the copy, keeping the original ID and settings?'):
                    confirmed_paths[index] = candidate
                    del unresolved[index]
        count += len(confirmed_paths)
    if unresolved:
        print('Unmatched plugins stay in place. To substitute a saved plugin, type its event number below.')
        while unresolved:
            choice = input('Event to replace, or Enter to skip all remaining replacements: ').strip()
            if not choice:
                break
            if not choice.isdecimal() or int(choice) not in unresolved:
                print('Choose an unresolved event from', ', '.join(map(str, unresolved)))
                continue
            index = int(choice)
            path = input('Drop a trusted FST or FLP with one configured external plugin, or Enter to cancel: ').strip().strip('"')
            if not path:
                continue
            donor = Path(path).absolute()
            try:
                replacement, _ = port.checked_template(donor, catalog)
                if records[index].role != replacement.role:
                    raise ValueError('Choose another plugin of the same role (effect or instrument).')
            except (ValueError, OSError, zipfile.BadZipFile) as error:
                print(f'Cannot use this template. {error}')
                continue
            print('This uses the replacement settings. Original settings will not transfer. Recheck automation.')
            if confirm(f"Replace {unresolved[index]} with {replacement.metadata()['name']} in the copy?"):
                templates[index] = donor
                template_hashes[index] = sha256(replacement.event.payload).hexdigest()
                del unresolved[index]
    if count or convert or templates:
        label = ' - replacements' if templates else ' - Saturn VST3 test' if convert else ' - relinked'
        output = available_path(project, label, project.suffix)
        print(f'Paths to update: {count}. Saturn conversions: {saturn_count if convert else 0}. Substitutions: {len(templates)}.')
        if presets and not convert and not set(presets).intersection(templates):
            print('Saturn 2 will remain CLAP in this copy.')
        if confirm(f'Save a new copy named {output.name}?'):
            port.relink_project(project, catalog, output, expected_flp=details['flp_sha256'],
                                convert_saturn=convert, templates=templates, template_hashes=template_hashes,
                                confirmed_paths=confirmed_paths)
            print(f'Saved {output}')
    else:
        print('No eligible changes selected. No project copy created.')
    for event in presets:
        output = available_path(project, f' - Saturn 2 ({event})', '.vstpreset')
        if confirm(f'Export {output.name} separately?'):
            port.export_saturn(project, None, output, event, expected_flp=details['flp_sha256'])
            print(f'Saved {output}')
    if recoverable and confirm(f'Export all {len(recoverable)} supported original VST3 presets separately?'):
        directory = available_path(project, ' - VST3 presets', '')
        directory.mkdir()
        for event, name in recoverable.items():
            safe = ''.join(c if c.isalnum() or c in ' -_' else '_' for c in name)[:60]
            port.export_vst3(project, directory / f'{event} - {safe}.vstpreset', event,
                             expected_flp=details['flp_sha256'])
        print(f'Saved presets in {directory}')


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    args = sys.argv[1:]
    if args == ['--licenses'] and getattr(sys, 'frozen', False):
        print((Path(__file__).parent / 'THIRD-PARTY.txt').read_text(encoding='utf-8'))
        return 0
    dropped = len(args) == 1 and Path(args[0]).suffix.lower() in {'.flp', '.fst', '.zip'}
    scan_mode = (getattr(sys, 'frozen', False) and Path(sys.executable).stem.lower() == 'pluginscanner'
                 and not (args and args[0].startswith('-')))
    if args and not dropped and not scan_mode:
        return port.main(args)
    print(f'pluginconverter {port.VERSION}   |   FL Studio project check\n')
    result = 0
    try:
        name = 'scan' if scan_mode else args[0] if dropped else input('Drop an FLP, FST or ZIP here, or type scan to check installed plugins. ').strip().strip('"')
        if name.casefold() == 'scan':
            scanner([Path(arg).absolute() for arg in args])
            if sys.stdin.isatty():
                return 0
        elif name:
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
