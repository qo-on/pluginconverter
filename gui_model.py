"""Turn a conversion plan into checkable rows without depending on a GUI toolkit."""

from dataclasses import dataclass
from typing import Iterable

ACTION_LABELS = {
    'already_linked': 'Already linked',
    'no_name_match': 'No installed match',
    'ambiguous_target': 'Multiple matches',
    'blocked_unverified_identity': 'Needs manual review',
    'blocked_unknown_state': 'No preset translator',
    'requested_format_unavailable': 'No target in this format',
    'target_binary_missing': 'Target binary missing',
    'target_not_local': 'Target not available locally',
    'target_binary_unknown': 'Target presence unconfirmed',
    'target_format_not_selected': 'No target format selected',
    'multiple_projects': 'Choose a single project first',
    'preset_export_available': 'Preset only',
    'readback_unavailable': 'Needs readback',
}

VERIFICATION_LABELS = {
    'installed_plugin_readback': 'installed plugin readback',
    'offline_preset_adapter': 'offline preset adapter',
    'path_only': 'path only',
    'none': 'not run',
}

READBACK_UNAVAILABLE_REASON = 'Needs installed-plugin readback (unavailable on this platform).'
READBACK_UNAVAILABLE_NOTE = ('Installed-plugin readback is unavailable on this platform; '
                             'offline preset adapters only.')
PROBE_CONVERSIONS_OFF_NOTE = 'Probe conversions are off: tick the checkbox to enable them.'
SAVE_LABEL = 'Convert and save copy'
WARNING_FOOTER = ('The copy keeps these plugins as they were. Install the missing plugins, '
                  'then run the converter again on the original project. '
                  'Check sound, automation and routing in FL Studio.')

_LINKED_OR_CHANGEABLE_ACTIONS = ('convert', 'relink', 'already_linked')
_LINKED_OR_CHANGEABLE_STATUSES = ('conversion_available', 'state_test_required',
                                  'relink_available', 'already_linked')


def save_label(jobs: Iterable['Job'] = ()) -> str:
    jobs = list(jobs or ())
    if any(job.kind == 'convert' for job in jobs):
        return 'Convert and save copy'
    if any(job.kind == 'relink' for job in jobs):
        return 'Repair paths and save copy'
    if jobs:
        return 'Save copy'
    return SAVE_LABEL


def _optional_text(value) -> str | None:
    if value is None or value == '' or value is False:
        return None
    return str(value)


@dataclass(frozen=True)
class Job:
    event_index: int | None
    kind: str  # convert, relink, linked or blocked
    name: str
    source_format: str
    location: str
    source_path: str
    destination: str | None
    reason: str
    checked: bool
    option: dict | None = None
    requires_readback: bool = False
    status: str = ''
    target_format: str = ''
    operation: str = ''
    verification: str = ''
    installed_formats: tuple = ()
    saved_version_hint: str | None = None
    installed_version: str | None = None
    version_diff: str | None = None
    missing: bool = False
    readback_unavailable: bool = False
    version_source: dict | None = None

    @property
    def action(self) -> str:
        if self.kind == 'convert':
            if self.readback_unavailable:
                return 'Needs readback'
            fmt = self.target_format or 'VST3'
            label = f'Convert to {fmt}'
            if self.requires_readback:
                return label + ' + readback test'
            if self.verification == 'offline_preset_adapter' or self.status == 'conversion_available':
                return label + ' (offline preset adapter)'
            return label
        if self.kind == 'relink':
            return 'Repair path'
        if self.kind == 'linked':
            return 'Already linked'
        return ACTION_LABELS.get(self.status, self.reason)

    def _version_source(self, key: str) -> str:
        source = self.version_source.get(key) if isinstance(self.version_source, dict) else None
        return f' ({source})' if source else ''

    @property
    def details(self) -> str:
        lines = [f'{self.name}  ({self.source_format})', self.location, f'From: {self.source_path}']
        if self.destination:
            lines.append(f'To:   {self.destination}')
        if self.event_index is not None:
            lines.append(f'Event {self.event_index}')
        if self.reason and self.kind != 'linked':
            lines.append(self.reason)
        if self.operation:
            lines.append(f'Operation: {self.operation}')
        if self.verification:
            lines.append(f'Verification: {VERIFICATION_LABELS.get(self.verification, self.verification)}')
        formats = ', '.join(self.installed_formats) if self.installed_formats else 'none'
        lines.append(f'Installed formats: {formats}')
        if self.saved_version_hint:
            lines.append(f'Saved version: {self.saved_version_hint}{self._version_source("saved")}')
        if self.installed_version:
            lines.append(f'Installed version: {self.installed_version}{self._version_source("installed")}')
        if self.version_diff:
            lines.append('Installed version differs.')
        if self.kind == 'convert' or self.requires_readback:
            if self.requires_readback:
                readback = 'required'
            elif self.verification == 'offline_preset_adapter':
                readback = 'offline'
            else:
                readback = 'not needed'
            lines.append(f'Readback: {readback}')
        return '\n'.join(lines)


