"""Convert dropped projects, show a menu on direct launch, or run an explicit CLI command."""

from hashlib import sha256
from pathlib import Path
import sys
import zipfile

import pluginconverter as port
from fl_database import default_database


PROJECT_TYPES = {'.flp', '.fst', '.zip'}
PROJECT_ERRORS = (OSError, ValueError, RuntimeError, zipfile.BadZipFile)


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


def check_project(project):
    if not project.is_file() or project.suffix.lower() not in PROJECT_TYPES:
        raise ValueError('Choose an existing FLP, FST or ZIP file.')


def convert_project(project):
    project = project.expanduser()
    check_project(project)
    print(f'{project.name}  |  Scanning this PC for installed plugins...', flush=True)
    catalog = port.scan_local()
    output = available_path(project, ' - VST3', project.suffix)
    result = port.relink_project(project, catalog, output, convert=True, try_installed=True,
                                 repair_paths=True, repair_only_with_conversion=True)
    if result['copy']:
        repaired = len(result['changes']) - result['format_changes']
        summary = f"Converted {result['format_changes']} to VST3"
        if repaired > 0:
            summary += f" and repaired {repaired} plugin path(s)"
        print(f"{summary}. Saved {output}")
    else:
        print('No compatible format changes. No copy created.')
    for skip in result['skipped']:
        print(f"  {skip['name']} ({skip['format']}) unchanged. {skip['reason']}")
    return result


def guided(project, *, preview=False):
    check_project(project)
    database = default_database()
    print('Scanning this PC for installed plugins...')
    if database:
        print(f'Using {database}')
    else:
        print('FL Studio database unavailable. Some installed plugins may lack class IDs.')
    catalog = port.scan_local(database=database)
    print(f"Found {len(catalog['plugins'])} external entries. Checking the project...")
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
    unresolved = {}
    conversions = {}
    for job in plan['jobs']:
        wrapper = job.get('wrapper') or {}
        event = wrapper.get('event_index')
        hint = wrapper.get('mixer_hint')
        location = f"Insert {hint['insert_index']}, slot {hint['slot_number']}" if hint else wrapper.get('role', 'Unverified path')
        status = job['status']
        name = job['source_plugin']
        action = {'already_linked': 'Already linked', 'relink_available': 'Can relink',
                  'no_name_match': 'No installed match', 'ambiguous_target': 'Multiple matches'}.get(status, job['reason'])
        option = wrapper.get('conversion')
        if option:
            conversions[event] = option
            action = ('Test preset with installed VST3' if option['mode'] == 'installed_vst3'
                      else 'Can convert to VST3 with saved preset')
        elif wrapper.get('conversion_skip_reason') and status not in ('relink_available', 'already_linked'):
            action = wrapper['conversion_skip_reason']
        if wrapper.get('wrapper_version') == 12 and status not in ('relink_available', 'already_linked') and not option:
            unresolved[event] = name
        print(f"  [{event if event is not None else '?'}] {location}   {name} ({job['source_format']})   {action}")
        if status in ('blocked_unverified_identity', 'ambiguous_target'):
            for candidate in job['target_candidates']:
                print(f"    Check in FL Studio: {candidate['binary_path']}")
        destination = (job['target_candidates'][0]['binary_path'] if status == 'relink_available'
                       else option['binary_path'] if option else None)
        if destination:
            print(f"    {job['source_path']}  ->  {destination}")
    if preview:
        print('Review complete. No files changed.')
        return
    print('\nOnly new copies are written. Check sound and automation in FL Studio.')
    count = plan['status_counts'].get('relink_available', 0)
    offline = {i: o for i, o in conversions.items() if o['mode'] != 'installed_vst3'}
    reviewed = {}
    if offline and confirm(f'Convert {len(offline)} supported CLAP instance(s) to VST3 with the saved presets?'):
        reviewed.update(offline)
    embed = False
    if any(o.get('can_embed_auto_tune') for o in conversions.values()):
        print('Experimental Auto-Tune Pro AU transfer keeps the complete session data in the VST3 copy.')
        print('Older versions may ignore newer settings. This skips the installed plugin readback test.')
        embed = confirm('Try experimental Auto-Tune Pro embedding?')
        if embed:
            reviewed.update((i, o) for i, o in conversions.items() if o.get('can_embed_auto_tune'))
    probes = {i: o for i, o in conversions.items() if o['mode'] == 'installed_vst3' and i not in reviewed}
    try_installed = False
    if probes:
        print('This runs installed plugins in separate processes. Only proceed with trusted projects and plugins.')
        print('Presets that fail the readback check stay in their original format.')
        try_installed = confirm(f'Test {len(probes)} instance(s) and convert matching presets to VST3?')
        if try_installed:
            reviewed.update(probes)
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
    if count or reviewed or templates:
        label = ' - VST3' if reviewed else ' - replacements' if templates else ' - relinked'
        output = available_path(project, label, project.suffix)
        print(f'Paths to update: {count}. Conversion requests: {len(reviewed)}. Substitutions: {len(templates)}.')
        if confirm(f'Save a new copy named {output.name}?'):
            receipt = port.relink_project(project, catalog, output, expected_flp=details['flp_sha256'],
                                          convert=bool(reviewed), reviewed=reviewed, try_installed=try_installed,
                                          embed_auto_tune=embed, templates=templates, template_hashes=template_hashes,
                                          confirmed_paths=confirmed_paths)
            for skipped in receipt['skipped']:
                print(f"  Event {skipped['event_index']} unchanged. {skipped['reason']}")
            if receipt['copy']:
                print(f"Saved {output}. Format changes: {receipt['format_changes']}.")
            else:
                print('No compatible changes. No copy created.')
    else:
        print('No eligible changes selected. No project copy created.')


