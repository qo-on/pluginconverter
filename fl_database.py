"""Read local FL Studio Installed metadata without starting a plugin scanner."""

import os
import re
from pathlib import Path
from uuid import UUID


def read_metadata(path: Path) -> dict[str, str]:
    raw = path.read_bytes()
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    fields = {}
    for line in raw.decode(encoding).splitlines():
        key, separator, value = line.partition('=')
        if separator:
            key = key.strip().casefold()
            if key in fields and fields[key] != value:
                raise ValueError(f'Conflicting metadata for {key}')
            fields[key] = value
    return fields


def installed_entries(database: Path, warnings: list[str]):
    installed = database.expanduser().absolute() / 'Installed'
    if not installed.is_dir():
        raise ValueError(f'FL Studio database has no Installed folder: {installed}')
    for role in ('Effects', 'Generators'):
        for folder, fmt in (('VST3', 'VST3'), ('CLAP', 'CLAP'), ('VST', 'VST2')):
            root = installed / role / folder
            if not root.is_dir():
                continue
            for meta in sorted(root.rglob('*.nfo')):
                try:
                    fields = read_metadata(meta)
                except (OSError, ValueError) as exc:
                    warnings.append(f'{meta}: {exc}')
                    continue
                for key, raw_path in fields.items():
                    match = re.fullmatch(r'ps_file_filename_(\d+)', key)
                    if not match or not raw_path:
                        continue
                    index = match[1]
                    path = raw_path.replace('%FLPluginDBPath%', str(installed.parent))
                    if os.name == 'nt':
                        path = os.path.expandvars(path)
                    binary = Path(path)
                    if not binary.is_absolute() or '\0' in path or '..' in binary.parts:
                        warnings.append(f'{meta}: ignored unresolved path {raw_path!r}')
                        continue
                    identifier = fields.get(f'ps_file_guid_{index}')
                    namespace = None
                    if fmt == 'VST3' and identifier:
                        try:
                            guid = UUID(identifier)
                        except ValueError:
                            guid = None
                        expected_class = '7' if role == 'Effects' else '8'
                        if (guid and guid.int and fields.get(f'ps_file_plugclass_{index}') == expected_class
                                and binary.suffix.casefold() == '.vst3'):
                            namespace = 'FL VST3 GUID'
                        else:
                            warnings.append(f'{meta}: unverified VST3 identity at index {index}')
                            identifier = None
                    elif identifier:
                        namespace = f'FL {fmt} metadata'
                    name = fields.get(f'ps_file_name_{index}') or fields.get('ps_name') or binary.stem
                    yield {
                        'name': fields.get('ps_name') or name, 'plugin_name': name,
                        'vendor': fields.get(f'ps_file_vendorname_{index}', ''), 'format': fmt,
                        'role': role, 'binary_path': str(binary), 'binary_exists': binary.exists(),
                        'plugin_id': identifier, 'plugin_id_namespace': namespace,
                        'source_metadata': str(meta), 'metadata_status': 'FL Studio Installed database',
                    }