@dataclass(frozen=True)
class Selection:
    reviewed: dict
    relink_events: frozenset
    problems: tuple[str, ...]
    downgraded: tuple = ()

    @property
    def actionable(self) -> bool:
        return bool(self.reviewed or self.relink_events)


class MissingPlugin(dict):
    """One grouped missing/unchanged plugin. Readable as a dict or with attributes."""

    def __init__(self, name='', source_format='', category='missing', reason='', count=0,
                 formats=(), event_indices=(), source_paths=()):
        super().__init__(
            name=str(name),
            source_format=str(source_format),
            category=category if category in ('missing', 'not_converted') else 'missing',
            reason=str(reason),
            count=int(count),
            formats=tuple(formats),
            event_indices=tuple(event_indices),
            source_paths=tuple(source_paths),
        )

    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError as error:
            raise AttributeError(item) from error


def _location(wrapper: dict) -> str:
    hint = wrapper.get('mixer_hint') or {}
    insert = hint.get('insert_index')
    slot = hint.get('slot_number')
    if insert is not None and slot is not None:
        name = hint.get('insert_name')
        suffix = f' ({name})' if name else ''
        return f'Insert {insert}, slot {slot}{suffix}'
    return wrapper.get('role') or 'Location unknown'


def _event_index(wrapper: dict) -> int | None:
    value = wrapper.get('event_index')
    return value if isinstance(value, int) else None


def _clean_formats(values) -> tuple:
    if not isinstance(values, (list, tuple, set, frozenset)):
        return ()
    return tuple(sorted({str(value).upper() for value in values if value}))


def _candidate_formats(candidates) -> tuple:
    if not isinstance(candidates, list):
        return ()
    return _clean_formats([candidate.get('format') for candidate in candidates
                           if isinstance(candidate, dict) and candidate.get('format')])


def _candidate_path(candidates) -> str | None:
    if not isinstance(candidates, list):
        return None
    for candidate in candidates:
        if isinstance(candidate, dict) and candidate.get('binary_path'):
            return str(candidate['binary_path'])
    return None


def _installed_formats(row: dict) -> tuple:
    if 'installed_formats' in row and row.get('installed_formats') is not None:
        return _clean_formats(row.get('installed_formats'))
    installed = row.get('installed_candidates')
    if isinstance(installed, list) and installed:
        return _candidate_formats(installed)
    return _candidate_formats(row.get('target_candidates'))