def export_presets(project):
    check_project(project)
    _, data = port.single_project(project)
    stream = port.parse_stream(port.parse_flp_container(data))
    directory = available_path(project, ' - VST3 presets', '')
    count = 0
    for record in port.flp.wrappers(stream):
        if record.format != 'VST3' or record.version != 12:
            continue
        try:
            preset, _ = port.vst3_preset.export_vst3(record)
        except ValueError as error:
            print(f'  Skipped event {record.event_index}. {error}')
            continue
        if not count:
            directory.mkdir()
        name = record.fields[54].decode('utf-8', 'replace')
        safe = ''.join(c if c.isalnum() or c in ' -_' else '_' for c in name)[:60]
        target = directory / f'{record.event_index} - {safe}.vstpreset'
        with target.open('xb') as out:
            out.write(preset)
        if target.read_bytes() != preset:
            raise ValueError('Preset verification failed')
        count += 1
    print(f'Saved {count} presets in {directory}' if count else 'No exportable VST3 presets in this project.')


def repair_project(project):
    project = project.expanduser()
    check_project(project)
    print('Scanning this PC for installed plugins...', flush=True)
    catalog = port.scan_local()
    report = port.report_for(project, catalog=catalog)
    if report['projects_found'] != 1:
        raise ValueError('Choose one FLP, one FST or a ZIP containing exactly one FLP.')
    plan = port.conversion_plan(report, 'auto')
    available = plan['status_counts'].get('relink_available', 0)
    if not available:
        print('No exact plugin path changes found. No copy created.')
        return
    output = available_path(project, ' - relinked', project.suffix)
    receipt = port.relink_project(project, catalog, output)
    print(f"Repaired {len(receipt['changes'])} paths. Saved {output}")


def launch_gui(project=None):
    """Open the desktop window, or return None when Tk is unavailable."""
    try:
        import gui
    except ImportError:
        return None
    return gui.run(project)


def menu():
    print(f'pluginconverter {port.VERSION}  |  FL Studio projects')
    print('Drop trusted projects on the EXE to convert them directly.')
    last = None
    while True:
        print('\n  1  Convert CLAP and AU, and repair exact plugin paths')
        print('  2  Review plugin matches without saving')
        print('  3  Repair paths without changing formats')
        print('  4  Export saved VST3 presets')
        print('  5  Choose conversions and replacements manually')
        print('  0  Exit\n')
        choice = input('Choose an action [1-5, 0 to exit] ').strip().casefold()
        if choice in {'0', 'q', 'exit', '\x1b'}:
            return 0
        if choice not in {'1', '2', '3', '4', '5'}:
            print('Choose a number from 0 to 5.')
            continue
        if choice == '1':
            print('Conversion can run installed VST3 plugins. Use trusted projects and plugins only.')
        prompt = ('Drop or paste an FLP, FST or ZIP path. Enter reuses '
                  f'{last.name}, or type a new path. ' if last
                  else 'Drop or paste an FLP, FST or ZIP path. Enter goes back. ')
        name = input(prompt).strip().strip('"')
        if name == '\x1b':
            continue
        if not name:
            if last is None:
                continue
            project = last
            print(f'Using {project}')
        else:
            project = Path(name).expanduser().absolute()
            if project.is_file():
                last = project
        try:
            if choice == '1':
                convert_project(project)
            elif choice == '2':
                guided(project, preview=True)
            elif choice == '3':
                repair_project(project)
            elif choice == '4':
                export_presets(project)
            else:
                guided(project)
        except PROJECT_ERRORS as error:
            print(f'Could not finish. {error}')


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='backslashreplace')
    args = sys.argv[1:]
    if args == ['--licenses'] and getattr(sys, 'frozen', False):
        print((Path(__file__).parent / 'THIRD-PARTY.txt').read_text(encoding='utf-8'))
        return 0
    if args[:1] == ['--menu']:
        try:
            return menu()
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print('\nCancelled.')
            return 1
    if args[:1] == ['--gui']:
        project = Path(args[1]).expanduser().absolute() if len(args) > 1 else None
        result = launch_gui(project)
        if result is None:
            print('The desktop interface is unavailable. Use --menu instead.', file=sys.stderr)
            return 2
        return result
    if args and Path(args[0]).suffix.lower() not in PROJECT_TYPES:
        return port.main(args)
    try:
        if not args:
            result = launch_gui()
            return menu() if result is None else result
        result = 0
        for name in args:
            try:
                convert_project(Path(name).expanduser().absolute())
            except PROJECT_ERRORS as error:
                print(f'{Path(name).name} could not be converted. {error}', file=sys.stderr)
                result = 2
        return result
    except EOFError:
        return 0
    except KeyboardInterrupt:
        print('\nCancelled.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
