"""Convert dropped projects, show a menu on direct launch, or run an explicit CLI command."""

from datetime import datetime
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import zipfile

import pluginconverter as port
from fl_database import default_database


PROJECT_TYPES = {'.flp', '.fst', '.zip'}
PROJECT_ERRORS = (OSError, ValueError, RuntimeError, zipfile.BadZipFile)
CONSOLE_SHOW = 5
CONVERSION_OPERATION = re.compile(r'_to_(vst3|vst2|clap|au)$', re.IGNORECASE)


def drop_log_path():
    """Return the per-user drop log location; never a file beside the project."""
    local = os.environ.get('LOCALAPPDATA')
    if local:
        return Path(local) / 'pluginconverter' / 'drop.log'
    return Path.home() / '.pluginconverter' / 'drop.log'


def _open_log(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open('a', encoding='utf-8', errors='replace', buffering=1, newline='\n')


class Tee:
    """Write to the primary stream and optionally copy the same text into a log stream."""

    def __init__(self, primary, log=None):
        self.primary = primary
        self.log = log

    def write(self, text):
        written = len(text)
        if self.primary is not None:
            written = self.primary.write(text)
        if self.log is not None:
            self.log.write(text)
        return written

    def flush(self):
        if self.primary is not None:
            self.primary.flush()
        if self.log is not None:
            self.log.flush()

    def __getattr__(self, name):
        if self.primary is None:
            raise AttributeError(name)
        return getattr(self.primary, name)


def _show_console_if_hidden():
    """Show the console of a frozen Windows launcher when a shortcut or drop hid it."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return
    try:
        import ctypes

        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        user32 = ctypes.WinDLL('user32', use_last_error=True)
        kernel32.GetConsoleWindow.restype = ctypes.c_void_p
        user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user32.IsWindowVisible.restype = ctypes.c_int
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_int
        window = kernel32.GetConsoleWindow()
        if window and not user32.IsWindowVisible(window):
            user32.ShowWindow(window, CONSOLE_SHOW)
    except Exception:
        pass


def _headless_drop(argv):
    """Whether a frozen Windows launch is a project drop whose output should be logged."""
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
        return False
    args = list(argv)
    if any(arg in ('--menu', '--gui') for arg in args):
        return False
    if not args:
        return True
    return all(not arg.startswith('-') and Path(arg).suffix.lower() in PROJECT_TYPES for arg in args)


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


def _converted_formats(result):
    """List the target formats of the applied conversions in the receipt."""
    counts = {}
    for instance in result.get('instances') or []:
        if not isinstance(instance, dict) or instance.get('outcome') != 'changed':
            continue
        source = str(instance.get('source_format') or '').upper()
        target = str(instance.get('target_format') or '').upper()
        if target and target != source:
            counts[target] = counts.get(target, 0) + 1
    if not counts:
        for change in result.get('changes') or []:
            if not isinstance(change, dict):
                continue
            operation = str(change.get('operation') or '')
            target = change.get('target_format')
            if not target:
                match = CONVERSION_OPERATION.search(operation)
                if match:
                    target = match.group(1)
                elif operation not in ('relink_path', 'plugin_path_relink'):
                    target = change.get('format')
            if isinstance(target, str) and target:
                counts[target.upper()] = counts.get(target.upper(), 0) + 1
    return sorted(counts)


def _print_missing(result):
    print(f"Missing plugins: {result['missing_count']}")
    for group in result.get('missing') or []:
        if not isinstance(group, dict):
            continue
        name = group.get('name') or 'Unknown plugin'
        source_format = group.get('source_format') or '?'
        count = group.get('count', 1)
        suffix = ' - installed, left unchanged' if group.get('category') == 'not_converted' else ''
        print(f"  {name} ({source_format}) x{count}{suffix}")


def convert_project(project):
    project = project.expanduser()
    check_project(project)
    print(f'{project.name}  |  Scanning this PC for installed plugins...', flush=True)
    catalog = port.scan_local()
    result = port.relink_project(project, catalog, None, convert=True, try_installed=True,
                                 repair_paths=True, target_format='auto', output_auto=True)
    copy = result.get('copy')
    if copy:
        output = copy.get('output') or result.get('output')
        format_changes = result.get('format_changes', 0)
        sentences = []
        if format_changes:
            targets = _converted_formats(result)
            sentence = f"Converted {format_changes} plugin(s)"
            if targets:
                sentence += f" to {', '.join(targets)}"
            sentences.append(sentence)
        repaired = len(result.get('changes') or []) - format_changes
        if repaired > 0:
            sentences.append(f"Repaired {repaired} plugin path(s)")
        sentences.append(f'Saved {output}' if output else 'Saved a new copy')
        print('. '.join(sentences) + '.')
    else:
        print('No compatible changes. No copy created.')
    for skip in result.get('skipped') or []:
        print(f"  {skip.get('name', 'Plugin')} ({skip.get('format', '?')}) unchanged. {skip.get('reason', '')}")
    if result.get('missing_count'):
        _print_missing(result)
    return result


def run_drop(args, *, out=None, log_path=None):
    """Convert each dropped project without prompts; tee the output to a log when requested."""
    names = [str(arg) for arg in args]
    original_out, original_err = sys.stdout, sys.stderr
    primary_out = original_out if out is None else out
    log = None
    if log_path is not None:
        try:
            log = _open_log(log_path)
        except OSError:
            log = None
    status = 0
    failures = []
    try:
        if log is not None:
            stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            log.write(f'--- {stamp} ---\n')
            for name in names:
                log.write(f'{Path(name).expanduser().absolute()}\n')
            log.flush()
        sys.stdout = Tee(primary_out, log) if log is not None else primary_out
        sys.stderr = Tee(original_err, log) if log is not None else original_err
        for name in names:
            path = Path(name).expanduser().absolute()
            try:
                convert_project(path)
            except PROJECT_ERRORS as error:
                print(f'{path.name} could not be converted. {error}', file=sys.stderr)
                status = 2
                failures.append(str(error))
        if log is not None:
            log.write('OK\n' if status == 0 else f"FAILED: {'; '.join(failures)}\n")
            log.flush()
    finally:
        sys.stdout, sys.stderr = original_out, original_err
        if log is not None:
            log.close()
    return status


def _output_suffix(target_formats, *, relink=False, templates=False):
    helper = getattr(port, 'output_suffix', None)
    if helper is not None:
        return helper(target_formats, relink=relink, templates=templates)
    formats = sorted({str(value).upper() for value in target_formats if value})
    if len(formats) > 1:
        return ' - converted'
    if formats:
        return ' - ' + formats[0]
    if templates:
        return ' - replacements'
    if relink:
        return ' - relinked'
    return ''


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
    conversion_formats = {}
    for job in plan['jobs']:
        wrapper = job.get('wrapper') or {}
        event = wrapper.get('event_index')
        hint = wrapper.get('mixer_hint')
        location = f"Insert {hint['insert_index']}, slot {hint['slot_number']}" if hint else wrapper.get('role', 'Unverified path')
        status = job['status']
        action_kind = job.get('action')
        name = job['source_plugin']
        target_format = job.get('target_format') or ''
        target_candidates = job.get('target_candidates') or []
        option = target_candidates[0] if action_kind == 'convert' and target_candidates else None
        if option:
            conversions[event] = option
            conversion_formats[event] = target_format or option.get('format', '')
            if job.get('requires_readback'):
                action = f'Test preset with installed plugin and convert to {target_format}'
            else:
                action = f'Can convert to {target_format} with saved preset'
        elif action_kind == 'relink':
            action = 'Can relink'
        elif action_kind == 'already_linked':
            action = 'Already linked'
        elif action_kind == 'convert':
            action = job['reason']
        else:
            action = {'already_linked': 'Already linked', 'relink_available': 'Can relink',
                      'no_name_match': 'No installed match', 'ambiguous_target': 'Multiple matches'}.get(status, job['reason'])
            if action_kind is None:
                legacy = wrapper.get('conversion')
                if legacy:
                    option = legacy
                    conversions[event] = legacy
                    conversion_formats[event] = legacy.get('format', 'VST3')
                    action = ('Test preset with installed VST3' if legacy['mode'] == 'installed_vst3'
                              else f"Can convert to {legacy.get('format', 'VST3')} with saved preset")
                elif wrapper.get('conversion_skip_reason') and status not in ('relink_available', 'already_linked'):
                    action = wrapper['conversion_skip_reason']
        if (wrapper.get('wrapper_version') == 12 and not option
                and status not in ('relink_available', 'already_linked')
                and action_kind not in ('convert', 'relink', 'already_linked')):
            unresolved[event] = name
        print(f"  [{event if event is not None else '?'}] {location}   {name} ({job['source_format']})   {action}")
        if status in ('blocked_unverified_identity', 'ambiguous_target'):
            for candidate in target_candidates:
                if candidate.get('binary_path'):
                    print(f"    Check in FL Studio: {candidate['binary_path']}")
        destination = (target_candidates[0].get('binary_path')
                       if status == 'relink_available' and target_candidates
                       else option.get('binary_path') if option else None)
        if destination:
            print(f"    {job['source_path']}  ->  {destination}")
    if preview:
        print('Review complete. No files changed.')
        return
    print('\nOnly new copies are written. Check sound and automation in FL Studio.')
    count = plan.get('status_counts', {}).get('relink_available', 0)
    probe_modes = {'installed_vst3', 'installed_clap', 'installed_au'}
    offline = {i: o for i, o in conversions.items() if o.get('mode') not in probe_modes}
    reviewed = {}
    if offline:
        formats = sorted({conversion_formats[i] for i in offline if conversion_formats.get(i)})
        target = ', '.join(formats) if formats else 'installed formats'
        if confirm(f'Convert {len(offline)} instance(s) to {target} with the saved presets?'):
            reviewed.update(offline)
    embed = False
    if any(o.get('can_embed_auto_tune') for o in conversions.values()):
        print('Experimental Auto-Tune Pro AU transfer keeps the complete session data in the VST3 copy.')
        print('Older versions may ignore newer settings. This skips the installed plugin readback test.')
        embed = confirm('Try experimental Auto-Tune Pro embedding?')
        if embed:
            reviewed.update((i, o) for i, o in conversions.items() if o.get('can_embed_auto_tune'))
    probes = {i: o for i, o in conversions.items()
              if o.get('mode') in probe_modes and i not in reviewed}
    try_installed = False
    if probes:
        print('This runs installed plugins in separate processes. Only proceed with trusted projects and plugins.')
        print('Presets that fail the readback check stay in their original format.')
        formats = sorted({conversion_formats[i] for i in probes if conversion_formats.get(i)})
        target = ', '.join(formats) if formats else 'installed plugins'
        try_installed = confirm(f'Test {len(probes)} instance(s) and convert matching presets to {target}?')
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
        target_formats = {conversion_formats.get(event) or option.get('format')
                          for event, option in reviewed.items()}
        target_formats.discard(None)
        suffix = _output_suffix(target_formats, relink=bool(count), templates=bool(templates))
        output = available_path(project, suffix, project.suffix)
        print(f'Paths to update: {count}. Conversion requests: {len(reviewed)}. Substitutions: {len(templates)}.')
        if confirm(f'Save a new copy named {output.name}?'):
            wrapped = {event: {'option': option,
                               'target_format': conversion_formats.get(event) or option.get('format')}
                       for event, option in reviewed.items()}
            receipt = port.relink_project(project, catalog, output, expected_flp=details['flp_sha256'],
                                          convert=bool(wrapped), reviewed=wrapped, try_installed=try_installed,
                                          embed_auto_tune=embed, templates=templates, template_hashes=template_hashes,
                                          confirmed_paths=confirmed_paths, target_format='auto')
            for skipped in receipt['skipped']:
                print(f"  Event {skipped['event_index']} unchanged. {skipped['reason']}")
            if receipt['copy']:
                saved = receipt['copy'].get('output') or receipt.get('output') or output
                print(f"Saved {saved}. Format changes: {receipt['format_changes']}.")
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
    output = available_path(project, _output_suffix(set(), relink=True) or ' - relinked', project.suffix)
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
    _show_console_if_hidden()
    print(f'pluginconverter {port.VERSION}  |  FL Studio projects')
    print('Drop trusted projects on the EXE to convert them directly.')
    last = None
    while True:
        print('\n  1  Convert compatible instances to installed formats and repair plugin paths')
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
            print('Conversion can run installed plugins. Use trusted projects and plugins only.')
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
            _show_console_if_hidden()
            print('The desktop interface is unavailable. Use --menu instead.', file=sys.stderr)
            return 2
        return result
    if args and Path(args[0]).suffix.lower() not in PROJECT_TYPES:
        return port.main(args)
    try:
        if not args:
            result = launch_gui()
            if result is None:
                _show_console_if_hidden()
                return menu()
            return result
        log_path = None
        if _headless_drop(args):
            try:
                log_path = drop_log_path()
            except (OSError, RuntimeError):
                log_path = None
        return run_drop(args, log_path=log_path)
    except EOFError:
        return 0
    except KeyboardInterrupt:
        print('\nCancelled.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