def build_jobs(plan: dict, *, readback_available=None, allow_readback=True) -> list[Job]:
    jobs = []
    for row in (plan or {}).get('jobs') or []:
        if not isinstance(row, dict):
            continue
        wrapper = row.get('wrapper') if isinstance(row.get('wrapper'), dict) else {}
        status = str(row.get('status') or '')
        action = row.get('action') if isinstance(row.get('action'), str) else ''
        candidates = row.get('target_candidates') if isinstance(row.get('target_candidates'), list) else []
        source_format = str(row.get('source_format') or '')
        reason = str(row.get('reason') or status or 'Unavailable')
        option = None
        target_format = ''
        operation = ''
        verification = ''
        requires_readback = False
        destination = None

        if action:
            if action == 'convert':
                kind = 'convert'
                option = candidates[0] if candidates and isinstance(candidates[0], dict) else None
                if option is None and isinstance(wrapper.get('conversion'), dict):
                    option = wrapper['conversion']
                destination = (option or {}).get('binary_path')
                requires_readback = bool(row.get('requires_readback'))
                verification = str(row.get('verification') or 'none')
                target_format = str(row.get('target_format') or (option or {}).get('format') or '').upper()
            elif action == 'relink':
                kind = 'relink'
                destination = _candidate_path(candidates)
                verification = str(row.get('verification') or 'path_only')
                target_format = str(row.get('target_format') or source_format or '').upper()
            elif action == 'already_linked':
                kind = 'linked'
                destination = _candidate_path(candidates) or _candidate_path(row.get('installed_candidates'))
                verification = str(row.get('verification') or 'path_only')
                target_format = str(row.get('target_format') or source_format or '').upper()
            else:
                kind = 'blocked'
                verification = str(row.get('verification') or 'none')
                target_format = str(row.get('target_format') or '').upper()
            operation = str(row.get('operation') or '')
        else:
            conversion = wrapper.get('conversion') if isinstance(wrapper.get('conversion'), dict) else None
            candidate_format = ''
            if candidates and isinstance(candidates[0], dict):
                candidate_format = str(candidates[0].get('format') or '')
            if conversion and status in ('conversion_available', 'state_test_required'):
                kind = 'convert'
                option = conversion
                destination = conversion.get('binary_path')
                requires_readback = conversion.get('mode') == 'installed_vst3'
                verification = 'installed_plugin_readback' if requires_readback else 'offline_preset_adapter'
                target_format = str(conversion.get('format') or 'VST3').upper()
                operation = f'{source_format}_to_{target_format}'.lower() if source_format else ''
            elif status == 'relink_available' and candidates:
                kind = 'relink'
                destination = _candidate_path(candidates)
                verification = 'path_only'
                target_format = (candidate_format or source_format or '').upper()
                operation = 'relink_path'
            elif status == 'already_linked':
                kind = 'linked'
                destination = _candidate_path(candidates)
                verification = 'path_only'
                target_format = (candidate_format or source_format or '').upper()
                operation = 'relink_path'
            else:
                kind = 'blocked'
                verification = 'none'
                if candidates and isinstance(candidates[0], dict) and candidates[0].get('binary_path'):
                    reason += f"  Candidate: {candidates[0]['binary_path']}"

        installed_formats = _installed_formats(row)
        missing_value = row.get('missing')
        if isinstance(missing_value, bool):
            missing = missing_value
        else:
            missing = (kind == 'blocked' and not installed_formats
                       and status not in ('multiple_projects', 'target_format_not_selected'))
        unavailable = bool(requires_readback) and readback_available is False
        if unavailable:
            kind = 'blocked'
            status = 'readback_unavailable'
            reason = READBACK_UNAVAILABLE_REASON
            missing = False
            destination = None
        checked = kind in ('convert', 'relink') and not unavailable
        if checked and requires_readback and not allow_readback:
            checked = False

        jobs.append(
            Job(
                event_index=_event_index(wrapper),
                kind=kind,
                name=str(row.get('source_plugin') or 'Unknown plugin'),
                source_format=source_format,
                location=_location(wrapper),
                source_path=str(row.get('source_path') or ''),
                destination=str(destination) if destination else None,
                reason=reason,
                checked=checked,
                option=option,
                requires_readback=requires_readback,
                status=status,
                target_format=target_format,
                operation=operation,
                verification=verification,
                installed_formats=installed_formats,
                saved_version_hint=_optional_text(row.get('saved_version_hint')),
                installed_version=_optional_text(row.get('installed_version')),
                version_diff=_optional_text(row.get('version_diff')),
                missing=missing,
                readback_unavailable=unavailable,
                version_source=row.get('version_source') if isinstance(row.get('version_source'), dict) else None,
            )
        )
    return jobs


