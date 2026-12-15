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
}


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

    @property
    def action(self) -> str:
        if self.kind == 'convert':
            return 'Convert to VST3 + readback test' if self.requires_readback else 'Convert to VST3'
        if self.kind == 'relink':
            return 'Repair path'
        if self.kind == 'linked':
            return 'Already linked'
        return ACTION_LABELS.get(self.status, self.reason)

    @property
    def details(self) -> str:
        lines = [f'{self.name}  ({self.source_format})', self.location, f'From: {self.source_path}']
        if self.destination:
            lines.append(f'To:   {self.destination}')
        if self.event_index is not None:
            lines.append(f'Event {self.event_index}')
        if self.reason and self.kind != 'linked':
            lines.append(self.reason)
        return '\n'.join(lines)


@dataclass(frozen=True)
class Selection:
    reviewed: dict
    relink_events: frozenset
    problems: tuple[str, ...]

    @property
    def actionable(self) -> bool:
        return bool(self.reviewed or self.relink_events)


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


def build_jobs(plan: dict) -> list[Job]:
    jobs = []
    for row in plan.get('jobs') or []:
        if not isinstance(row, dict):
            continue
        wrapper = row.get('wrapper') if isinstance(row.get('wrapper'), dict) else {}
        status = str(row.get('status') or '')
        option = wrapper.get('conversion') if isinstance(wrapper.get('conversion'), dict) else None
        candidates = row.get('target_candidates') if isinstance(row.get('target_candidates'), list) else []
        destination = None
        reason = str(row.get('reason') or status or 'Unavailable')
        requires_readback = False

        if option and status in ('conversion_available', 'state_test_required'):
            kind = 'convert'
            destination = option.get('binary_path')
            requires_readback = option.get('mode') == 'installed_vst3'
        elif status == 'relink_available' and candidates:
            kind = 'relink'
            destination = candidates[0].get('binary_path')
        elif status == 'already_linked':
            kind = 'linked'
            if candidates:
                destination = candidates[0].get('binary_path')
        else:
            kind = 'blocked'
            if candidates and candidates[0].get('binary_path'):
                reason += f"  Candidate: {candidates[0]['binary_path']}"

        jobs.append(
            Job(
                event_index=_event_index(wrapper),
                kind=kind,
                name=str(row.get('source_plugin') or 'Unknown plugin'),
                source_format=str(row.get('source_format') or ''),
                location=_location(wrapper),
                source_path=str(row.get('source_path') or ''),
                destination=str(destination) if destination else None,
                reason=reason,
                checked=kind in ('convert', 'relink'),
                option=option,
                requires_readback=requires_readback,
                status=status,
            )
        )
    return jobs


def selection(jobs: Iterable[Job], allow_readback: bool) -> Selection:
    reviewed = {}
    relinks = set()
    problems = []
    for job in jobs:
        if not job.checked:
            continue
        if job.kind == 'convert':
            if job.event_index is None or not job.option:
                problems.append(f'{job.name}: the conversion has no usable destination.')
            elif job.requires_readback and not allow_readback:
                problems.append(f'{job.name}: tick "Run installed VST3 plugins" to verify this transfer, '
                                'or untick this plugin.')
            else:
                reviewed[job.event_index] = job.option
        elif job.kind == 'relink':
            if job.event_index is None:
                problems.append(f'{job.name}: the saved plugin instance could not be located.')
            else:
                relinks.add(job.event_index)
        else:
            problems.append(f'{job.name}: this row cannot be applied ({job.action}).')
    return Selection(reviewed, frozenset(relinks), tuple(problems))


def counts(jobs: Iterable[Job]) -> dict[str, int]:
    result = {'convert': 0, 'relink': 0, 'linked': 0, 'blocked': 0}
    for job in jobs:
        result[job.kind] = result.get(job.kind, 0) + 1
    return result
