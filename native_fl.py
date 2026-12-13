"""Compare direct FL plugin names with the local Fruity database."""

from collections.abc import Iterable
from pathlib import Path

from fl_database import read_metadata
from flp_events import Event


def _valid_name(name: str) -> bool:
    return (name.isprintable() and any(c.isalnum() for c in name)
            and not any(c in name for c in ('/', '\\', '\ufffd'))
            and name.casefold() != 'fruity wrapper')


def inventory(database: Path | str | None) -> list[dict]:
    if not database:
        return []
    installed = Path(database).expanduser() / 'Installed'
    entries = {}
    for role in ('Effects', 'Generators'):
        for path in sorted((installed / role / 'Fruity').rglob('*.nfo')):
            try:
                fields = read_metadata(path)
            except (OSError, ValueError):
                continue
            name = (fields.get('ps_name') or fields.get('ps_file_name_0', '')).strip(' ')
            if _valid_name(name):
                entries.setdefault((role, name.casefold()), {'name': name, 'role': role})
    return list(entries.values())


def references(stream: Iterable[Event], native_plugins: list[dict] | None) -> list[dict]:
    """Matching roles describe catalog entries. Tag 201 alone does not identify a slot."""
    roles = {}
    for plugin in native_plugins or ():
        roles.setdefault(plugin['name'].casefold(), set()).add(plugin['role'])

    result = []
    for index, event in enumerate(stream):
        if event.tag != 201 or not event.payload.endswith(b'\0\0'):
            continue
        try:
            name = event.payload.decode('utf-16le').rstrip('\0').strip(' ')
        except UnicodeDecodeError:
            continue
        if not _valid_name(name):
            continue
        matches = sorted(roles.get(name.casefold(), ()))
        result.append({'event_index': index, 'name': name,
                       'installed': bool(matches) if roles else None, 'matching_roles': matches})
    return result