def selection(jobs: Iterable[Job], allow_readback: bool) -> Selection:
    reviewed = {}
    relinks = set()
    problems = []
    downgraded = []
    for job in jobs:
        if not job.checked:
            continue
        if job.kind == 'convert':
            if job.event_index is None or not job.option:
                problems.append(f'{job.name}: the conversion has no usable destination.')
            elif job.requires_readback and (not allow_readback or job.readback_unavailable):
                if job.event_index not in downgraded:
                    downgraded.append(job.event_index)
            else:
                target_format = job.target_format or str(job.option.get('format') or '')
                reviewed[job.event_index] = {'option': job.option, 'target_format': target_format}
        elif job.kind == 'relink':
            if job.event_index is None:
                problems.append(f'{job.name}: the saved plugin instance could not be located.')
            else:
                relinks.add(job.event_index)
        else:
            problems.append(f'{job.name}: this row cannot be applied ({job.action}).')
    return Selection(reviewed, frozenset(relinks), tuple(problems), tuple(downgraded))


def counts(jobs: Iterable[Job]) -> dict[str, int]:
    result = {'convert': 0, 'relink': 0, 'linked': 0, 'blocked': 0}
    for job in jobs:
        result[job.kind] = result.get(job.kind, 0) + 1
    return result


# -- still-missing grouping ------------------------------------------------

def _group_value(group, key, default=''):
    if isinstance(group, dict):
        return group.get(key, default)
    return getattr(group, key, default)


def _new_bucket(reason=''):
    return {'entries': [], 'formats': set(), 'reason': reason, 'extra_paths': set()}


def _seed_groups(groups) -> dict:
    state = {}
    for group in groups or ():
        if not isinstance(group, dict):
            continue
        name = str(_group_value(group, 'name', '') or 'Unknown plugin')
        source_format = str(_group_value(group, 'source_format', '') or '')
        category = 'not_converted' if _group_value(group, 'category', '') == 'not_converted' else 'missing'
        key = (name, source_format, category)
        bucket = state.setdefault(key, _new_bucket())
        reason = str(_group_value(group, 'reason', '') or '')
        if not bucket['reason']:
            bucket['reason'] = reason
        bucket['formats'].update(_clean_formats(_group_value(group, 'formats', ())))
        raw_events = _group_value(group, 'event_indices', ())
        events = [event for event in raw_events if isinstance(event, int)] if isinstance(raw_events, (list, tuple)) else []
        raw_count = _group_value(group, 'count', None)
        try:
            count = int(raw_count) if raw_count is not None else len(events)
        except (TypeError, ValueError):
            count = len(events)
        if not events and count > 0:
            events = [None] * count
        while len(events) < count:
            events.append(None)
        if count and len(events) > count:
            events = events[:count]
        raw_paths = _group_value(group, 'source_paths', ())
        paths = [str(path) for path in raw_paths if path] if isinstance(raw_paths, (list, tuple)) else []
        align = bool(paths) and len(paths) == len(events)
        for position, event in enumerate(events):
            bucket['entries'].append({
                'event': event if isinstance(event, int) else None,
                'path': paths[position] if align else None,
                'reason': '',
            })
        if paths and not align:
            bucket['extra_paths'].update(paths)
    return state


def _derive_groups(plan: dict) -> list:
    groups = []
    for row in plan.get('jobs') or []:
        if not isinstance(row, dict):
            continue
        action = row.get('action') if isinstance(row.get('action'), str) else ''
        status = str(row.get('status') or '')
        if action:
            if action in _LINKED_OR_CHANGEABLE_ACTIONS:
                continue
        elif status in _LINKED_OR_CHANGEABLE_STATUSES:
            continue
        wrapper = row.get('wrapper') if isinstance(row.get('wrapper'), dict) else {}
        name = str(row.get('source_plugin') or 'Unknown plugin')
        source_format = str(row.get('source_format') or '')
        installed = _installed_formats(row)
        category = ('not_converted' if installed or status in ('multiple_projects', 'target_format_not_selected')
                    else 'missing')
        event = wrapper.get('event_index')
        event_list = [event] if isinstance(event, int) else []
        source_path = row.get('source_path')
        groups.append(MissingPlugin(
            name=name,
            source_format=source_format,
            category=category,
            reason=str(row.get('reason') or status),
            count=1,
            formats=installed,
            event_indices=event_list,
            source_paths=[str(source_path)] if source_path else [],
        ))
    return groups


