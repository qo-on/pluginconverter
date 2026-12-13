"""Interactive Windows entry point. Explicit commands use the regular CLI."""

from hashlib import sha256
from pathlib import Path
import sys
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


def guided(project):
    if not project.is_file() or project.suffix.lower() not in {'.flp', '.fst', '.zip'}:
        raise ValueError('Choose an existing FLP, FST or ZIP file.')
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
    presets, recoverable, unresolved = [], {}, {}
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
        if wrapper.get('preset_export'):
            presets.append(event)
        option = wrapper.get('conversion')
        if option:
            conversions[event] = option
            action = ('Test preset with installed VST3' if option['mode'] == 'installed_vst3'
                      else 'Can convert to VST3 with saved preset')
        elif wrapper.get('conversion_skip_reason') and status not in ('relink_available', 'already_linked'):
            action = wrapper['conversion_skip_reason']
        if wrapper.get('vst3_preset'):
            recoverable[event] = name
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
    if args and not dropped:
        return port.main(args)
    print(f'pluginconverter {port.VERSION}   |   FL Studio project check\n')
    result = 0
    try:
        name = args[0] if dropped else input('Drop an FLP, FST or ZIP here and press Enter. ').strip().strip('"')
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