def _apply_instance(state: dict, instance: dict) -> None:
    outcome = str(instance.get('outcome') or '')
    event = instance.get('event_index')
    event = event if isinstance(event, int) else None
    if event is not None:
        for bucket in state.values():
            bucket['entries'] = [entry for entry in bucket['entries'] if entry.get('event') != event]
    if outcome in ('changed', 'already_linked'):
        return
    if outcome == 'skipped':
        category = 'not_converted'
    elif outcome == 'unresolved':
        category = 'not_converted' if _clean_formats(instance.get('installed_formats')) else 'missing'
    else:
        return
    name = str(instance.get('source_plugin') or instance.get('name') or 'Unknown plugin')
    source_format = str(instance.get('source_format') or '')
    key = (name, source_format, category)
    bucket = state.setdefault(key, _new_bucket())
    reason = str(instance.get('reason') or '')
    if not bucket['reason']:
        bucket['reason'] = reason
    bucket['formats'].update(_clean_formats(instance.get('installed_formats')))
    source_path = instance.get('source_path')
    bucket['entries'].append({
        'event': event,
        'path': str(source_path) if source_path else None,
        'reason': reason,
    })


def _finalize_groups(state: dict) -> list:
    groups = []
    for (name, source_format, category), bucket in state.items():
        entries = bucket['entries']
        if not entries:
            continue
        event_indices = tuple(sorted({entry['event'] for entry in entries
                                      if isinstance(entry.get('event'), int)}))
        paths = {entry['path'] for entry in entries if entry.get('path')}
        paths.update(bucket['extra_paths'])
        reason = bucket['reason']
        if not reason:
            for entry in entries:
                if entry.get('reason'):
                    reason = entry['reason']
                    break
        groups.append(MissingPlugin(
            name=name,
            source_format=source_format,
            category=category,
            reason=reason,
            count=len(entries),
            formats=tuple(sorted(bucket['formats'])),
            event_indices=event_indices,
            source_paths=sorted(paths),
        ))
    groups.sort(key=lambda group: (0 if group['category'] == 'missing' else 1,
                                   -group['count'], group['name'].casefold(), group['source_format']))
    return groups


def still_missing(plan, receipt=None) -> list:
    groups = []
    plan_has_jobs = isinstance(plan, dict) and isinstance(plan.get('jobs'), list)
    if isinstance(plan, dict):
        if isinstance(plan.get('missing'), list):
            groups = plan['missing']
        elif plan_has_jobs:
            groups = _derive_groups(plan)
    if not groups and not plan_has_jobs and isinstance(receipt, dict) and isinstance(receipt.get('missing'), list):
        groups = receipt['missing']
    state = _seed_groups(groups)
    instances = receipt.get('instances') if isinstance(receipt, dict) else None
    if isinstance(instances, list):
        for instance in instances:
            if isinstance(instance, dict):
                _apply_instance(state, instance)
    return _finalize_groups(state)


def has_missing(groups) -> bool:
    for group in groups or ():
        if _group_value(group, 'category', '') == 'missing':
            return True
    return False


def _group_line(group) -> str:
    count = _group_value(group, 'count', 1)
    name = _group_value(group, 'name', 'Unknown plugin')
    source_format = _group_value(group, 'source_format', '') or 'unknown'
    line = f'  {count} x {name} ({source_format})'
    reason = _group_value(group, 'reason', '')
    if reason:
        line += f' - {reason}'
    return line


def warning_lines(groups, missing_limit: int = 10, unchanged_limit: int = 4) -> list:
    missing = [group for group in groups or () if _group_value(group, 'category', '') == 'missing']
    unchanged = [group for group in groups or () if _group_value(group, 'category', '') == 'not_converted']
    if not missing and not unchanged:
        return []
    lines = []
    if missing:
        lines.append('Still missing outright (not installed in any format)')
        for group in missing[:missing_limit]:
            lines.append(_group_line(group))
        if len(missing) > missing_limit:
            lines.append(f'  ... and {len(missing) - missing_limit} more (see the details pane)')
    if unchanged:
        if lines:
            lines.append('')
        lines.append('Installed but left unchanged (not missing)')
        for group in unchanged[:unchanged_limit]:
            lines.append(_group_line(group))
        if len(unchanged) > unchanged_limit:
            lines.append(f'  ... and {len(unchanged) - unchanged_limit} more (see the details pane)')
    lines.append('')
    lines.append(WARNING_FOOTER)
    return lines