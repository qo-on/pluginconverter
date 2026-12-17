#!/usr/bin/env python3
"""Inspect FL Studio projects and relink identified plugin paths in a new copy."""

from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
import re
import struct
import sys
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Iterable
from uuid import UUID

import flp_events as flp
from fl_database import default_database
import native_fl
import preset_transfer
import saturn_preset
import vst3_preset


VERSION = '1.0.0'
EXACT = {'VST3': 'exact_vst3_guid', 'VST2': 'exact_vst2_id', 'CLAP': 'exact_clap_id', 'AU': 'exact_au_component'}
WAVES_REPAIR_IDENTITY = 'waves_product_file'
IDENTITY_KINDS = {'VST3': 'vst3_guid', 'VST2': 'vst2_id', 'CLAP': 'clap_id', 'AU': 'au_component'}
CONVERSION_OPERATIONS = ('clap_to_vst3', 'au_to_vst3', 'vst3_to_clap', 'vst3_to_au')
PLUGIN_SUFFIXES = ("vst3", "component", "aaxplugin", "clap", "vst", "aax", "lv2", "dll", "so")
PATH_RE = re.compile(
    r"(?P<path>(?:[A-Za-z]:[\\/]|/)[^\x00\r\n<>\"|]*?\.(?:"
    + "|".join(PLUGIN_SUFFIXES)
    + r"))(?:[/\\])?",
    re.IGNORECASE,
)
TEXT_BYTES_RE = re.compile(rb"[\x20-\x7e]{4,}")
TEXT_UTF16_RE = re.compile(rb"(?:[\x20-\x7e]\x00){4,}")


@dataclass(frozen=True)
class PluginReference:
    project_entry: str
    offset: int
    path: str
    plugin_name: str
    format: str
    platform_hint: str
    state: str = "unknown; plugin state not parsed"


@dataclass(frozen=True)
class FLPChunk:
    tag: str
    payload: bytes
    payload_offset: int


def parse_flp_container(data: bytes) -> list[FLPChunk]:
    """Parse and bounds-check FLP top-level tag/length/payload chunks."""
    chunks = []
    cursor = 0
    while cursor < len(data):
        if cursor + 8 > len(data):
            raise ValueError(f"Truncated FLP chunk header at byte {cursor}")
        tag_bytes = data[cursor : cursor + 4]
        if any(byte < 0x20 or byte > 0x7E for byte in tag_bytes):
            raise ValueError(f"Invalid FLP chunk tag at byte {cursor}")
        tag = tag_bytes.decode("ascii")
        length = struct.unpack_from("<I", data, cursor + 4)[0]
        payload_offset = cursor + 8
        end = payload_offset + length
        if end > len(data):
            raise ValueError(f"FLP chunk {tag} at byte {cursor} exceeds file bounds")
        chunks.append(FLPChunk(tag=tag, payload=data[payload_offset:end], payload_offset=payload_offset))
        cursor = end

    tags = {chunk.tag for chunk in chunks}
    if "FLhd" not in tags or "FLdt" not in tags:
        raise ValueError("Not a recognized FL Studio project: FLhd or FLdt chunk is missing")
    return chunks


def format_for_path(path: str) -> str:
    suffix = path.rsplit(".", 1)[-1].casefold()
    return {
        "vst3": "VST3",
        "clap": "CLAP",
        "component": "AU",
        "vst": "VST2",
        "aax": "AAX",
        "aaxplugin": "AAX",
        "lv2": "LV2",
        "dll": "VST2 or helper DLL",
        "so": "VST2 or helper module",
    }[suffix]


def platform_for_path(path: str) -> str:
    folded = path.casefold()
    if folded.startswith("/"):
        if "/library/audio/plug-ins/" in folded:
            return "macOS"
        if "/usr/lib/lv2/" in folded or "/usr/lib/" in folded:
            return "Linux"
        return "Unix-style path; OS uncertain"
    if re.match(r"^[a-z]:[\\/]", path, re.IGNORECASE):
        return "Windows"
    return "unknown"


def decoded_strings(data: bytes) -> Iterable[tuple[int, str, int]]:
    for match in TEXT_BYTES_RE.finditer(data):
        yield match.start(), match.group().decode('ascii'), 1
    # Scan the bytes directly so invalid UTF-16 elsewhere cannot shift the offset.
    for match in TEXT_UTF16_RE.finditer(data):
        yield match.start(), match.group().decode('utf-16le'), 2


def inspect_project(data: bytes, project_entry: str) -> list[PluginReference]:
    references: dict[tuple[int, str], PluginReference] = {}
    chunks = parse_flp_container(data)
    for chunk in chunks:
        if chunk.tag != "FLdt":
            continue
        for offset, text, width in decoded_strings(chunk.payload):
            for match in PATH_RE.finditer(text):
                path = match.group("path").rstrip("/\\")
                if not path:
                    continue
                basename = re.split(r"[/\\]", path)[-1]
                name = re.sub(r"\.(?:vst3|component|aaxplugin|clap|vst|aax|lv2|dll|so)$", "", basename, flags=re.I)
                reference = PluginReference(
                    project_entry=project_entry,
                    offset=chunk.payload_offset + offset + width * match.start("path"),
                    path=path,
                    plugin_name=name,
                    format=format_for_path(path),
                    platform_hint=platform_for_path(path),
                )
                references[(reference.offset, path.casefold())] = reference
    return sorted(references.values(), key=lambda item: (item.project_entry.casefold(), item.offset))


def summarize_path_references(references: list[PluginReference]) -> dict[str, object]:
    """Summarize observed path strings without implying plugin-instance identity."""
    groups: dict[str, dict[str, object]] = {}
    formats: Counter[str] = Counter()
    platforms: Counter[str] = Counter()

    for reference in references:
        key = reference.path.replace("\\", "/")
        group = groups.setdefault(
            key,
            {
                "path": reference.path,
                "plugin_name": re.split(r'[/\\]', reference.path)[-1].rsplit('.', 1)[0],
                "format": reference.format,
                "platform_hint": reference.platform_hint,
                "offsets": [],
            },
        )
        offsets = group["offsets"]
        if isinstance(offsets, list):
            offsets.append(reference.offset)
        formats[reference.format] += 1
        platforms[reference.platform_hint] += 1

    paths = []
    for group in groups.values():
        offsets = sorted(group.pop("offsets", []))
        paths.append({**group, "occurrence_count": len(offsets), "offsets": offsets})
    paths.sort(key=lambda group: (group["offsets"][0] if group["offsets"] else -1, str(group["path"])))

    return {
        "path_reference_count": len(references),
        "distinct_path_string_count": len(groups),
        "by_format": dict(sorted(formats.items(), key=lambda item: item[0].casefold())),
        "by_platform_hint": dict(sorted(platforms.items(), key=lambda item: item[0].casefold())),
        "paths": paths,
        "count_semantics": "Counts describe readable path strings, not distinct plugin instances.",
    }


def normalized_name(value: str) -> str:
    return ''.join(c for c in value.casefold() if c.isalnum())


def catalog_guid(target):
    namespace = target.get('plugin_id_namespace')
    if namespace is None and str(target.get('source_metadata', '')).lower().endswith('.nfo'):
        namespace = 'FL VST3 GUID'
    if namespace not in ('FL VST3 GUID', 'VST3 CID') or str(target.get('format')).casefold() != 'vst3':
        return None
    try:
        guid = UUID(str(target.get('plugin_id')))
    except ValueError:
        return None
    return str(guid).upper() if guid.int else None


def catalog_id(target):
    fmt = str(target.get('format')).upper()
    namespace = target.get('plugin_id_namespace')
    value = target.get('plugin_id')
    if fmt == 'VST3':
        return catalog_guid(target)
    if not isinstance(value, str) or not value or '\0' in value:
        return None
    if fmt == 'VST2' and namespace == 'VST2 unique ID' and re.fullmatch('[a-fA-F0-9]{8}', value):
        return value.upper() if int(value, 16) not in (0, 0xffffffff) else None
    if fmt == 'CLAP' and namespace == 'CLAP ID':
        return value
    if fmt == 'AU' and namespace == 'AudioComponentDescription':
        identity = value[3:] if value.startswith('AU:') else value
        parts = identity.split(':')
        if len(parts) == 3 and all(len(part) == 4 and part.isascii() and part.isprintable() for part in parts):
            return identity
    return None


def vst2_product_matches(wrapper, target):
    # Four-byte VST2 IDs can collide. Require the vendor and product as well.
    vendor = wrapper.fields[56].decode('utf-8', 'replace').strip().casefold()
    name = wrapper.fields[54].decode('utf-8', 'replace').strip().casefold()
    return (bool(vendor and name) and vendor == str(target.get('vendor', '')).strip().casefold()
            and name == str(target.get('plugin_name') or target.get('name', '')).strip().casefold())


def target_candidates(reference: PluginReference, catalog: dict[str, object], wrapper=None, preset=None) -> list[dict[str, object]]:
    plugins = catalog.get("plugins", [])
    if not isinstance(plugins, list):
        return []

    source_name = normalized_name(reference.plugin_name)
    mapped_guid = str(UUID(preset['vst3_cid'])).upper() if preset else None
    candidates = []
    for target in plugins:
        if not isinstance(target, dict):
            continue
        name = str(target.get("name", ""))
        vendor = str(target.get("vendor", ""))
        canonical_names = {normalized_name(name), normalized_name(f"{vendor} {name}")}
        target_format = str(target.get("format", "unknown"))
        identifier = catalog_id(target)
        identity = 'product display-name match; unique plugin ID not compared'
        if wrapper and target.get('role') and target['role'] != wrapper.role:
            continue
        if wrapper and wrapper.format == target_format.upper() and identifier:
            if wrapper.identifier != identifier:
                continue
            if wrapper.format == 'VST2' and not vst2_product_matches(wrapper, target):
                continue
            identity = EXACT[wrapper.format]
        elif mapped_guid and identifier and target_format.upper() == 'VST3':
            if identifier != mapped_guid:
                continue
            identity = 'mapped_preset_class'
        elif not source_name or source_name not in canonical_names:
            continue
        candidates.append(
            {
                "name": name,
                "vendor": vendor,
                "format": target_format,
                "binary_path": target.get("binary_path"),
                "binary_exists": target.get("binary_exists"),
                "plugin_id": target.get("plugin_id"),
                "plugin_id_namespace": target.get("plugin_id_namespace") or ('FL VST3 GUID' if identifier else None),
                "plugin_version": target.get("plugin_version"),
                "role": target.get("role"),
                "identity_match": identity,
                "format_change": reference.format.casefold() != target_format.casefold(),
                "state_compatibility": "unknown; requires plugin and host validation",
            }
        )
    if (wrapper is not None and wrapper.format == 'VST3'
            and not any(item['identity_match'] == EXACT['VST3'] for item in candidates)):
        repair = waves_shell_repair_path(wrapper, catalog)
        if repair:
            product = flp.waves_product(wrapper) or {}
            candidates.append({
                "name": product.get('name') or wrapper.fields.get(54, b'').decode('utf-8', 'replace'),
                "vendor": 'Waves',
                "format": 'VST3',
                "binary_path": repair,
                "binary_exists": True,
                "plugin_id": wrapper.identifier,
                "plugin_id_namespace": 'FL VST3 GUID',
                "plugin_version": product.get('version'),
                "role": wrapper.role,
                "identity_match": WAVES_REPAIR_IDENTITY,
                "identity_source": 'waves_bundle',
                "identity_verified": False,
                "format_change": False,
                "state_compatibility": 'unchanged; only the WaveShell container path changes',
            })
    strong = {item['format'].upper() for item in candidates
              if item['identity_match'] in (*EXACT.values(), 'mapped_preset_class', WAVES_REPAIR_IDENTITY)}
    return [item for item in candidates if item['format'].upper() not in strong
            or item['identity_match'] in (*EXACT.values(), 'mapped_preset_class', WAVES_REPAIR_IDENTITY)]


def project_payloads(file_path: Path) -> Iterable[tuple[str, bytes]]:
    if file_path.suffix.casefold() == ".zip":
        with zipfile.ZipFile(file_path) as archive:
            yield from archive_project_payloads(archive)
        return

    if file_path.suffix.casefold() in ('.flp', '.fst'):
        yield file_path.name, file_path.read_bytes()
        return

    raise ValueError('Choose an FLP, an FL Studio FST preset or a zipped FLP project.')


def is_flp_archive_member(name: str) -> bool:
    return PurePosixPath(name.replace("\\", "/")).suffix.casefold() == ".flp"


def archive_project_payloads(archive: zipfile.ZipFile) -> Iterable[tuple[str, bytes]]:
    for entry in archive.infolist():
        if not entry.is_dir() and is_flp_archive_member(entry.filename):
            with archive.open(entry) as stream:
                yield entry.filename, stream.read()


def archive_member_manifest(archive: zipfile.ZipFile) -> dict[str, object]:
    members = [(index, entry) for index, entry in enumerate(archive.infolist()) if not entry.is_dir()]
    non_flp_members = [(index, entry) for index, entry in members if not is_flp_archive_member(entry.filename)]
    return {
        "container_type": "zip",
        "member_count": len(members),
        "flp_member_count": len(members) - len(non_flp_members),
        "non_flp_member_count": len(non_flp_members),
        "non_flp_uncompressed_bytes": sum(entry.file_size for _, entry in non_flp_members),
        "non_flp_compressed_bytes": sum(entry.compress_size for _, entry in non_flp_members),
        "non_flp_members": [
            {
                "index": index,
                "name": entry.filename,
                "size_bytes": entry.file_size,
                "compressed_bytes": entry.compress_size,
                "crc32": f"{entry.CRC:08x}",
            }
            for index, entry in non_flp_members
        ],
        "metadata_scope": "ZIP central-directory metadata only; non-FLP members were not read or extracted, and stored CRC-32 values were not verified.",
    }


def parse_stream(chunks):
    data_chunks = [c for c in chunks if c.tag == 'FLdt']
    if len(data_chunks) != 1 or sum(c.tag == 'FLhd' for c in chunks) != 1:
        raise ValueError('Expected one FLhd and one FLdt')
    chunk = data_chunks[0]
    stream = list(flp.events(chunk.payload, chunk.payload_offset))
    if flp.render_stream(stream, {}) != chunk.payload:
        raise ValueError('FLdt round trip failed')
    return stream


def project_report_records(
    payloads: Iterable[tuple[str, bytes]], catalog: dict[str, object] | None
) -> list[dict[str, object]]:
    projects = []
    waves = waves_installation(catalog) if catalog is not None else None
    for entry_name, payload in payloads:
        chunks = parse_flp_container(payload)
        native = []
        try:
            stream = parse_stream(chunks)
            records = {w.offset: w for w in flp.wrappers(stream)}
            hints = flp.mixer_hints(stream, records.values())
            native = native_fl.references(stream, (catalog or {}).get('native_plugins'))
            framing = {'event_count': len(stream), 'recognized_wrappers': len(records),
                       'byte_identical_round_trip': True}
            if stream and stream[0].tag == 199 and re.fullmatch(rb'[0-9.]{1,40}\0?', stream[0].payload):
                framing['fl_studio_version'] = stream[0].payload.rstrip(b'\0').decode('ascii')
        except ValueError as error:
            records = {}
            framing = {'error': str(error), 'byte_identical_round_trip': False}
        # Paths embedded in a recognized wrapper's state are not additional plugins.
        spans = iter((w.event.start, w.event.start + len(w.event.payload)) for w in records.values())
        span = next(spans, None)
        refs = {}
        for reference in inspect_project(payload, entry_name):
            while span and reference.offset >= span[1]:
                span = next(spans, None)
            if not span or reference.offset < span[0]:
                refs[reference.offset] = reference
        products = {}
        for offset, w in records.items():
            product = flp.waves_product(w)
            name = (w.fields[54].decode('utf-8', 'replace') if w.format == 'AU' else
                    re.split(r'[/\\]', w.path)[-1].rsplit('.', 1)[0])
            if product:
                products[offset] = product
                name = product['name']
            refs[offset] = PluginReference(entry_name, offset, w.path, name, w.format,
                                           platform_for_path(w.path), 'opaque wrapper field 53')
        references = sorted(refs.values(), key=lambda r: r.offset)
        reference_records = []
        for reference in references:
            record = asdict(reference)
            wrapper = records.get(reference.offset)
            record['wrapper'] = wrapper.metadata() if wrapper else None
            if waves and 'waveshell' in reference.path.casefold():
                record['waves_shell'] = waves
            if wrapper and wrapper.event_index in hints:
                record['wrapper']['mixer_hint'] = hints[wrapper.event_index]
            if reference.offset in products:
                record['wrapper']['waves_product'] = products[reference.offset]
            info = None
            if wrapper and wrapper.format == 'VST3' and 53 in wrapper.fields:
                try:
                    _, record['wrapper']['vst3_preset'] = vst3_preset.export_vst3(wrapper)
                except ValueError as error:
                    record['wrapper']['preset_skip_reason'] = str(error)
            if (wrapper and wrapper.format == 'CLAP' and 53 in wrapper.fields
                    and wrapper.identifier == 'com.FabFilter.preset-discovery.Saturn.2'):
                try:
                    _, info = saturn_preset.export_vst3(wrapper)
                except ValueError:
                    pass
                else:
                    record['wrapper']['preset_export'] = info
            record["target_candidates"] = target_candidates(reference, catalog, wrapper, info) if catalog is not None else []
            if wrapper and wrapper.version == 12 and wrapper.format in ('CLAP', 'AU') and catalog is not None:
                try:
                    record['wrapper']['conversion'] = format_option(wrapper, catalog)
                except (ValueError, OSError) as error:
                    record['wrapper']['conversion_skip_reason'] = str(error)
            if wrapper is not None and catalog is not None:
                try:
                    candidates = record["target_candidates"]
                    decisions = {}
                    decisions['auto'] = decision_dict(resolve_action(wrapper, catalog, requested=None,
                                                                    candidates=candidates))
                    formats = ['VST3', 'CLAP', 'AU']
                    if wrapper.format == 'VST2':
                        formats.append('VST2')
                    for fmt in formats:
                        decisions[fmt] = decision_dict(resolve_action(wrapper, catalog, requested=fmt,
                                                                      candidates=candidates))
                    record['decisions'] = decisions
                    auto = decisions['auto']
                    record['wrapper']['resolve'] = {
                        'auto': True,
                        'auto_decision': auto,
                        'identity_evidence': auto.get('identity_evidence'),
                        'requires_readback': bool(auto.get('requires_readback')),
                        'verification': auto.get('verification'),
                        'installed_formats': list(auto.get('installed_formats') or []),
                    }
                except (ValueError, OSError) as error:
                    record['wrapper']['resolve_error'] = str(error)
            reference_records.append(record)
        projects.append(
            {
                "entry": entry_name,
                "flp_sha256": sha256(payload).hexdigest(),
                "event_stream": framing,
                'native_plugins': native,
                'native_check': ('checked against the supplied native plugin list'
                                 if (catalog or {}).get('native_plugins') is not None
                                 else 'not checked; no native plugin list was supplied'),
                "chunks": [{"tag": chunk.tag, "payload_bytes": len(chunk.payload)} for chunk in chunks],
                "plugin_reference_count": len(references),
                "plugin_path_summary": summarize_path_references(references),
                "references": reference_records,
            }
        )
    return projects


def path_aliases(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        first_resolved = os.path.normcase(os.path.realpath(first))
        second_resolved = os.path.normcase(os.path.realpath(second))
        return first_resolved == second_resolved


def reject_output_aliases(output: Path, inputs: Iterable[Path]) -> None:
    for input_path in inputs:
        if path_aliases(output, input_path):
            raise ValueError(f"Output path aliases an input file: {input_path}")


def host_platform() -> str:
    if sys.platform == "win32":
        return "Windows"
    if sys.platform == "darwin":
        return "macOS"
    if sys.platform.startswith("linux"):
        return "Linux"
    return sys.platform


def standard_plugin_roots() -> list[tuple[Path, bool]]:
    """Return (root, include native VST2 modules) for the local OS conventions."""
    home = Path.home()
    roots: list[tuple[Path, bool]] = []
    if sys.platform == "win32":
        program_files = [Path(os.environ[key]) for key in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(key)]
        common_files = [Path(os.environ[key]) for key in ("CommonProgramFiles", "CommonProgramFiles(x86)") if os.environ.get(key)]
        local = Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else home / "AppData" / "Local"
        for root in [*(base / "Common Files" / "VST3" for base in program_files), *(base / "VST3" for base in common_files)]:
            roots.append((root, False))
        for base in program_files:
            roots.extend(
                [
                    (base / "VstPlugins", True),
                    (base / 'Steinberg' / 'VstPlugins', True),
                    (base / 'Common Files' / 'VST', True),
                    (base / "Common Files" / "VST2", True),
                    (base / "Common Files" / "CLAP", False),
                    (base / "Common Files" / "Avid" / "Audio" / "Plug-Ins", False),
                ]
            )
        roots.extend([(local / "Programs" / "Common" / "VST3", False), (local / "Programs" / "Common" / "CLAP", False)])
        roots.extend((local / 'Programs' / 'Common' / sub, True) for sub in ('VST', 'VST2'))
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(hive, r'SOFTWARE\VST', 0, winreg.KEY_READ | view) as key:
                        path = Path(os.path.expandvars(winreg.QueryValueEx(key, 'VSTPluginsPath')[0]))
                        if path.is_absolute() and path.parent != path:
                            roots.append((path, True))
                except (OSError, TypeError, ValueError):
                    continue
    elif sys.platform == "darwin":
        for base in (home / "Library" / "Audio" / "Plug-Ins", Path("/Library/Audio/Plug-Ins")):
            roots.extend((base / folder, False) for folder in ("VST", "VST3", "Components", "CLAP"))
        roots.extend(
            (base / "Avid" / "Audio" / "Plug-Ins", False)
            for base in (home / "Library" / "Application Support", Path("/Library/Application Support"))
        )
    elif sys.platform.startswith("linux"):
        roots.extend((home / folder, folder == ".vst") for folder in (".vst", ".vst3", ".clap", ".lv2"))
        for base in (Path("/usr/lib"), Path("/usr/local/lib"), Path("/usr/lib64")):
            roots.extend((base / folder, folder == "vst") for folder in ("vst", "vst3", "clap", "lv2"))
            try:
                roots.extend((arch / folder, folder == "vst") for arch in base.glob("*") if arch.is_dir() for folder in ("vst", "vst3", "clap", "lv2"))
            except OSError:
                pass

    for variable in ('VST_PATH', 'VST3_PATH', 'CLAP_PATH', 'LV2_PATH'):
        for value in os.environ.get(variable, '').split(os.pathsep):
            if value and Path(value).is_absolute() and Path(value).parent != Path(value):
                roots.append((Path(value), variable == 'VST_PATH'))
    unique: dict[str, tuple[Path, bool]] = {}
    for root, allow_modules in roots:
        unique[str(root).casefold() if sys.platform == 'win32' else str(root)] = (root, allow_modules)
    return list(unique.values())


def plugin_format(path: Path, allow_native_modules: bool) -> str | None:
    suffix = path.suffix.casefold()
    formats = {
        ".vst3": "VST3",
        ".clap": "CLAP",
        ".component": "AU",
        ".vst": "VST2",
        ".aaxplugin": "AAX",
        ".lv2": "LV2",
    }
    if suffix == ".dll" and allow_native_modules:
        return "VST2 or helper DLL"
    if suffix == ".so" and allow_native_modules:
        return "VST2 or helper module"
    return formats.get(suffix)


def _moduleinfo_role(plugin_class):
    raw = plugin_class.get('Sub Categories', plugin_class.get('SubCategories'))
    if isinstance(raw, str):
        values = raw.split('|')
    elif isinstance(raw, list):
        values = [part for value in raw if isinstance(value, str) for part in value.split('|')]
    else:
        return None
    tokens = {value.strip().casefold() for value in values if value.strip()}
    effect, instrument = 'fx' in tokens, 'instrument' in tokens
    if effect == instrument:
        return None
    return 'Effects' if effect else 'Generators'


def parse_vst3_moduleinfo(payload: bytes) -> list[dict[str, object]]:
    try:
        data = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []

    factory = data.get("Factory Info") or data.get("FactoryInfo") or {}
    vendor = factory.get('Vendor') if isinstance(factory, dict) else None
    vendor = vendor.strip() if isinstance(vendor, str) else ''
    version = str(data.get("Version", ""))
    classes = data.get("Classes", [])
    if not isinstance(classes, list):
        return []

    identities = []
    for plugin_class in classes:
        if not isinstance(plugin_class, dict):
            continue
        if plugin_class.get('Category') not in (None, 'Audio Module Class'):
            continue
        name = plugin_class.get("Name") or plugin_class.get("name")
        name = name.strip() if isinstance(name, str) else ''
        class_id = plugin_class.get("CID") or plugin_class.get("Cid") or plugin_class.get("cid")
        if not name and not class_id:
            continue
        guid = catalog_guid({'format': 'VST3', 'plugin_id_namespace': 'VST3 CID', 'plugin_id': class_id})
        role = _moduleinfo_role(plugin_class)
        verified = (plugin_class.get('Category') == 'Audio Module Class' and guid and normalized_name(name)
                    and normalized_name(vendor) not in ('', 'unknown') and role is not None)
        identities.append(
            {
                "name": str(name or "unknown VST3 class"),
                "vendor": vendor,
                "plugin_id": guid or (str(class_id) if class_id is not None else None),
                "plugin_id_namespace": "VST3 CID" if class_id is not None else None,
                "plugin_version": version or str(plugin_class.get("Version", "")),
                "role": role,
                "vst3_metadata_verified": bool(verified),
                "metadata_status": "VST3 moduleinfo.json",
            }
        )
    return identities


def parse_au_info_plist(payload: bytes) -> list[dict[str, object]]:
    try:
        data = plistlib.loads(payload)
    except (ValueError, plistlib.InvalidFileException):
        return []
    if not isinstance(data, dict):
        return []

    components = data.get("AudioComponents", [])
    if not isinstance(components, list):
        return []
    identities = []
    for component in components:
        if not isinstance(component, dict):
            continue
        name = component.get("name") or data.get("CFBundleName")
        component_type = component.get("type")
        subtype = component.get("subtype")
        manufacturer = component.get("manufacturer")
        parts = [str(value) for value in (component_type, subtype, manufacturer) if value is not None]
        plugin_id = f"AU:{':'.join(parts)}" if len(parts) == 3 else None
        if not name and not plugin_id:
            continue
        identities.append(
            {
                "name": str(name or "unknown Audio Unit"),
                "vendor": str(component.get("manufacturer", "")),
                "plugin_id": plugin_id,
                "plugin_id_namespace": "AudioComponentDescription" if plugin_id else None,
                "plugin_version": str(component.get("version", data.get("CFBundleShortVersionString", ""))),
                "metadata_status": "Audio Unit Info.plist",
            }
        )
    return identities


def read_bundle_identities(path: Path, plugin_type: str) -> list[dict[str, object]]:
    if plugin_type == "VST3":
        candidates = [path / "Contents" / "Resources" / "moduleinfo.json"]
        parser = parse_vst3_moduleinfo
    elif plugin_type == "AU":
        candidates = [path / "Contents" / "Info.plist"]
        parser = parse_au_info_plist
    else:
        return []

    for metadata_path in candidates:
        try:
            payload = metadata_path.read_bytes()
        except OSError:
            continue
        identities = parser(payload)
        if identities:
            return identities
    return []


def user_data():
    if sys.platform == 'win32' and os.environ.get('LOCALAPPDATA'):
        return Path(os.environ['LOCALAPPDATA']) / 'pluginconverter'
    return Path.home() / '.pluginconverter'


def saved_roots():
    try:
        data = json.loads((user_data() / 'folders.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [Path(p) for p in data if isinstance(p, str) and '\0' not in p and Path(p).is_absolute()
            and Path(p).parent != Path(p)]


def scan_local(extra_roots=None, database=None):
    folders = list(dict.fromkeys([*saved_roots(), *(extra_roots or [])]))
    return inventory_plugins(folders, database or default_database())


def waves_installation(catalog):
    """Return the installed WaveShell and its products, or None."""
    if not isinstance(catalog, dict):
        return None
    shell = None
    shell_path = None
    products = {}
    for target in catalog.get("plugins", []) or []:
        if not isinstance(target, dict) or str(target.get("format", "")).casefold() != 'vst3':
            continue
        path = str(target.get("binary_path") or "")
        if 'waveshell' not in path.casefold():
            continue
        shell_path = shell_path or path
        shell = shell or os.path.basename(path)
        name = str(target.get("name") or "").strip()
        if name:
            products.setdefault(normalized_name(name), name)
    if not shell:
        return None
    return {"shell": shell, "path": shell_path,
            "products": sorted(products.values(), key=str.casefold)}


_WAVES_BUNDLE_CACHE: dict = {}


def _waves_folder_mtime(path: Path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def waves_bundle_names():
    """Names of Waves products whose files are installed, lowercased and alphanumeric."""
    bases = tuple(base for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles')) if base)
    folders = []
    for base in bases:
        try:
            folders.extend(sorted((Path(base) / 'Waves').glob('Plug-Ins V*')))
        except OSError:
            continue
    signature = (bases, tuple((str(folder), _waves_folder_mtime(folder)) for folder in folders))
    cached = _WAVES_BUNDLE_CACHE.get(signature)
    if cached is not None:
        return cached
    names = set()
    for folder in folders:
        try:
            bundles = list(folder.glob('*.bundle'))
        except OSError:
            continue
        for bundle in bundles:
            stem = bundle.stem
            names.add(normalized_name(stem))
            alias = re.sub(r'\s+(?:Mono|Stereo)$', '', stem, flags=re.IGNORECASE)
            names.add(normalized_name(alias))
    _WAVES_BUNDLE_CACHE.clear()
    _WAVES_BUNDLE_CACHE[signature] = names
    return names


def _waves_cache_clear():
    _WAVES_BUNDLE_CACHE.clear()


waves_bundle_names.cache_clear = _waves_cache_clear


def _waves_product_aliases(name):
    base = re.sub(r'\s+(?:Mono|Stereo)$', '', str(name or '').strip(), flags=re.IGNORECASE)
    return {value for value in (normalized_name(str(name or '')), normalized_name(base)) if value}


def _installed_wave_shells(catalog):
    shells = {}
    for target in catalog.get('plugins', []) or []:
        if not isinstance(target, dict) or str(target.get('format', '')).casefold() != 'vst3':
            continue
        raw = str(target.get('binary_path') or '')
        if raw and 'waveshell' in raw.casefold():
            shells.setdefault(os.path.normcase(raw), raw)
    return shells


def waves_shell_repair_path(wrapper, catalog):
    """Return the installed WaveShell path when the project's Waves product files exist.

    A single-file WaveShell exposes its classes only through FL Studio's database.
    When the product is installed but not yet indexed there, the saved macOS
    WaveShell path is still wrong on Windows. Only the container path changes; the
    saved class ID and state stay untouched.
    """
    if wrapper.format != 'VST3' or not isinstance(catalog, dict):
        return None
    shells = _installed_wave_shells(catalog)
    if len(shells) != 1:
        return None
    destination = Path(next(iter(shells.values())))
    if (not destination.is_absolute() or '\0' in str(destination)
            or destination.suffix.casefold() != '.vst3' or not destination.is_file()):
        return None
    product = flp.waves_product(wrapper)
    if not product:
        return None
    aliases = _waves_product_aliases(product['name'])
    if not (aliases & waves_bundle_names()):
        return None
    destination_key = os.path.normcase(str(destination))
    for target in catalog.get('plugins', []) or []:
        if not isinstance(target, dict) or str(target.get('format', '')).casefold() != 'vst3':
            continue
        role = target.get('role')
        if role not in ('Effects', 'Generators'):
            continue
        if os.path.normcase(str(Path(str(target.get('binary_path') or '')))) != destination_key:
            continue
        names = set()
        for key in ('name', 'plugin_name', 'vst3_metadata_name'):
            names |= _waves_product_aliases(target.get(key))
        if names & aliases and role != wrapper.role:
            return None
    if os.path.normcase(str(wrapper.path)) == destination_key:
        return None
    return str(destination)


def database_identity(plugin):
    preset = Path(plugin['source_metadata']).with_suffix('.fst')
    try:
        stream = parse_stream(parse_flp_container(preset.read_bytes()))
        wrapper, = flp.wrappers(stream)
    except (OSError, ValueError):
        return None
    if (wrapper.format == plugin['format'] and wrapper.role == plugin['role']
            and Path(wrapper.path) == Path(plugin['binary_path'])):
        return wrapper
    return None


def inventory_plugins(extra_roots: list[Path] | None = None, database: Path | None = None) -> dict[str, object]:
    from fl_database import installed_entries

    roots = standard_plugin_roots()
    include_native_modules = sys.platform == "win32" or sys.platform.startswith("linux")
    roots.extend((root.expanduser().absolute(), include_native_modules) for root in extra_roots or [])
    plugins_by_identity: dict[str, dict[str, object]] = {}
    inspected_roots = []
    warnings = []
    database_paths = set()
    requested = {r.expanduser().absolute() for r in extra_roots or []}

    def path_key_for(entry):
        try:
            resolved = str(entry.resolve(strict=False))
        except (OSError, RuntimeError) as error:
            warnings.append(f'Cannot resolve {entry}: {error}')
            resolved = str(entry)
        return resolved.casefold() if sys.platform == 'win32' else resolved

    if database is not None:
        for plugin in installed_entries(database, warnings):
            if plugin['format'] == 'CLAP':
                stub = database_identity(plugin)
                if stub and catalog_id(plugin) not in (None, stub.identifier):
                    warnings.append(f"Conflicting CLAP IDs: {plugin['name']}")
                    plugin.update(plugin_id=None, plugin_id_namespace=None)
                elif stub:
                    plugin.update(plugin_id=stub.identifier, plugin_id_namespace='CLAP ID')
            path_key = path_key_for(Path(plugin['binary_path']))
            database_paths.add(path_key)
            guid = catalog_id(plugin)
            key = guid or plugin['plugin_id'] or plugin['name']
            plugins_by_identity[f'{path_key}|{key}'] = plugin

    for root, allow_native_modules in roots:
        if not root.is_dir():
            if root in requested:
                warnings.append(f'Plugin directory unavailable: {root}')
            continue
        inspected_roots.append(str(root))

        def report_walk_error(error: OSError) -> None:
            warnings.append(f'Cannot scan plugin directory: {error}')

        for current, directories, filenames in os.walk(root, onerror=report_walk_error, followlinks=False):
            current_path = Path(current)
            entries = [(current_path / name, True) for name in directories] + [(current_path / name, False) for name in filenames]
            for entry, is_directory in entries:
                fmt = plugin_format(entry, allow_native_modules)
                if not fmt:
                    continue
                path_key = path_key_for(entry)
                identities = read_bundle_identities(entry, fmt)
                if is_directory:
                    directories.remove(entry.name)
                if not identities and path_key in database_paths:
                    continue
                if not identities:
                    vendor = entry.parent.name if entry.parent != root else "unknown"
                    identities = [
                        {
                            "name": entry.stem,
                            "vendor": vendor,
                            "plugin_id": None,
                            "plugin_id_namespace": None,
                            "plugin_version": "",
                            "metadata_status": "filesystem discovery only; unique plugin ID not read",
                        }
                    ]
                for identity in identities:
                    plugin_id = identity.get("plugin_id")
                    identity_key = catalog_guid({**identity, 'format': fmt}) or str(plugin_id or identity.get('name', ''))
                    key = f"{path_key}|{identity_key}"
                    if key in plugins_by_identity:
                        previous = plugins_by_identity[key]
                        if identity.get('vst3_metadata_verified') and previous.get('source_metadata'):
                            same_class = (fmt == 'VST3' and previous.get('format') == 'VST3'
                                          and catalog_guid(previous) == catalog_guid({**identity, 'format': fmt})
                                          and previous.get('role') == identity.get('role')
                                          and (not str(previous.get('vendor', '')).strip()
                                               or normalized_name(str(previous['vendor'])) == normalized_name(str(identity['vendor']))))
                            if same_class:
                                previous.update(vendor=identity['vendor'], role=identity['role'],
                                                vst3_metadata_name=identity['name'],
                                                vst3_metadata_verified=True,
                                                vst3_metadata_path=str(entry / 'Contents' / 'Resources' / 'moduleinfo.json'),
                                                metadata_status='FL Studio Installed database + VST3 moduleinfo.json')
                            else:
                                previous['vst3_identity_conflict'] = True
                                warnings.append(f'Conflicting FL database and VST3 moduleinfo identity: {entry}')
                        continue
                    metadata_path = (entry / 'Contents' / 'Resources' / 'moduleinfo.json'
                                     if fmt == 'VST3' and identity.get('vst3_metadata_verified') else None)
                    plugins_by_identity[key] = {
                        "name": identity.get("name", entry.stem),
                        "plugin_name": identity.get("name", entry.stem),
                        "vendor": identity.get("vendor") or (entry.parent.name if entry.parent != root else "unknown"),
                        "format": fmt,
                        "role": identity.get('role'),
                        "binary_path": str(entry),
                        "binary_exists": entry.exists(),
                        "plugin_id": plugin_id,
                        "plugin_id_namespace": identity.get("plugin_id_namespace"),
                        "plugin_version": identity.get("plugin_version", ""),
                        "vst3_metadata_verified": bool(identity.get('vst3_metadata_verified')),
                        **({'vst3_metadata_name': identity['name']} if identity.get('vst3_metadata_verified') else {}),
                        **({'vst3_metadata_path': str(metadata_path)} if metadata_path else {}),
                        "metadata_status": identity.get("metadata_status", "filesystem discovery only; unique plugin ID not read"),
                    }

    plugins = sorted(plugins_by_identity.values(), key=lambda item: (str(item["vendor"]).casefold(), str(item["name"]).casefold(), str(item["format"])))
    return {
        "schema_version": 2,
        'native_plugins': native_fl.inventory(database),
        "generated_at": datetime.now().astimezone().isoformat(),
        "platform": host_platform(),
        "target_count": len(plugins),
        "inspected_roots": sorted(set(inspected_roots), key=str.casefold),
        'fl_database': str(database) if database is not None else None,
        'warnings': warnings,
        "plugins": plugins,
        "limitations": [
            'Custom folders outside the database, known plugin locations and configured scan roots may be missed.',
            "Filesystem discovery does not prove that a plug-in loads, is licensed, or is compatible with a host.",
            "VST3 CIDs and Audio Unit component identifiers are read when standard bundle metadata exists; other formats may remain name-only.",
        ],
    }


def report_for(file_path: Path, catalog_path: Path | None = None, *, catalog=None) -> dict[str, object]:
    if catalog_path:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8-sig"))
        if not isinstance(catalog, dict) or not isinstance(catalog.get('plugins'), list):
            raise ValueError("Target catalog must be a JSON object with a 'plugins' array")

    archive_manifest = None
    if file_path.suffix.casefold() == ".zip":
        with zipfile.ZipFile(file_path) as archive:
            archive_manifest = archive_member_manifest(archive)
            projects = project_report_records(archive_project_payloads(archive), catalog)
    else:
        projects = project_report_records(project_payloads(file_path), catalog)

    report = {
        "input": str(file_path),
        "projects_found": len(projects),
        "projects": projects,
        "conversion_status": "inspection only; no project data was changed",
        "limitations": [
            "Recognized wrappers expose structured metadata. Other paths are string observations.",
            "A plugin path does not identify whether opaque saved state can move between formats.",
            "Parameter automation, plug-in state, and project references require host- and plug-in-specific adapters and validation.",
        ],
    }
    if archive_manifest is not None:
        report["archive"] = archive_manifest
    return report


def _product_name_match(source, target, vendor):
    source_name, target_name = normalized_name(str(source)), normalized_name(str(target))
    if not source_name or not target_name:
        return False
    if source_name == target_name:
        return True
    prefix = normalized_name(str(vendor))
    if not prefix:
        return False
    if source_name.startswith(prefix) and source_name[len(prefix):] == target_name:
        return True
    return target_name.startswith(prefix) and target_name[len(prefix):] == source_name


def _moduleinfo_identity(item, path, guid):
    """Revalidate a scanned VST3 CID, role and names against its local moduleinfo."""
    role = item.get('role')
    if role not in ('Effects', 'Generators'):
        return None
    bundle = Path(path)
    module = bundle / 'Contents' / 'Resources' / 'moduleinfo.json'
    recorded = item.get('vst3_metadata_path')
    try:
        if (recorded is not None and (not isinstance(recorded, str) or not recorded or '\0' in recorded
                or os.path.normcase(str(Path(recorded).resolve(strict=True)))
                != os.path.normcase(str(module.resolve(strict=True))))):
            return None
        identities = parse_vst3_moduleinfo(module.read_bytes())
    except (OSError, RuntimeError, ValueError):
        return None
    matches = [identity for identity in identities
               if identity.get('vst3_metadata_verified') is True
               and catalog_guid({**identity, 'format': 'VST3'}) == guid]
    if len(matches) != 1:
        return None
    identity = matches[0]
    if (identity.get('role') != role or identity['name'] != item.get('vst3_metadata_name', item.get('plugin_name', item.get('name')))
            or (str(item.get('vendor', '')).strip()
                and normalized_name(str(identity.get('vendor', ''))) != normalized_name(str(item.get('vendor', ''))))):
        return None
    return identity


def _database_vst3_target(item, guid):
    source = item.get('source_metadata')
    if not isinstance(source, str) or not source.casefold().endswith('.nfo'):
        return None
    try:
        target = database_identity(item)
    except (OSError, ValueError, KeyError, IndexError):
        return None
    if (not target or target.version != 8 or target.format != 'VST3' or target.identifier != guid
            or (item.get('role') and target.role != item.get('role'))):
        return None
    target_vendor = target.fields.get(56, b'').decode('utf-8', 'replace').strip()
    if (not target_vendor or (item.get('vendor') and normalized_name(str(item['vendor']))
                              != normalized_name(target_vendor))):
        return None
    return target


def _metadata_vst3_target(identity, path, guid):
    kind = 7 if identity['role'] == 'Effects' else 8
    fields = {50: struct.pack('<4I', kind, 0, 0, 0), 52: UUID(guid).bytes_le,
              54: identity['name'].encode('utf-8'), 55: path.encode('utf-8'),
              56: identity['vendor'].encode('utf-8')}
    event = flp.Event(0, 0, b'', bytes((8,)))
    return flp.Wrapper(0, event, fields, 0, path, 'VST3', guid, None)


def local_path(candidate):
    path = candidate.get('binary_path')
    fmt = str(candidate.get('format')).upper()
    suffixes = {'VST3': ('.vst3',), 'VST2': ('.vst', '.dll', '.so'), 'CLAP': ('.clap',), 'AU': ('.component',)}
    if (candidate.get('binary_exists') is not True
            or not isinstance(path, str) or not path.lower().endswith(suffixes.get(fmt, ())) or '\0' in path):
        return None
    target = Path(path)
    if (not target.is_absolute() or '..' in target.parts or not (target.is_file() or target.is_dir())
            or (target.suffix.lower() in ('.dll', '.so') and not target.is_file())):
        return None
    return path


def exact_target(wrapper, catalog):
    if wrapper.format not in EXACT:
        return None
    reference = PluginReference('', wrapper.offset, wrapper.path, '', wrapper.format, platform_for_path(wrapper.path))
    choices = [c for c in target_candidates(reference, catalog, wrapper)
               if c['identity_match'] in (EXACT[wrapper.format], WAVES_REPAIR_IDENTITY)]
    return local_path(choices[0]) if len(choices) == 1 else None


def _catalog_names(item):
    return tuple(str(item.get(key, '')).strip() for key in ('plugin_name', 'name', 'vst3_metadata_name')
                 if isinstance(item.get(key), str) and item.get(key).strip())


def _au_fourcc_matches(wrapper, guid):
    raw = UUID(guid).bytes
    manufacturer = wrapper.fields[52][:4][::-1]
    subtype = wrapper.fields[52][8:12][::-1]
    return ((guid.startswith('ABCDEF01-9182-FAEB-') and raw[8:] == manufacturer + subtype)
            or (raw[:7] == b'VST' + subtype and manufacturer == b'VST '))


def _au_identity_is_recognized(wrapper, guid):
    raw = UUID(guid).bytes
    manufacturer = wrapper.fields[52][:4][::-1]
    return manufacturer == b'VST ' or guid.startswith('ABCDEF01-9182-FAEB-') or raw[:3] == b'VST'


def au_available():
    """Return whether the macOS arm64 Audio Unit target probe can run on this host."""
    try:
        import au_probe
    except ImportError:
        return sys.platform == 'darwin' and platform.machine().lower() == 'arm64'
    try:
        return bool(au_probe.capability())
    except (AttributeError, OSError, ValueError):
        return False


def readback_available():
    """Return whether installed-plugin state readback can run on this host for any format."""
    try:
        import vst3_probe
        if vst3_probe.capability():
            return True
    except (ImportError, AttributeError, OSError):
        if sys.platform == 'win32' and sys.maxsize > 2 ** 32:
            return True
    try:
        import clap_probe
        if clap_probe.capability():
            return True
    except (ImportError, AttributeError, OSError):
        pass
    return False


def allowed_conversion_targets(source_format):
    source = str(source_format or '').upper()
    targets = {'CLAP': ('VST3',), 'AU': ('VST3',), 'VST3': ('CLAP',)}.get(source, ())
    if source == 'VST3' and au_available():
        targets = (*targets, 'AU')
    return targets


def _normalize_version(value):
    if not isinstance(value, str):
        return None
    text = re.sub(r'^(?:version|v)\s*', '', value.strip(), flags=re.IGNORECASE)
    return text if re.fullmatch(r'\d+(?:\.\d+)*', text) else None


def _basename_version(path):
    stem = re.split(r'[/\\]', str(path or ''))[-1]
    stem = re.sub(r'\.(?:vst3|clap|vst|dll|so|component|aaxplugin)$', '', stem, flags=re.IGNORECASE)
    matches = re.findall(r'(?<![A-Za-z0-9.])(\d+(?:\.\d+)+)(?![0-9.])', stem)
    return _normalize_version(matches[-1]) if matches else None


def _saved_version_hint(wrapper):
    try:
        if wrapper.format == 'VST3':
            product = flp.waves_product(wrapper)
            if product:
                return _normalize_version(product.get('version'))
    except (AttributeError, KeyError, ValueError):
        pass
    return _basename_version(getattr(wrapper, 'path', ''))


def _installed_version(item):
    if not isinstance(item, dict):
        return None
    return _normalize_version(str(item.get('plugin_version') or '')) or _basename_version(item.get('binary_path'))


def version_pair(saved, installed):
    saved, installed = _normalize_version(saved), _normalize_version(installed)
    diff = None
    if saved and installed and normalized_name(saved.replace('.', '')) != normalized_name(installed.replace('.', '')):
        diff = f'{saved} -> {installed}'
    return {'installed_version': installed, 'version_diff': diff,
            'version_source': {'saved': saved, 'installed': installed}}


def _identity_ref(fmt, value):
    return {'kind': IDENTITY_KINDS.get(str(fmt).upper(), str(fmt).lower()), 'value': value} if value else None


def _au_binary_has_arm64(path):
    try:
        import probe_bundle
        binary = probe_bundle.binary_for(Path(path), 'AU', 'macos')
        return bool(binary and probe_bundle.check_arch(binary, 'arm64'))
    except (ImportError, OSError, ValueError):
        return False


def _same_format_records(wrapper, candidates):
    fmt = wrapper.format
    if fmt not in EXACT:
        return []
    records = []
    for candidate in candidates or []:
        if not isinstance(candidate, dict) or str(candidate.get('format', '')).upper() != fmt:
            continue
        identity = candidate.get('identity_match')
        if identity not in (EXACT[fmt], WAVES_REPAIR_IDENTITY):
            continue
        role = candidate.get('role')
        if role in ('Effects', 'Generators') and role != wrapper.role:
            continue
        path = local_path(candidate)
        if not path:
            continue
        records.append({
            'format': fmt,
            'binary_path': path,
            'identifier': wrapper.identifier,
            'name': str(candidate.get('name') or ''),
            'vendor': str(candidate.get('vendor') or ''),
            'role': wrapper.role,
            'version': _installed_version(candidate),
            'mode': None,
            'option': None,
            'target': None,
            'verification': 'path_only',
            'requires_readback': False,
            'identity_evidence': ('WaveShell bundle and installed product files identify the product; only the container path changes.'
                                  if identity == WAVES_REPAIR_IDENTITY else
                                  'Wrapper and catalog identities match within the same plugin format.'),
            'exact': True,
        })
    return records


def _vst3_install_records(wrapper, catalog):
    if wrapper.format not in ('CLAP', 'AU'):
        return []
    try:
        matches = _vst3_target_matches(wrapper, catalog)
    except (ValueError, OSError):
        return []
    records = []
    for match in matches:
        item = match['item']
        path = local_path(item)
        if not path:
            continue
        cid = catalog_guid(item)
        mode = match['mode']
        requires_readback = mode == 'installed_vst3'
        option = {'mode': mode, 'binary_path': path, 'cid': cid, 'format': 'VST3'}
        if mode == 'installed_vst3':
            option['identity_source'] = 'vst3_moduleinfo' if match['metadata'] else 'fl_database_stub'
        if match.get('can_embed_auto_tune'):
            preset_transfer.auto_tune_state(wrapper)
            option['can_embed_auto_tune'] = True
        target = match.get('target')
        if target is not None:
            name = target.fields[54].decode('utf-8', 'replace')
            vendor = target.fields.get(56, b'').decode('utf-8', 'replace')
        else:
            name = str(item.get('name') or item.get('plugin_name') or '')
            vendor = str(item.get('vendor') or '')
        if mode == 'installed_vst3':
            evidence = ('VST3 moduleinfo class ID, product name, vendor and role match.'
                        if match['metadata'] else
                        'FL Studio database stub class ID, product name, vendor and role match.')
        else:
            evidence = 'Registered offline preset adapter for this exact plugin class.'
        records.append({
            'format': 'VST3',
            'binary_path': path,
            'identifier': cid,
            'name': name,
            'vendor': vendor,
            'role': wrapper.role,
            'version': _installed_version(item),
            'mode': mode,
            'option': option,
            'target': target,
            'verification': 'installed_plugin_readback' if requires_readback else 'offline_preset_adapter',
            'requires_readback': requires_readback,
            'identity_evidence': evidence,
            'exact': False,
        })
    return records


def _clap_install_records(wrapper, catalog):
    if wrapper.format != 'VST3' or 'CLAP' not in allowed_conversion_targets(wrapper.format):
        return []
    source_name = wrapper.fields.get(54, b'').decode('utf-8', 'replace').strip()
    source_vendor = wrapper.fields.get(56, b'').decode('utf-8', 'replace').strip()
    if not source_name or 'shell' in normalized_name(source_name):
        return []
    records = []
    for item in catalog.get('plugins', []):
        if not isinstance(item, dict) or str(item.get('format', '')).upper() != 'CLAP':
            continue
        identifier = catalog_id(item)
        if not identifier or item.get('role') != wrapper.role:
            continue
        path = local_path(item)
        if not path:
            continue
        vendor = str(item.get('vendor') or '').strip()
        if normalized_name(vendor) in ('', 'unknown'):
            continue
        names = _catalog_names(item)
        if not any(_product_name_match(source_name, name, source_vendor or vendor) for name in names):
            continue
        if source_vendor and normalized_name(source_vendor) != normalized_name(vendor):
            continue
        name = names[0] if names else identifier
        option = {'mode': 'installed_clap', 'binary_path': path, 'cid': identifier, 'format': 'CLAP'}
        records.append({
            'format': 'CLAP',
            'binary_path': path,
            'identifier': identifier,
            'name': name,
            'vendor': vendor,
            'role': wrapper.role,
            'version': _installed_version(item),
            'mode': 'installed_clap',
            'option': option,
            'target': {'format': 'CLAP', 'identifier': identifier, 'name': name, 'vendor': vendor, 'role': wrapper.role},
            'verification': 'installed_plugin_readback',
            'requires_readback': True,
            'identity_evidence': 'CLAP ID, product name, vendor and role match; state readback is verified at conversion time.',
            'exact': False,
        })
    return records


def _au_install_records(wrapper, catalog):
    if wrapper.format != 'VST3' or not au_available():
        return []
    source_name = wrapper.fields.get(54, b'').decode('utf-8', 'replace').strip()
    source_vendor = wrapper.fields.get(56, b'').decode('utf-8', 'replace').strip()
    if not source_name or 'shell' in normalized_name(source_name):
        return []
    records = []
    for item in catalog.get('plugins', []):
        if not isinstance(item, dict) or str(item.get('format', '')).upper() != 'AU':
            continue
        identifier = catalog_id(item)
        if not identifier:
            continue
        type_code = identifier.split(':')[0]
        role = {'aumu': 'Generators', 'aufx': 'Effects', 'aumf': 'Effects'}.get(type_code)
        if role != wrapper.role:
            continue
        path = local_path(item)
        if not path or not _au_binary_has_arm64(path):
            continue
        names = _catalog_names(item)
        if not any(_product_name_match(source_name, name, source_vendor) for name in names):
            continue
        name = names[0] if names else identifier
        option = {'mode': 'installed_au', 'binary_path': path, 'cid': identifier, 'format': 'AU'}
        records.append({
            'format': 'AU',
            'binary_path': path,
            'identifier': identifier,
            'name': name,
            'vendor': str(item.get('vendor') or ''),
            'role': wrapper.role,
            'version': _installed_version(item),
            'mode': 'installed_au',
            'option': option,
            'target': {'format': 'AU', 'identifier': identifier, 'name': name, 'role': wrapper.role, 'type': type_code},
            'verification': 'installed_plugin_readback',
            'requires_readback': True,
            'identity_evidence': 'Audio Unit component identity, product name and role match; the ClassInfo round-trip is verified at conversion time.',
            'exact': False,
        })
    return records


def installation_records(wrapper, reference, catalog, candidates=None, preset=None):
    """Collect verified installed targets for one saved wrapper (same format first)."""
    if candidates is None:
        candidates = target_candidates(reference, catalog, wrapper, preset)
    records = _same_format_records(wrapper, candidates)
    records += _vst3_install_records(wrapper, catalog)
    records += _clap_install_records(wrapper, catalog)
    records += _au_install_records(wrapper, catalog)
    unique = {}
    for record in records:
        key = (record['format'], os.path.normcase(record['binary_path']), record['identifier'])
        unique.setdefault(key, record)
    return list(unique.values())


@dataclass(frozen=True)
class AutoDecision:
    action: str
    status: str
    reason: str
    operation: str | None = None
    target_format: str | None = None
    target_identity: dict | None = None
    verification: str = 'none'
    requires_readback: bool = False
    option: dict | None = None
    target: object | None = None
    installed_formats: tuple = ()
    installed_candidates: tuple = ()
    identity_evidence: str = ''
    saved_version_hint: str | None = None
    installed_version: str | None = None
    version_diff: str | None = None
    version_source: dict | None = None
    missing: bool = False


def decision_dict(decision):
    """Serialize an AutoDecision for the report sidecar, plan jobs and receipts."""
    if decision is None:
        return None
    if isinstance(decision, dict):
        return decision
    return {
        'action': decision.action,
        'status': decision.status,
        'reason': decision.reason,
        'operation': decision.operation,
        'target_format': decision.target_format,
        'target_identity': decision.target_identity,
        'verification': decision.verification,
        'requires_readback': bool(decision.requires_readback),
        'option': decision.option,
        'installed_formats': list(decision.installed_formats),
        'installed_candidates': [dict(item) for item in decision.installed_candidates],
        'identity_evidence': decision.identity_evidence,
        'saved_version_hint': decision.saved_version_hint,
        'installed_version': decision.installed_version,
        'version_diff': decision.version_diff,
        'version_source': decision.version_source,
        'missing': bool(decision.missing),
    }


def _decision_sidecar(decision):
    return {
        'auto': None,
        'auto_decision': decision_dict(decision),
        'identity_evidence': decision.identity_evidence,
        'requires_readback': bool(decision.requires_readback),
        'verification': decision.verification,
        'installed_formats': list(decision.installed_formats),
    }


def resolve_action(wrapper, catalog, *, requested=None, candidates=None, preset=None, reference=None):
    """Resolve one saved wrapper to a relink, already-linked, convert or blocked decision.

    Shared by the report sidecar, the dry-run plan, the writer and the missing classifier.
    Same-format exact identity is preferred only when that target is actually installed;
    an explicit requested format restricts (and overrides) the automatic preference.
    """
    requested_format = None
    if requested is not None and str(requested).strip().casefold() not in ('', 'auto'):
        requested_format = str(requested).strip().upper()
    source = str(wrapper.format or '').upper()
    if reference is None:
        reference = PluginReference('', getattr(wrapper, 'offset', 0), wrapper.path, '', source, platform_for_path(wrapper.path))
    if candidates is None:
        candidates = target_candidates(reference, catalog, wrapper, preset)
    raw = [candidate for candidate in (candidates or []) if isinstance(candidate, dict)]
    records = installation_records(wrapper, reference, catalog, raw, preset)
    installed_formats = tuple(sorted({record['format'] for record in records}))
    installed_candidates = tuple(
        {'format': record['format'], 'binary_path': record['binary_path'], 'plugin_id': record['identifier']}
        for record in records)
    saved_hint = _saved_version_hint(wrapper)

    def build(action, status, reason, record=None, *, operation=None, identity_evidence='', **extra):
        if record is not None:
            target_format = record['format']
            target_identity = _identity_ref(record['format'], record['identifier'])
            pair = version_pair(saved_hint, record['version'])
            chosen_operation = operation or (None if record['exact'] else
                                             f'{source.lower()}_to_{record["format"].lower()}')
            verification = record['verification']
            requires_readback = record['requires_readback']
            option = record['option']
            target = record['target']
            evidence = identity_evidence or record['identity_evidence']
        else:
            target_format = extra.pop('target_format', None)
            target_identity = extra.pop('target_identity', None)
            pair = version_pair(saved_hint, None)
            chosen_operation = operation
            verification = extra.pop('verification', 'none')
            requires_readback = extra.pop('requires_readback', False)
            option = None
            target = None
            evidence = identity_evidence
        missing = (not installed_formats) and status not in ('multiple_projects', 'target_format_not_selected')
        return AutoDecision(
            action=action, status=status, reason=reason, operation=chosen_operation,
            target_format=target_format, target_identity=target_identity, verification=verification,
            requires_readback=requires_readback, option=option, target=target,
            installed_formats=installed_formats, installed_candidates=installed_candidates,
            identity_evidence=evidence, saved_version_hint=saved_hint, missing=missing,
            installed_version=pair['installed_version'], version_diff=pair['version_diff'],
            version_source=pair['version_source'], **extra)

    def same_format_decision(same_records):
        if len(same_records) > 1:
            return build('blocked', 'ambiguous_target', 'Multiple installed same-format copies match this identity.',
                         identity_evidence='More than one installed copy has the same identity.')
        record = same_records[0]
        fields = getattr(wrapper, 'fields', {}) or {}
        if source == 'AU' and 55 not in fields:
            return build('already_linked', 'already_linked',
                         'Audio Unit identity already addresses the installed component; no path is stored.', record)
        if os.path.normcase(str(record['binary_path'])) == os.path.normcase(str(wrapper.path)):
            return build('already_linked', 'already_linked', 'Plugin identity and path already match.', record)
        reason = 'The plugin ID matches and the local path differs. Host validation is pending.'
        if source == 'VST3' and record['identity_evidence'].startswith('WaveShell'):
            saved_shell = re.split(r'[/\\]', str(wrapper.path))[-1]
            installed_shell = re.split(r'[/\\]', str(record['binary_path']))[-1]
            reason = (f'The class ID matches {installed_shell}, not the saved {saved_shell}. '
                      'Only the WaveShell path changes. Host validation is pending.')
        return build('relink', 'relink_available', reason, record, operation='relink_path')

    same_records = [record for record in records if record['exact']]
    cross_records = [record for record in records if not record['exact']]

    def preset_export_decision(requested_target):
        if (requested_target != 'VST3' or source != 'CLAP'
                or wrapper.identifier != 'com.FabFilter.preset-discovery.Saturn.2'):
            return None
        expected = str(UUID(saturn_preset.SATURN_CID.decode())).upper()
        if not any(isinstance(item, dict) and catalog_guid(item) == expected
                   for item in catalog.get('plugins', [])):
            return None
        if raw and all(candidate.get('binary_exists') is False for candidate in raw):
            return build('blocked', 'target_binary_missing',
                         'The matching target entries are marked as missing from their indexed paths.')
        return build('blocked', 'preset_export_available',
                     'The preset is exportable. A matching local VST3 is required for conversion.',
                     target_format='VST3', verification='none')

    if requested_format is not None:
        if requested_format not in ('VST3', 'VST2', 'CLAP', 'AU'):
            return build('blocked', 'requested_format_unavailable', f'Unsupported target format: {requested_format}.',
                         identity_evidence='The requested target format is not supported.')
        if requested_format == source:
            if same_records:
                return same_format_decision(same_records)
            reason = f'No verified installed {requested_format} copy of this plugin was found.'
            if not raw:
                return build('blocked', 'no_name_match', reason,
                             identity_evidence='No product-name candidate was found in the target catalog.')
            if all(candidate.get('binary_exists') is False for candidate in raw):
                return build('blocked', 'target_binary_missing',
                             'The matching target entries are marked as missing from their indexed paths.')
            return build('blocked', 'blocked_unverified_identity', reason,
                         identity_evidence='A structured wrapper and matching plugin ID are required to relink.')
        if requested_format not in allowed_conversion_targets(source):
            return build('blocked', 'requested_format_unavailable', f'{source} to {requested_format} is not offered.',
                         identity_evidence='No supported port exists from this source format to the requested format.')
        matches = [record for record in cross_records if record['format'] == requested_format]
        if not matches:
            fallback = preset_export_decision(requested_format)
            if fallback is not None:
                return fallback
            reason = f'No verified installed {requested_format} copy of this plugin was found.'
            return build('blocked', 'blocked_unverified_identity', reason,
                         identity_evidence='No verified cross-format candidate matches the requested format.')
        if len(matches) > 1:
            return build('blocked', 'ambiguous_target', f'Multiple installed {requested_format} candidates.',
                         identity_evidence='More than one installed candidate matches the requested format.')
        record = matches[0]
        status = 'state_test_required' if record['requires_readback'] else 'conversion_available'
        return build('convert', status, f'Use convert to transfer the source preset to {record["format"]}.', record)

    # Automatic policy: same-format exact identity first, then one verified other-format target.
    if same_records:
        return same_format_decision(same_records)
    convert_targets = allowed_conversion_targets(source)
    cross_records = [record for record in cross_records if record['format'] in convert_targets]
    if not cross_records:
        fallback = preset_export_decision('VST3')
        if fallback is not None:
            return fallback
        if not raw:
            return build('blocked', 'no_name_match', 'No matching class ID or product-name candidate was found.',
                         identity_evidence='No product-name candidate was found in the target catalog.')
        if all(candidate.get('binary_exists') is False for candidate in raw):
            return build('blocked', 'target_binary_missing',
                         'The matching target entries are marked as missing from their indexed paths.')
        if source not in ('CLAP', 'AU', 'VST3'):
            return build('blocked', 'blocked_unverified_identity',
                         f'{source} remains a same-format source only; conversion from this format is not offered.',
                         identity_evidence='No supported port exists from this source format.')
        return build('blocked', 'blocked_unverified_identity',
                     'A verified same-format identity or one verified installed target is required to change this instance.',
                     identity_evidence='Only product display-name matches exist; unique IDs were not verified.')
    if len(cross_records) > 1:
        formats = sorted({record['format'] for record in cross_records})
        reason = (f'Multiple installed {formats[0]} candidates.' if len(formats) == 1
                  else 'Multiple installed formats: ' + ', '.join(formats))
        return build('blocked', 'ambiguous_target', reason,
                     identity_evidence='More than one verified installed target exists; no automatic format preference is applied.')
    record = cross_records[0]
    status = 'state_test_required' if record['requires_readback'] else 'conversion_available'
    return build('convert', status, f'Auto-selected the only verified installed format: {record["format"]}.', record)


def format_option(wrapper, catalog):
    option, _ = _resolve_format_option(wrapper, catalog)
    return option


def _vst3_target_matches(wrapper, catalog):
    """All verified installed VST3 destinations for a CLAP or AU source, without loading native code."""
    if wrapper.version != 12 or wrapper.format not in ('CLAP', 'AU'):
        raise ValueError('Expected a supported version 12 CLAP or Audio Unit instance')
    data = preset_transfer.processor_data(wrapper)
    # AT81 state is versioned AU XML; reject it before any generic fallback.
    if wrapper.format == 'AU' and wrapper.identifier == 'aumf:AT81:VST ':
        preset_transfer.auto_tune_state(wrapper)
    embedded = preset_transfer.parse_vst3_preset(data) if preset_transfer.has_vst3_preset(data) else None
    mode, expected = 'installed_vst3', None
    if wrapper.format == 'CLAP' and wrapper.identifier == 'com.FabFilter.preset-discovery.Saturn.2':
        saturn_preset.vst3_wrapper_fields(wrapper, 'check.vst3')
        expected, mode = str(UUID(saturn_preset.SATURN_CID.decode())).upper(), 'saturn_2'
    elif wrapper.format == 'CLAP' and wrapper.identifier == 'com.FabFilter.Pro-Q.4':
        preset_transfer.pro_q_fields(wrapper, 'check.vst3')
        expected, mode = preset_transfer.PRO_Q_CID, 'pro_q_4'

    if expected:
        matches = []
        for item in catalog.get('plugins', []):
            if not isinstance(item, dict) or catalog_guid(item) != expected or not local_path(item):
                continue
            if item.get('vst3_identity_conflict') or (item.get('role') and item['role'] != wrapper.role):
                continue
            matches.append({'item': item, 'target': None, 'metadata': None, 'mode': mode, 'can_embed_auto_tune': False})
        return matches

    if set(wrapper.fields) - {1, 2, 30, 31, 32, 50, 51, 52, 53, 54, 55, 56, 57, 58}:
        raise ValueError('Unknown wrapper fields prevent conversion')
    source_name = wrapper.fields.get(54, b'').decode('utf-8', 'replace').strip()
    source_vendor = wrapper.fields.get(56, b'').decode('utf-8', 'replace').strip()
    if not source_name or 'shell' in normalized_name(source_name):
        raise ValueError('Missing or ambiguous source product name')
    if wrapper.format == 'CLAP' and normalized_name(source_vendor) in ('', 'unknown'):
        raise ValueError('CLAP conversion requires a verified source vendor')

    matches = []
    for item in catalog.get('plugins', []):
        if not isinstance(item, dict) or item.get('vst3_identity_conflict'):
            continue
        guid = catalog_guid(item)
        if not guid or item.get('role') != wrapper.role:
            continue
        if embedded and UUID(guid).hex.upper() != embedded['cid']:
            continue
        vendor = str(item.get('vendor', '')).strip()
        names = _catalog_names(item)
        product_match = any(_product_name_match(source_name, name, source_vendor or vendor) for name in names)
        if source_vendor and normalized_name(vendor) != normalized_name(source_vendor):
            continue
        fourcc_match = wrapper.format == 'AU' and _au_fourcc_matches(wrapper, guid)
        if wrapper.format == 'AU' and not fourcc_match and not embedded:
            if _au_identity_is_recognized(wrapper, guid) or normalized_name(source_vendor) in ('', 'unknown'):
                continue
        # An exact AU code or embedded class can also match a verified FL stub's product alias.
        if not (product_match or fourcc_match or embedded):
            continue
        path = local_path(item)
        if not path:
            continue
        metadata = _moduleinfo_identity(item, path, guid)
        if item.get('vst3_metadata_verified') and not metadata:
            continue
        target = _database_vst3_target(item, guid)
        if target is None and metadata:
            target = _metadata_vst3_target(metadata, path, guid)
        if target is None or target.role != wrapper.role:
            continue
        target_name = target.fields[54].decode('utf-8', 'replace').strip()
        target_vendor = target.fields.get(56, b'').decode('utf-8', 'replace').strip()
        if not product_match and not _product_name_match(source_name, target_name, target_vendor):
            continue
        if source_vendor and normalized_name(source_vendor) != normalized_name(target_vendor):
            continue
        if normalized_name(target_vendor) in ('', 'unknown'):
            continue
        can_embed = wrapper.format == 'AU' and guid == preset_transfer.AUTO_TUNE_CID
        if can_embed:
            preset_transfer.auto_tune_state(wrapper)
        matches.append({'item': item, 'target': target, 'metadata': metadata, 'mode': mode,
                        'can_embed_auto_tune': bool(can_embed)})
    return matches


def _resolve_format_option(wrapper, catalog):
    """Find one verified installed destination without loading native code."""
    matches = _vst3_target_matches(wrapper, catalog)
    if len(matches) != 1:
        adapter = (wrapper.format == 'CLAP' and wrapper.identifier in (
            'com.FabFilter.preset-discovery.Saturn.2', 'com.FabFilter.Pro-Q.4'))
        if matches:
            raise ValueError('Multiple matching VST3 installations')
        raise ValueError('No matching installed VST3 class' if adapter else 'No verified matching installed VST3 class')
    match = matches[0]
    item = match['item']
    option = {'mode': match['mode'], 'binary_path': item['binary_path'], 'cid': catalog_guid(item), 'format': 'VST3'}
    if match['mode'] == 'installed_vst3':
        option['identity_source'] = 'vst3_moduleinfo' if match['metadata'] else 'fl_database_stub'
    if match['can_embed_auto_tune']:
        preset_transfer.auto_tune_state(wrapper)
        option['can_embed_auto_tune'] = True
    return option, match['target']


def option_key(option):
    """Stable identity of a reviewed conversion option (ignores informational extras)."""
    if not isinstance(option, dict):
        return None
    binary = option.get('binary_path')
    if isinstance(binary, str) and binary:
        try:
            binary = os.path.normcase(os.path.realpath(binary))
        except (OSError, ValueError):
            binary = os.path.normcase(os.path.abspath(binary))
    return (str(option.get('mode') or ''), binary,
            str(option.get('format') or '').upper(),
            str(option.get('cid') or '').replace('-', '').upper())


def _reviewed_entry(reviewed, event_index):
    """Return (option, requested_format) for a reviewed entry (bare option or wrapped dict)."""
    if not isinstance(reviewed, dict):
        return None, None
    entry = reviewed.get(event_index)
    if isinstance(entry, dict) and isinstance(entry.get('option'), dict):
        requested = str(entry.get('target_format') or '').strip().upper() or None
        return entry['option'], requested
    if isinstance(entry, dict):
        return entry, None
    return None, None


def convert_instance(wrapper, option, catalog, allow_native, embed_auto_tune, *, target=None):
    path = option['binary_path']
    mode = option.get('mode')
    if mode == 'installed_vst3':
        embed = embed_auto_tune and option.get('can_embed_auto_tune')
        if not allow_native and not embed:
            raise ValueError('Requires permission to test the installed VST3 with --try-installed')
        if target is None:
            current, target = _resolve_format_option(wrapper, catalog)
            if option_key(current) != option_key(option) or not target:
                raise ValueError('The local VST3 identity changed')
        if embed:
            return preset_transfer.embed_auto_tune(wrapper, target, path)
        return preset_transfer.transfer(wrapper, target, path)
    if mode == 'installed_clap':
        if not allow_native:
            raise ValueError('Requires permission to test the installed CLAP with --try-installed')
        if not isinstance(target, dict):
            raise ValueError('The local CLAP identity changed')
        import clap_transfer
        return clap_transfer.transfer_vst3_to_clap(wrapper, target, path)
    if mode == 'installed_au':
        if not allow_native:
            raise ValueError('Requires permission to test the installed AU with --try-installed')
        if not isinstance(target, dict):
            raise ValueError('The local AU identity changed')
        import au_transfer
        return au_transfer.transfer_vst3_to_au(wrapper, target, path)
    if mode not in ('saturn_2', 'pro_q_4'):
        raise ValueError('Unsupported conversion mode')
    adapter = saturn_preset.vst3_wrapper_fields if mode == 'saturn_2' else preset_transfer.pro_q_fields
    fields = adapter(wrapper, path)
    comp, cont, count = vst3_preset._sections(fields[53])
    data = preset_transfer.processor_data(wrapper)
    if bytes(comp[:-12]) + bytes(cont[:-12]) != data:
        raise ValueError('Could not reconstruct the source preset from the VST3 state')
    return fields, {'verification': 'source_state_reconstructed', 'processor_sha256': sha256(data).hexdigest(),
                    'target_cid': option['cid'], 'parameter_count': count}


def filename_candidate(wrapper, catalog):
    """Offer a single loose binary for review. Never override known IDs or shared shells."""
    if wrapper.format not in ('VST3', 'CLAP') or wrapper.version != 12:
        return None
    name = re.split(r'[/\\]', wrapper.path)[-1].casefold()
    if not name or 'shell' in name or any(ord(c) < 32 for c in name):
        return None
    matching = []
    for candidate in catalog.get('plugins', []):
        if not isinstance(candidate, dict) or str(candidate.get('format')).upper() != wrapper.format:
            continue
        if catalog_id(candidate) == wrapper.identifier:
            return None
        path = local_path(candidate)
        if path and Path(path).name.casefold() == name:
            matching.append(candidate)
    if len(matching) != 1 or matching[0].get('plugin_id') or matching[0].get('source_metadata'):
        return None
    path = matching[0]['binary_path']
    return path if path != wrapper.path else None


def single_project(source):
    payloads = iter(project_payloads(source))
    first = next(payloads, None)
    if first is None or next(payloads, None) is not None:
        raise ValueError('Expected exactly one FLP')
    return first


def export_vst3(source, output, event_index=None, *, expected_flp=None):
    reject_output_aliases(output, [source])
    if output.suffix.casefold() != '.vstpreset':
        raise ValueError('Choose a new .vstpreset filename')
    _, data = single_project(source)
    if expected_flp and sha256(data).hexdigest() != expected_flp:
        raise ValueError('The project changed during review. Please start again.')
    matches = [w for w in flp.wrappers(parse_stream(parse_flp_container(data)))
               if w.format == 'VST3' and (event_index is None or w.event_index == event_index)]
    if len(matches) != 1 or 53 not in matches[0].fields:
        raise ValueError('Select one saved VST3 instance with --event-index')
    preset, receipt = vst3_preset.export_vst3(matches[0])
    with output.open('xb') as out:
        out.write(preset)
    if output.read_bytes() != preset:
        raise ValueError('Preset verification failed')
    return {**receipt, 'output': str(output), 'event_index': matches[0].event_index}


def export_saturn(source, template, output, event_index=None, *, expected_flp=None):
    reject_output_aliases(output, [source, template] if template else [source])
    suffix = output.suffix.casefold()
    if suffix not in {'.ffp', '.vstpreset'} or (suffix == '.ffp') != bool(template):
        raise ValueError('Use .vstpreset without a template, or .ffp with --template')
    _, data = single_project(source)
    if expected_flp and sha256(data).hexdigest() != expected_flp:
        raise ValueError('The project changed during review. Please start again.')
    stream = parse_stream(parse_flp_container(data))
    matches = [w for w in flp.wrappers(stream) if 53 in w.fields and w.identifier == 'com.FabFilter.preset-discovery.Saturn.2'
               and (event_index is None or event_index == w.event_index)]
    if len(matches) != 1:
        raise ValueError('Expected one Saturn 2 CLAP record. Select one with --event-index if necessary.')
    if template:
        preset, receipt = saturn_preset.export_parameters(matches[0], template.read_bytes())
    else:
        preset, receipt = saturn_preset.export_vst3(matches[0])
    with output.open('xb') as out:
        out.write(preset)
    if output.read_bytes() != preset:
        raise ValueError('Preset verification failed')
    return {**receipt, 'output': str(output), 'event_index': matches[0].event_index}


def checked_template(path, catalog):
    _, data = single_project(path)
    wrappers = list(flp.wrappers(parse_stream(parse_flp_container(data))))
    if len(wrappers) != 1 or wrappers[0].version != 12 or not wrappers[0].fields.get(53):
        raise ValueError('Choose an FST or project containing one saved external plugin with settings')
    wrapper = wrappers[0]
    destination = exact_target(wrapper, catalog)
    if not destination:
        raise ValueError('The replacement needs one matching installed plugin with a verified identity')
    return wrapper, destination


WRAPPER_HOST_FIELDS = {1, 2, 30, 31, 32}
WRAPPER_FORMAT_FIELDS = {
    'VST3': {50, 52, 53, 54, 55, 56},
    'VST2': {50, 51, 53, 54, 55, 56},
    'CLAP': {50, 53, 54, 55, 56, 58},
    'AU': {50, 51, 52, 53, 54, 55, 56},
}
WRAPPER_REQUIRED_FIELDS = {
    'VST3': {50, 52, 53, 54, 55, 56},
    'VST2': {50, 51, 53, 54, 55, 56},
    'CLAP': {50, 53, 54, 55, 56, 58},
    'AU': {50, 52, 53, 54},
}
WRAPPER_OPTIONAL_FIELDS = {'VST3': set(), 'VST2': set(), 'CLAP': set(), 'AU': {51, 55, 56}}
KNOWN_WRAPPER_FIELDS = WRAPPER_HOST_FIELDS | set().union(*WRAPPER_FORMAT_FIELDS.values())


def opaque_wrapper_fields(wrapper):
    """Unknown saved fields that a conversion must carry through unchanged."""
    return frozenset(key for key in (getattr(wrapper, 'fields', {}) or {}) if key not in KNOWN_WRAPPER_FIELDS)


def output_suffix(target_formats, *, relink=False, templates=False):
    """Return the copy-name suffix for the applied conversion target formats."""
    formats = sorted({str(value).upper() for value in (target_formats or ()) if value})
    if formats:
        return f' - {formats[0]}' if len(formats) == 1 else ' - converted'
    if templates:
        return ' - replacements'
    if relink:
        return ' - relinked'
    return ''


def display_name(wrapper):
    """User-facing product name for a saved wrapper."""
    try:
        product = flp.waves_product(wrapper)
        if product:
            return product['name']
    except (AttributeError, KeyError, ValueError):
        pass
    if wrapper.format == 'AU':
        return wrapper.fields[54].decode('utf-8', 'replace')
    return re.split(r'[/\\]', wrapper.path)[-1].rsplit('.', 1)[0]


def receipt_missing(instances):
    """Group non-changed instances into missing (not installed anywhere) and not_converted."""
    groups = {}
    for instance in instances or []:
        if not isinstance(instance, dict):
            continue
        outcome = instance.get('outcome')
        if outcome in ('changed', 'already_linked'):
            continue
        installed = list(instance.get('installed_formats') or [])
        if outcome == 'unresolved':
            category = 'missing' if not installed else 'not_converted'
        else:
            category = 'not_converted'
        key = (str(instance.get('source_plugin') or 'Unknown plugin'), str(instance.get('source_format') or ''), category)
        group = groups.setdefault(key, {
            'name': key[0], 'source_format': key[1], 'category': category,
            'reason': str(instance.get('reason') or ''), 'count': 0, 'formats': [],
            'event_indices': [], 'source_paths': [],
        })
        group['count'] += 1
        group['reason'] = group['reason'] or str(instance.get('reason') or '')
        group['formats'] = sorted(set(group['formats']) | set(installed))
        index = instance.get('event_index')
        if isinstance(index, int) and index not in group['event_indices']:
            group['event_indices'].append(index)
        path = instance.get('source_path')
        if path and path not in group['source_paths']:
            group['source_paths'].append(path)
    ordered = sorted(groups.values(), key=lambda item: (0 if item['category'] == 'missing' else 1,
                                                       -item['count'], str(item['name']).casefold(),
                                                       item['source_format']))
    count = sum(item['count'] for item in ordered if item['category'] == 'missing')
    return ordered, count


def _available_copy_path(source: Path, suffix: str) -> Path:
    first = source.with_name(source.stem + suffix + source.suffix)
    result = first
    number = 1
    while result.exists() or result.is_symlink():
        number += 1
        result = first.with_name(f'{first.stem} ({number}){source.suffix}')
    return result


def _validate_replacement(record, fields, *, format, identifier, role, path=None, template=False, opaque=frozenset()):
    if record.version != 12 or record.fields != fields:
        raise ValueError('Failed to verify the replacement wrapper')
    if record.format != format or record.identifier != identifier or record.role != role:
        raise ValueError('The replacement wrapper no longer matches the reviewed target')
    required = WRAPPER_REQUIRED_FIELDS.get(format)
    if required is None:
        raise ValueError('Unsupported wrapper format')
    optional = WRAPPER_OPTIONAL_FIELDS.get(format, set())
    present = set(record.fields)
    if not required <= present:
        missing = ', '.join(str(key) for key in sorted(required - present))
        raise ValueError(f'The replacement wrapper is missing required fields: {missing}')
    if present - required - optional - WRAPPER_HOST_FIELDS - set(opaque):
        raise ValueError('Unknown wrapper fields prevent safe replacement')
    if record.fields[50][4:] != bytes(12):
        raise ValueError('Unexpected wrapper flags in the replacement')
    if format == 'AU':
        if 51 in record.fields and record.fields[51] != bytes(4):
            raise ValueError('Unexpected Audio Unit wrapper flags')
        flp.au_state(record.fields[53])
    elif format == 'CLAP':
        if not record.fields[53].startswith(bytes(4)):
            raise ValueError('Unsupported FL CLAP state header')
    elif format == 'VST3':
        vst3_preset._sections(record.fields[53])
    elif format == 'VST2':
        if not record.fields.get(53) and not template:
            raise ValueError('Missing VST2 saved state')
    if path is not None and os.path.normcase(record.path) != os.path.normcase(path):
        raise ValueError('The replacement path no longer matches the reviewed target')


def relink_project(source: Path, targets: Path | dict, output: Path | None, *, expected_flp=None,
                   convert_saturn=False, templates=None, confirmed_paths=None, template_hashes=None,
                   convert=False, try_installed=False, reviewed=None, embed_auto_tune=False,
                   repair_paths=True, repair_only_with_conversion=False, relink_events=None,
                   target_format='auto', output_auto=False):
    from package_copy import write_project_copy

    templates = templates or {}
    confirmed_paths = confirmed_paths or {}
    if confirmed_paths.keys() & templates.keys():
        raise ValueError('Choose either a path or a replacement per instance')
    if output is None and not output_auto:
        raise ValueError('Choose an output path for the new copy.')
    protected = [source, *templates.values()]
    if isinstance(targets, dict):
        catalog = targets
    else:
        if try_installed:
            raise ValueError('Use a fresh local scan for installed plugin testing. Omit --targets.')
        protected.append(targets)
        catalog = json.loads(targets.read_text(encoding='utf-8-sig'))
    if output is not None:
        reject_output_aliases(output, protected)
    if not isinstance(catalog, dict) or not isinstance(catalog.get('plugins'), list):
        raise ValueError('Expected a catalog with a plugins array')
    requested_default = ('auto' if str(target_format or 'auto').casefold() in ('', 'auto')
                         else str(target_format).upper())
    entry, data = single_project(source)
    if expected_flp and sha256(data).hexdigest() != expected_flp:
        raise ValueError('The project changed during review. Please start again.')
    chunks = parse_flp_container(data)
    stream = parse_stream(chunks)
    changes = {}
    edits = []
    replacements = {}
    expectations = {}
    instances = []
    converted_formats = set()
    relink_applied = False
    saturn_count = 0
    format_changes = 0
    skipped = []
    for wrapper in flp.wrappers(stream):
        name = display_name(wrapper)
        reference = PluginReference(entry, wrapper.offset, wrapper.path, name, wrapper.format,
                                    platform_for_path(wrapper.path))
        decision = resolve_action(wrapper, catalog, requested=requested_default, reference=reference)
        instance = {
            'event_index': wrapper.event_index,
            'project_entry': entry,
            'source_plugin': name,
            'source_format': wrapper.format,
            'source_path': wrapper.path,
            'outcome': 'unresolved',
            'operation': decision.operation,
            'reason': decision.reason,
            'target_format': decision.target_format,
            'installed_formats': list(decision.installed_formats),
            'installed_candidates': [dict(item) for item in decision.installed_candidates],
            'saved_version_hint': decision.saved_version_hint,
            'installed_version': decision.installed_version,
            'version_diff': decision.version_diff,
            'version_source': decision.version_source,
        }
        instances.append(instance)
        wrapper_name = wrapper.fields[54].decode('utf-8', 'replace')
        if wrapper.event_index in templates:
            if wrapper.version != 12:
                raise ValueError('A database stub cannot be used as a project instance')
            donor, destination = checked_template(templates[wrapper.event_index], catalog)
            if template_hashes is not None and template_hashes.get(wrapper.event_index) != sha256(donor.event.payload).hexdigest():
                raise ValueError('The replacement changed during review. Please start again.')
            if donor.role != wrapper.role:
                raise ValueError('Cannot replace an effect with an instrument or vice versa')
            # Keep the receiving slot's host fields and transplant the known plugin fields.
            plugin_keys = {50, 51, 52, 53, 54, 55, 56, 58}
            if (wrapper.fields.keys() | donor.fields.keys()) - plugin_keys - {1, 2, 30, 31, 32}:
                raise ValueError('Unknown wrapper fields prevent safe replacement')
            fields = {k: v for k, v in wrapper.fields.items() if k not in plugin_keys}
            fields.update((k, v) for k, v in donor.fields.items() if k in plugin_keys)
            fields[55] = destination.encode('utf-8')
            replacements[wrapper.event_index] = fields
            expectations[wrapper.event_index] = {'format': donor.format, 'identifier': donor.identifier,
                                                 'role': donor.role, 'path': destination, 'template': True,
                                                 'opaque': opaque_wrapper_fields(wrapper)}
            format_changes += int(wrapper.format != donor.format)
            if donor.format != wrapper.format:
                converted_formats.add(donor.format)
            edits.append({'event_index': wrapper.event_index, 'from': wrapper.path, 'to': destination,
                          'operation': 'replace_with_template', 'original_settings_transferred': False,
                          'replacement_state_sha256': sha256(fields[53]).hexdigest(),
                          'target_format': donor.format,
                          'automation': 'Review every link to the replaced instance in FL Studio.'})
            instance.update(outcome='changed', operation='replace_with_template', target_format=donor.format,
                            reason='Replaced with the chosen donor settings.',
                            before={'path': wrapper.path, 'format': wrapper.format},
                            after={'path': destination, 'format': donor.format, 'plugin_id': donor.identifier})
            continue
        if convert and wrapper.event_index not in confirmed_paths:
            if reviewed is None or wrapper.event_index in reviewed:
                entry_option, entry_format = ((None, None) if reviewed is None
                                              else _reviewed_entry(reviewed, wrapper.event_index))
                requested = entry_format or requested_default
                chosen = resolve_action(wrapper, catalog, requested=requested, reference=reference)
                if reviewed is not None and (entry_option is None or chosen.action != 'convert'
                                             or option_key(chosen.option) != option_key(entry_option)):
                    failure = 'Conversion was not selected or the destination changed'
                    skipped.append({'event_index': wrapper.event_index, 'reason': failure,
                                    'name': wrapper_name, 'format': wrapper.format})
                    instance.update(outcome='skipped', reason=failure)
                    continue
                if chosen.action == 'convert':
                    try:
                        fields, proof = convert_instance(wrapper, chosen.option, catalog, try_installed,
                                                         embed_auto_tune, target=chosen.target)
                    except (ValueError, OSError) as error:
                        skipped.append({'event_index': wrapper.event_index, 'reason': str(error),
                                        'name': wrapper_name, 'format': wrapper.format})
                        instance.update(outcome='skipped', reason=str(error))
                        continue
                    replacements[wrapper.event_index] = fields
                    target_format_value = str(chosen.option['format']).upper()
                    expectations[wrapper.event_index] = {
                        'format': target_format_value,
                        'identifier': chosen.target_identity['value'] if chosen.target_identity else None,
                        'role': wrapper.role,
                        'path': chosen.option['binary_path'] if target_format_value != 'AU' else None,
                        'template': False,
                        'opaque': opaque_wrapper_fields(wrapper),
                    }
                    format_changes += 1
                    converted_formats.add(target_format_value)
                    sidecar = _decision_sidecar(chosen)
                    sidecar['auto'] = requested_default == 'auto' and entry_format is None
                    edits.append({'event_index': wrapper.event_index, 'from': wrapper.path,
                                  'to': chosen.option['binary_path'],
                                  'operation': chosen.operation or f'{wrapper.format.lower()}_to_{target_format_value.lower()}',
                                  'original_settings_transferred': proof['verification'] != 'embedded_only',
                                  'automation': 'unchanged, mapping unverified', **proof,
                                  'target_format': target_format_value,
                                  'target_identity': chosen.target_identity,
                                  'decision': sidecar})
                    instance.update(outcome='changed', operation=chosen.operation,
                                    target_format=target_format_value, reason=chosen.reason,
                                    before={'path': wrapper.path, 'format': wrapper.format,
                                            'state_sha256': wrapper.metadata()['state_field_sha256']},
                                    after={'path': chosen.option['binary_path'], 'format': target_format_value,
                                           'plugin_id': chosen.target_identity['value'] if chosen.target_identity else None})
                    continue
                if reviewed is None:
                    if decision.action == 'blocked' and wrapper.version == 12 and wrapper.format in ('CLAP', 'AU'):
                        skipped.append({'event_index': wrapper.event_index, 'reason': decision.reason,
                                        'name': wrapper_name, 'format': wrapper.format})
                    pass  # Not a conversion: fall through to the path repair branch.
        if convert_saturn and wrapper.version == 12 and wrapper.identifier == 'com.FabFilter.preset-discovery.Saturn.2':
            _, info = saturn_preset.export_vst3(wrapper)
            saturn_reference = PluginReference(entry, wrapper.offset, wrapper.path, '', 'CLAP', platform_for_path(wrapper.path))
            matches = [c for c in target_candidates(saturn_reference, catalog, wrapper, info) if c['format'].upper() == 'VST3']
            if len(matches) != 1 or matches[0]['identity_match'] != 'mapped_preset_class':
                raise ValueError('Saturn conversion requires one matching VST3 class in the catalog')
            destination = local_path(matches[0])
            if not destination:
                raise ValueError('The matching Saturn 2 VST3 is unavailable on this computer')
            replacements[wrapper.event_index] = saturn_preset.vst3_wrapper_fields(wrapper, destination)
            expectations[wrapper.event_index] = {'format': 'VST3', 'identifier': str(UUID(info['vst3_cid'])).upper(),
                                                 'role': wrapper.role, 'path': destination, 'template': False,
                                                 'opaque': opaque_wrapper_fields(wrapper)}
            saturn_count += 1
            format_changes += 1
            converted_formats.add('VST3')
            edits.append({'event_index': wrapper.event_index, 'from': wrapper.path, 'to': destination,
                          'operation': 'experimental_saturn_clap_to_vst3', 'parameter_sha256': info['parameter_sha256'],
                          'target_cid': info['vst3_cid'], 'target_format': 'VST3',
                          'automation': 'unchanged, mapping unverified'})
            instance.update(outcome='changed', operation='experimental_saturn_clap_to_vst3', target_format='VST3',
                            reason='Experimental Saturn 2 CLAP to VST3 conversion.',
                            before={'path': wrapper.path, 'format': wrapper.format},
                            after={'path': destination, 'format': 'VST3', 'plugin_id': info['vst3_cid']})
            continue
        if wrapper.event_index in replacements:
            continue
        if not repair_paths:
            if decision.action == 'already_linked':
                instance.update(outcome='already_linked')
            elif decision.action == 'relink':
                instance.update(outcome='skipped', reason='Path repair was not requested.')
            continue
        if relink_events is not None and wrapper.event_index not in relink_events:
            if decision.action == 'already_linked':
                instance.update(outcome='already_linked')
            elif decision.action == 'relink':
                instance.update(outcome='skipped', reason='Path repair was not selected.')
            continue
        if wrapper.event_index in confirmed_paths:
            destination = filename_candidate(wrapper, catalog)
            if not destination or destination != confirmed_paths[wrapper.event_index]:
                raise ValueError('The reviewed filename match is no longer unique or available')
        elif decision.action == 'relink':
            destination = decision.installed_candidates[0]['binary_path'] if decision.installed_candidates else None
        else:
            destination = None
        if destination and destination != wrapper.path:
            changes[wrapper.event_index] = destination
            relink_applied = True
            edits.append({'event_index': wrapper.event_index, 'from': wrapper.path, 'to': destination,
                          'plugin_id': wrapper.identifier, 'format': wrapper.format,
                          'identity_verified': wrapper.event_index not in confirmed_paths,
                          'target_format': wrapper.format, 'operation': 'relink_path',
                          'decision': _decision_sidecar(decision),
                          'state_sha256': wrapper.metadata()['state_field_sha256']})
            instance.update(outcome='changed', operation='relink_path', target_format=wrapper.format,
                            reason=(decision.reason if decision.action == 'relink' else 'Reviewed filename match.'),
                            before={'path': wrapper.path}, after={'path': destination})
        elif decision.action == 'already_linked':
            instance.update(outcome='already_linked')
        elif decision.action == 'relink':
            instance.update(outcome='skipped', reason='The installed path is already selected.')
        elif decision.action == 'convert':
            instance.update(outcome='skipped', reason='Conversion was not requested.')
        else:
            instance.update(outcome='unresolved', reason=decision.reason)
    if confirmed_paths.keys() - changes.keys():
        raise ValueError('Unrecognized or conflicting path selection')
    if templates.keys() - replacements.keys():
        raise ValueError('Replacement event is not a recognized plugin instance')
    if convert_saturn and not saturn_count:
        raise ValueError('No supported Saturn 2 CLAP instance to convert')
    missing_groups, missing_count = receipt_missing(instances)
    if not changes and not replacements:
        if convert:
            return {'operation': 'convert', 'changes': [], 'skipped': skipped, 'format_changes': 0, 'copy': None,
                    'host_validation': 'not_run', 'instances': instances, 'missing': missing_groups,
                    'missing_count': missing_count, 'output': None, 'suffix': ''}
        raise ValueError('No new paths with unique matching plugin IDs and locally present targets')
    suffix = output_suffix(converted_formats, relink=relink_applied, templates=bool(templates))
    if output is None:
        output = _available_copy_path(source, suffix)
        reject_output_aliases(output, protected)
    chunk = next(c for c in chunks if c.tag == 'FLdt')
    body = flp.render_stream(stream, changes)
    if replacements:
        before = list(flp.events(body))
        payloads = {i: struct.pack('<I', 12) + b''.join(struct.pack('<IQ', key, len(value)) + value
                    for key, value in sorted(fields.items())) for i, fields in replacements.items()}
        body = b''.join(event.render(payloads.get(i)) for i, event in enumerate(before))
        after = list(flp.events(body))
        if len(before) != len(after):
            raise ValueError('Replacement changed the event count')
        for i, event in enumerate(after):
            if i in replacements:
                if event.tag != 213:
                    raise ValueError('Replacement changed the wrapper event tag')
                record = flp.parse_wrapper(after, i)
                expectation = expectations.get(i)
                if expectation is None:
                    raise ValueError('Failed to verify the replacement wrapper')
                _validate_replacement(record, replacements[i], **expectation)
            elif event.render() != before[i].render():
                raise ValueError('Replacement changed an unrelated event')
    start = chunk.payload_offset
    result = data[:start-4] + struct.pack('<I', len(body)) + body + data[start+len(chunk.payload):]
    parse_stream(parse_flp_container(result))
    receipt = write_project_copy(source, output, result, expected_source_sha256=sha256(data).hexdigest())
    operation = 'experimental_saturn_conversion' if saturn_count else 'plugin_path_relink'
    return {'operation': 'convert' if convert else 'template_replacement' if templates else operation,
            'skipped': skipped,
            'changes': edits, 'host_validation': 'not_run', 'format_changes': format_changes, 'copy': receipt,
            'instances': instances, 'missing': missing_groups, 'missing_count': missing_count,
            'output': str(output), 'suffix': suffix}


def _waves_missing_reason(reference: dict) -> str | None:
    info = reference.get('waves_shell')
    if not isinstance(info, dict) or not info.get('shell'):
        return None
    name = str(reference.get('plugin_name') or 'This Waves product')
    products = []
    seen = set()
    for product in info.get('products') or []:
        base = re.sub(r'\s+(?:Mono|Stereo)$', '', str(product)).strip()
        if base and base.casefold() not in seen:
            seen.add(base.casefold())
            products.append(base)
    listing = ', '.join(products)
    if listing:
        return (f"{info['shell']} is installed and lists {listing}. "
                f"{name} is not among them; install or license it in Waves Central.")
    return f"{info['shell']} is installed but does not list {name}."


def plan_readiness_gates(
    name_matches: list[dict[str, object]],
    format_matches: list[dict[str, object]],
    target_format: str | None,
) -> dict[str, dict[str, str]]:
    if len(format_matches) == 1 and format_matches[0].get('identity_match') in (*EXACT.values(), WAVES_REPAIR_IDENTITY):
        identity_status = format_matches[0]['identity_match']
        identity_evidence = 'Wrapper and catalog identities match within the same plugin format.'
    elif len(format_matches) == 1 and format_matches[0].get('identity_match') == 'mapped_preset_class':
        identity_status = 'mapped_preset_class'
        identity_evidence = 'The saved preset identifies the destination VST3 class.'
    elif not name_matches:
        identity_status = "unresolved"
        identity_evidence = "No product-name candidate was found in the target catalog."
    elif len(name_matches) > 1:
        identity_status = "ambiguous"
        identity_evidence = "Multiple product-name candidates need manual identity review."
    else:
        identity_status = "manual_review_required"
        identity_evidence = "Only a product display-name match exists; source and target unique IDs were not compared."

    if not name_matches:
        format_status = "not_assessed"
    elif target_format is None:
        format_status = "not_selected"
    elif not format_matches:
        format_status = "unavailable"
    else:
        format_status = "candidate_found"

    if not name_matches:
        binary_status = "no_candidate"
    elif target_format is not None and not format_matches:
        binary_status = "requested_format_unavailable"
    elif not format_matches:
        binary_status = "unknown"
    else:
        existence = [candidate.get("binary_exists") for candidate in format_matches]
        if any(value is True for value in existence):
            binary_status = "present"
        elif existence and all(value is False for value in existence):
            binary_status = "missing"
        else:
            binary_status = "unknown"

    if not format_matches:
        state_status = "not_assessed"
        state_evidence = "No target candidate in the requested format is available for assessment."
    elif target_format is None:
        state_status = "target_format_not_selected"
        state_evidence = "Choose a destination format before assessing state translation."
    elif identity_status == 'mapped_preset_class':
        state_status = 'preset_only'
        state_evidence = 'The source state supports standalone preset export.'
    elif any(candidate.get("format_change") for candidate in format_matches):
        state_status = "translator_unavailable"
        state_evidence = "The saved state has no verified conversion to this target."
    else:
        state_status = "unverified"
        state_evidence = "The target has not loaded and validated the saved state."

    return {
        "plugin_identity": {"status": identity_status, "evidence": identity_evidence},
        "requested_format": {
            "status": format_status,
            "evidence": "Format candidates come from the supplied target catalog; host support is not inferred.",
        },
        "target_binary": {
            "status": binary_status,
            "evidence": "Filesystem presence is taken only from the target catalog record.",
        },
        "state_translation": {"status": state_status, "evidence": state_evidence},
        "project_writer": {
            "status": "unavailable",
            "evidence": "A path relink requires an exact identity and a recognized wrapper.",
        },
        "host_validation": {
            "status": "not_run",
            "evidence": "This plan cannot check the loaded state or playback in FL Studio.",
        },
    }


def _legacy_conversion_plan(report: dict[str, object], target_format: str | None = None) -> dict[str, object]:
    jobs = []
    projects = report.get("projects", [])
    if not isinstance(projects, list):
        projects = []

    for project in projects:
        if not isinstance(project, dict):
            continue
        references = project.get("references", [])
        if not isinstance(references, list):
            continue
        for reference in references:
            if not isinstance(reference, dict):
                continue
            candidates = reference.get("target_candidates", [])
            if not isinstance(candidates, list):
                candidates = []
            name_matches = [candidate for candidate in candidates if isinstance(candidate, dict)]
            selected = target_format
            format_matches = [
                candidate
                for candidate in name_matches
                if selected is None or str(candidate.get("format", "")).casefold() == selected.casefold()
            ]
            if target_format and target_format.casefold() == 'auto':
                # Keep a verified same-format installation when one exists; otherwise
                # CLAP and Audio Unit instances can move only to VST3.
                source_format = str(reference.get('format') or 'VST3')
                selected = source_format
                format_matches = [candidate for candidate in name_matches
                                  if str(candidate.get('format', '')).casefold() == source_format.casefold()]
                if not format_matches and source_format.casefold() in ('clap', 'au'):
                    selected = 'VST3'
                    format_matches = [candidate for candidate in name_matches
                                      if str(candidate.get('format', '')).casefold() == 'vst3']

            gates = plan_readiness_gates(name_matches, format_matches, selected)
            exact = gates['plugin_identity']['status'] in EXACT.values()
            wrapper = reference.get('wrapper') or {}
            preset = wrapper.get('preset_export') if isinstance(wrapper, dict) else None
            if not name_matches:
                status = "no_name_match"
                reason = "No matching class ID or product-name candidate was found."
                waves_reason = _waves_missing_reason(reference)
                if waves_reason:
                    reason = waves_reason
            elif target_format is None:
                status = "target_format_not_selected"
                reason = "Name candidates exist, but no destination format was requested."
            elif not format_matches:
                status = "requested_format_unavailable"
                reason = "Name candidates exist, but none use the requested target format."
            elif len(format_matches) > 1:
                status = 'ambiguous_target'
                reason = 'Multiple destination entries match the requested format.'
            elif all(candidate.get("binary_exists") is False for candidate in format_matches):
                status = "target_binary_missing"
                reason = "The matching target entries are marked as missing from their indexed paths."
            elif gates['target_binary']['status'] == 'unknown':
                status = 'target_binary_unknown'
                reason = 'The catalog does not confirm target presence.'
            elif exact and reference.get('wrapper'):
                destination = local_path(format_matches[0])
                gates['project_writer'] = {'status': 'path_only', 'evidence': 'Only the saved binary path changes.'}
                if not destination:
                    status = 'target_not_local'
                    reason = 'The catalog path could not be confirmed on this computer.'
                elif destination == reference.get('path'):
                    status = 'already_linked'
                    reason = 'Plugin identity and path already match.'
                else:
                    status = 'relink_available'
                    reason = 'The plugin ID matches and the local path differs. Host validation is pending.'
                    waves = reference.get('waves_shell')
                    saved_shell = re.split(r'[/\\]', str(reference.get('path') or ''))[-1]
                    if isinstance(waves, dict) and waves.get('shell') and saved_shell != waves['shell']:
                        reason = (f"The class ID matches {waves['shell']}, not the saved {saved_shell}. "
                                  'Only the WaveShell path changes. Host validation is pending.')
            elif (preset and selected.casefold() == 'vst3'
                  and catalog_guid(format_matches[0]) == str(UUID(preset['vst3_cid'])).upper()):
                status = 'preset_export_available'
                reason = 'The preset is exportable. A matching local VST3 is required for conversion.'
                gates['state_translation'] = {'status': 'preset_only', 'evidence': reason}
                gates['plugin_identity'] = {'status': 'mapped_preset_class', 'evidence': preset['vst3_cid']}
            elif any(candidate.get("format_change") for candidate in format_matches):
                status = "blocked_unknown_state"
                reason = "A format translator and validated plugin state mapping are not available."
            else:
                status = "blocked_unverified_identity"
                reason = 'A structured wrapper and matching plugin ID are required to relink.'

            option = wrapper.get('conversion') if isinstance(wrapper, dict) else None
            if option and target_format and target_format.casefold() in ('auto', 'vst3'):
                selected = 'VST3'
                requires_test = option['mode'] == 'installed_vst3'
                status = 'state_test_required' if requires_test else 'conversion_available'
                reason = ('Use convert --try-installed to test the saved preset with this VST3.' if requires_test
                          else 'Use convert to transfer the source preset to VST3.')
                gates['state_translation'] = {'status': status, 'evidence': reason}
                gates['project_writer'] = {'status': 'opt_in', 'evidence': reason}
                gates['plugin_identity'] = {'status': 'candidate' if requires_test else 'mapped_class',
                                            'evidence': option['cid']}
                gates['requested_format'] = {'status': 'candidate_found', 'evidence': 'Installed VST3 class'}
                gates['target_binary'] = {'status': 'present', 'evidence': option['binary_path']}
                format_matches = [option]
            if len(projects) != 1 and status in {'relink_available', 'preset_export_available', 'conversion_available', 'state_test_required'}:
                status = 'multiple_projects'
                reason = 'Select one standalone FLP or a ZIP containing exactly one FLP before writing.'
                gates['project_writer'] = {'status': 'unavailable', 'evidence': reason}

            jobs.append(
                {
                    "project_entry": project.get("entry"),
                    "source_offset": reference.get("offset"),
                    "source_path": reference.get("path"),
                    "source_plugin": reference.get("plugin_name"),
                    "wrapper": reference.get('wrapper'),
                    "source_format": reference.get("format"),
                    "target_format_requested": selected,
                    "status": status,
                    "reason": reason,
                    "target_candidates": format_matches,
                    "requires_manual_identity_review": bool(name_matches) and gates['plugin_identity']['status']
                    not in (*EXACT.values(), 'mapped_preset_class', 'mapped_class'),
                    "readiness_gates": gates,
                    "conversion_ready": False,
                }
            )

    plan = {
        "plan_version": 1,
        "input": report.get("input"),
        "target_format": target_format,
        "mode": "dry-run",
        "job_basis": "one job per readable path reference; not distinct plugin instances",
        "project_modified": False,
        "conversion_ready": False,
        "job_count": len(jobs),
        'status_counts': dict(Counter(job['status'] for job in jobs)),
        "jobs": jobs,
        "limitations": [
            "Display names alone do not establish identity. VST3 paths require a matching class ID.",
            "No FLP fields or plugin state are rewritten by this plan command.",
            "Project-level host validation is pending. A separate preset export does not update automation or replace a wrapper.",
            "Readable path references may repeat or represent wrapper plugins, so job count is not a guaranteed unique instance count.",
        ],
    }
    archive = report.get("archive")
    if isinstance(archive, dict):
        plan["archive"] = archive
    return plan


def _enrich_legacy_job(job, reference):
    """Add the plan v2 flat fields to a job produced by the v1 compatibility path."""
    wrapper = reference.get('wrapper') if isinstance(reference.get('wrapper'), dict) else {}
    candidates = reference.get('target_candidates', [])
    if not isinstance(candidates, list):
        candidates = []
    name_matches = [candidate for candidate in candidates if isinstance(candidate, dict)]
    status = str(job.get('status') or '')
    action = ('convert' if status in ('conversion_available', 'state_test_required')
              else 'relink' if status == 'relink_available'
              else 'already_linked' if status == 'already_linked' else 'blocked')
    option = wrapper.get('conversion') if isinstance(wrapper.get('conversion'), dict) else None
    if action == 'convert':
        if option is None:
            format_matches = job.get('target_candidates') or []
            option = format_matches[0] if format_matches and isinstance(format_matches[0], dict) else None
        job['target_candidates'] = [option] if option is not None else []
    source_format = str(reference.get('format') or '').upper()
    if option is not None:
        target_format = str(option.get('format') or 'VST3').upper()
    elif action in ('relink', 'already_linked'):
        target_format = source_format or None
    else:
        target_format = None
    installed_formats = sorted({str(c.get('format', '')).upper() for c in name_matches
                                if c.get('binary_exists') is True and c.get('format')})
    installed_candidates = [{'format': str(c.get('format', '')).upper(), 'binary_path': c.get('binary_path'),
                             'plugin_id': c.get('plugin_id')}
                            for c in name_matches if c.get('binary_exists') is True and c.get('format')]
    requires_readback = bool(action == 'convert' and option and option.get('mode') == 'installed_vst3')
    verification = ('installed_plugin_readback' if requires_readback else
                    'offline_preset_adapter' if action == 'convert' else
                    'path_only' if action in ('relink', 'already_linked') else 'none')
    operation = (f'{source_format.lower()}_to_{target_format.lower()}' if action == 'convert' and target_format
                 else 'relink_path' if action == 'relink' else None)
    missing = (not installed_formats) and status not in ('multiple_projects', 'target_format_not_selected')
    identity = None
    if wrapper.get('plugin_id') and source_format in IDENTITY_KINDS:
        identity = {'kind': IDENTITY_KINDS[source_format], 'value': wrapper['plugin_id']}
    saved = _basename_version(reference.get('path'))
    job.update({
        'action': action,
        'target_format': target_format,
        'target_identity': identity,
        'operation': operation,
        'verification': verification,
        'requires_readback': requires_readback,
        'missing': missing,
        'installed_formats': installed_formats,
        'installed_candidates': installed_candidates,
        'saved_version_hint': saved,
        'installed_version': None,
        'version_diff': None,
        'version_source': {'saved': saved, 'installed': None},
    })
    identity_status = (job.get('readiness_gates') or {}).get('plugin_identity', {}).get('status')
    job['requires_manual_identity_review'] = bool(name_matches) and identity_status not in (
        *EXACT.values(), 'mapped_preset_class', 'mapped_class', WAVES_REPAIR_IDENTITY)
    return job


def _job_from_decision(project_entry, reference, decision, target_format, project_count):
    """Build one plan v2 job from a resolver decision stored in the report sidecar."""
    wrapper = reference.get('wrapper') if isinstance(reference.get('wrapper'), dict) else {}
    candidates = reference.get('target_candidates', [])
    if not isinstance(candidates, list):
        candidates = []
    name_matches = [candidate for candidate in candidates if isinstance(candidate, dict)]
    action = str(decision.get('action') or 'blocked')
    status = str(decision.get('status') or 'blocked_unverified_identity')
    reason = str(decision.get('reason') or '')
    option = decision.get('option') if isinstance(decision.get('option'), dict) else None
    target_format_value = decision.get('target_format')
    installed_formats = list(decision.get('installed_formats') or [])
    installed_candidates = [dict(item) for item in (decision.get('installed_candidates') or []) if isinstance(item, dict)]
    requested = (None if target_format is None or str(target_format).casefold() in ('', 'auto')
                 else str(target_format).upper())
    source_format = str(reference.get('format') or '').upper()
    selected = target_format_value or requested or (source_format or None)
    if action == 'convert' and option:
        job_candidates = [option]
        format_matches = [option]
    elif action in ('relink', 'already_linked'):
        job_candidates = [c for c in name_matches
                          if str(c.get('format', '')).upper() == str(target_format_value or '').upper()
                          and c.get('identity_match') in (*EXACT.values(), WAVES_REPAIR_IDENTITY)]
        if not job_candidates and installed_candidates:
            job_candidates = [{'format': item['format'], 'binary_path': item['binary_path'],
                               'plugin_id': item.get('plugin_id'), 'format_change': False, 'binary_exists': True}
                              for item in installed_candidates]
        format_matches = job_candidates
    else:
        format_matches = [c for c in name_matches
                          if requested is None or str(c.get('format', '')).upper() == requested]
        job_candidates = format_matches
    gates = plan_readiness_gates(name_matches, format_matches, target_format_value or selected)
    identity_evidence = str(decision.get('identity_evidence') or '')
    if action == 'convert':
        gates['plugin_identity'] = {'status': 'candidate', 'evidence': identity_evidence}
        gates['requested_format'] = {'status': 'candidate_found', 'evidence': f'Verified installed {target_format_value} target.'}
        gates['target_binary'] = {'status': 'present', 'evidence': option.get('binary_path') if option else None}
        gates['state_translation'] = {'status': status, 'evidence': reason}
        gates['project_writer'] = {'status': 'opt_in', 'evidence': reason}
    elif action in ('relink', 'already_linked'):
        waves = any(c.get('identity_match') == WAVES_REPAIR_IDENTITY for c in job_candidates)
        identity_status = (WAVES_REPAIR_IDENTITY if waves
                           else EXACT.get(str(target_format_value or '').upper(),
                                          'exact_' + str(target_format_value or '').lower()))
        gates['plugin_identity'] = {'status': identity_status, 'evidence': identity_evidence}
        gates['requested_format'] = {'status': 'candidate_found', 'evidence': 'Same-format identity match.'}
        if installed_candidates:
            gates['target_binary'] = {'status': 'present', 'evidence': installed_candidates[0].get('binary_path')}
        gates['state_translation'] = {'status': 'not_assessed', 'evidence': 'Path-only work leaves saved state unchanged.'}
        gates['project_writer'] = {'status': 'path_only', 'evidence': 'Only the saved binary path changes.'}
    else:
        gates['project_writer'] = {'status': 'unavailable', 'evidence': reason}
    if status == 'preset_export_available':
        preset = wrapper.get('preset_export') if isinstance(wrapper.get('preset_export'), dict) else None
        if preset:
            gates['plugin_identity'] = {'status': 'mapped_preset_class',
                                        'evidence': preset.get('vst3_cid') or identity_evidence}
        gates['state_translation'] = {'status': 'preset_only', 'evidence': reason}
    elif action == 'blocked' and gates['plugin_identity']['status'] == 'mapped_preset_class':
        gates['state_translation'] = {'status': 'preset_only',
                                      'evidence': 'The source state supports standalone preset export.'}
    missing = bool(decision.get('missing'))
    if project_count != 1 and status in {'relink_available', 'preset_export_available', 'conversion_available', 'state_test_required'}:
        status = 'multiple_projects'
        reason = 'Select one standalone FLP or a ZIP containing exactly one FLP before writing.'
        gates['project_writer'] = {'status': 'unavailable', 'evidence': reason}
        missing = False
    if status == 'multiple_projects':
        missing = False
    return {
        'project_entry': project_entry,
        'source_offset': reference.get('offset'),
        'source_path': reference.get('path'),
        'source_plugin': reference.get('plugin_name'),
        'wrapper': reference.get('wrapper'),
        'source_format': reference.get('format'),
        'target_format_requested': selected,
        'status': status,
        'reason': reason,
        'target_candidates': job_candidates,
        'requires_manual_identity_review': bool(name_matches) and gates['plugin_identity']['status'] not in (
            *EXACT.values(), 'mapped_preset_class', 'mapped_class', WAVES_REPAIR_IDENTITY),
        'readiness_gates': gates,
        'conversion_ready': False,
        'action': action,
        'target_format': target_format_value,
        'target_identity': decision.get('target_identity'),
        'operation': decision.get('operation'),
        'verification': decision.get('verification') or 'none',
        'requires_readback': bool(decision.get('requires_readback')),
        'missing': missing,
        'installed_formats': installed_formats,
        'installed_candidates': installed_candidates,
        'saved_version_hint': decision.get('saved_version_hint'),
        'installed_version': decision.get('installed_version'),
        'version_diff': decision.get('version_diff'),
        'version_source': decision.get('version_source'),
    }


def _plan_missing(jobs):
    """Group blocked jobs into missing (not installed anywhere) and not_converted entries."""
    groups = {}
    for job in jobs:
        if job.get('action') != 'blocked':
            continue
        status = str(job.get('status') or '')
        installed = list(job.get('installed_formats') or [])
        missing = bool(job.get('missing')) if 'missing' in job else (
            not installed and status not in ('multiple_projects', 'target_format_not_selected'))
        category = 'missing' if missing else 'not_converted'
        key = (str(job.get('source_plugin') or 'Unknown plugin'), str(job.get('source_format') or ''), category)
        group = groups.setdefault(key, {
            'name': key[0], 'source_format': key[1], 'category': category,
            'reason': str(job.get('reason') or status), 'count': 0, 'formats': [],
            'event_indices': [], 'source_paths': [],
        })
        group['count'] += 1
        group['formats'] = sorted(set(group['formats']) | set(installed))
        index = (job.get('wrapper') or {}).get('event_index')
        if isinstance(index, int) and index not in group['event_indices']:
            group['event_indices'].append(index)
        path = job.get('source_path')
        if path and path not in group['source_paths']:
            group['source_paths'].append(path)
    ordered = sorted(groups.values(), key=lambda item: (0 if item['category'] == 'missing' else 1,
                                                       -item['count'], str(item['name']).casefold(),
                                                       item['source_format']))
    count = sum(item['count'] for item in ordered if item['category'] == 'missing')
    return ordered, count


def conversion_plan(report: dict[str, object], target_format: str | None = None) -> dict[str, object]:
    """Create a plan v2 from the report decisions (or the v1 compatibility path)."""
    projects = report.get('projects', [])
    if not isinstance(projects, list):
        projects = []
    key = ('auto' if target_format is None or str(target_format).casefold() in ('', 'auto')
           else str(target_format).upper())
    jobs = []
    for project in projects:
        if not isinstance(project, dict):
            continue
        references = project.get('references', [])
        if not isinstance(references, list):
            continue
        for reference in references:
            if not isinstance(reference, dict):
                continue
            decisions = reference.get('decisions') if isinstance(reference.get('decisions'), dict) else None
            if decisions and isinstance(decisions.get(key), dict):
                job = _job_from_decision(project.get('entry'), reference, decisions[key], target_format, len(projects))
            else:
                others = [{'entry': None, 'references': []} for _ in range(max(0, len(projects) - 1))]
                legacy = _legacy_conversion_plan(
                    {'projects': [{'entry': project.get('entry'), 'references': [reference]}, *others]},
                    target_format)
                if not legacy['jobs']:
                    continue
                job = _enrich_legacy_job(legacy['jobs'][0], reference)
            jobs.append(job)
    missing, missing_count = _plan_missing(jobs)
    plan = {
        'plan_version': 2,
        'tool_version': VERSION,
        'readback_available': readback_available(),
        'input': report.get('input'),
        'target_format': target_format,
        'mode': 'dry-run',
        'job_basis': 'one job per readable path reference; not distinct plugin instances',
        'project_modified': False,
        'conversion_ready': False,
        'job_count': len(jobs),
        'status_counts': dict(Counter(job['status'] for job in jobs)),
        'jobs': jobs,
        'missing': missing,
        'missing_count': missing_count,
        'limitations': [
            'Display names alone do not establish identity. VST3 paths require a matching class ID.',
            'No FLP fields or plugin state are rewritten by this plan command.',
            'Project-level host validation is pending. A separate preset export does not update automation or replace a wrapper.',
            'Readable path references may repeat or represent wrapper plugins, so job count is not a guaranteed unique instance count.',
        ],
    }
    archive = report.get('archive')
    if isinstance(archive, dict):
        plan['archive'] = archive
    return plan


def coverage(catalog):
    rows = []
    for plugin in catalog['plugins']:
        identity = catalog_id(plugin)
        status = 'discovery_only'
        if identity and not local_path(plugin):
            status = 'missing_binary'
        elif identity and plugin.get('source_metadata'):
            status = 'unverified_preset'
            wrapper = database_identity(plugin)
            if wrapper and wrapper.identifier == identity and exact_target(wrapper, catalog) == plugin['binary_path']:
                status = 'verified_identity'
        elif identity:
            status = 'catalog_identity'
        rows.append({'name': plugin['name'], 'vendor': plugin['vendor'], 'format': plugin['format'],
                     'role': plugin.get('role'), 'status': status})
    return {'plugins': rows, 'status_counts': dict(Counter(row['status'] for row in rows)),
            'native_plugins': catalog['native_plugins'], 'native_count': len(catalog['native_plugins']),
            'warnings': catalog['warnings'], 'scope': 'Identity and file checks only. No audio plugin was loaded.'}


def to_format_choices():
    choices = ['auto', 'vst3', 'clap']
    if au_available():
        choices.append('au')
    return choices


def parse_to_format(value):
    """Validate --to-format case-insensitively; return 'auto' or an uppercase format."""
    text = str(value if value is not None else '').strip()
    choices = to_format_choices()
    lowered = text.casefold()
    if lowered in choices:
        return 'auto' if lowered == 'auto' else lowered.upper()
    listed = 'auto, vst3, clap or au' if 'au' in choices else 'auto, vst3 or clap'
    raise ValueError(f'Invalid --to-format value: {text}. Choose {listed}.')


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args == ['--vst3-worker']:
        return preset_transfer.worker()
    if raw_args == ['--clap-worker']:
        from clap_probe import clap_worker
        return clap_worker()
    if raw_args == ['--au-worker']:
        from au_probe import au_worker
        return au_worker()
    # Preserve the simple `pluginconverter.py project.flp` form as an alias for inspect.
    if raw_args and raw_args[0] not in {'inspect', 'inventory', 'scan', 'coverage', 'plan', 'relink', 'convert', 'export-saturn',
                                       'export-vst3', '-h', '--help', '--version'}:
        raw_args.insert(0, "inspect")

    parser = argparse.ArgumentParser(
        description='Convert compatible plugin instances to installed formats and repair plugin paths in FL Studio project copies.')
    parser.add_argument('--version', action='version', version=f'pluginconverter {VERSION}')
    commands = parser.add_subparsers(dest="command", required=True)
    convert = commands.add_parser('convert', help='Convert compatible plugin instances and repair plugin paths in a new copy')
    convert.add_argument('project', type=Path)
    selection = convert.add_mutually_exclusive_group()
    selection.add_argument('--targets', type=Path, help='Use a trusted catalog for offline conversion')
    selection.add_argument('--try-installed', action='store_true', help='Load trusted local VST3, CLAP or AU targets to verify saved state readback. Only use with trusted projects.')
    convert.add_argument('--to-format', default='auto', help='auto, vst3 or clap (au on macOS arm64)')
    convert.add_argument('--embed-autotune', action='store_true', help='Experimentally embed Auto-Tune Pro AU session data without readback. Older VST3 versions may ignore newer settings.')
    convert.add_argument('--output', '-o', type=Path, required=True, help='New project with the same extension')
    audit = commands.add_parser('coverage', help='Check installed identities against FL Studio database presets')
    audit.add_argument('--fl-database', type=Path)
    audit.add_argument('--root', action='append', type=Path)
    audit.add_argument('--output', '-o', type=Path)
    recover = commands.add_parser('export-vst3', help='Extract a supported saved VST3 state into a .vstpreset')
    recover.add_argument('project', type=Path)
    recover.add_argument('--event-index', type=int)
    recover.add_argument('--output', '-o', type=Path, required=True)
    preset = commands.add_parser('export-saturn', help='Export Saturn 2 CLAP state to .vstpreset or experimental .ffp')
    preset.add_argument('project', type=Path)
    preset.add_argument('--template', type=Path, help='Saturn 2 factory Default Setting.ffp for .ffp output only')
    preset.add_argument('--event-index', type=int)
    preset.add_argument('--output', '-o', type=Path, required=True)
    relink = commands.add_parser('relink', help='Create a new copy with matching local VST3, VST2 and CLAP paths')
    relink.add_argument('--replace-with', nargs=2, action='append', metavar=('EVENT', 'PRESET'),
                        help='Use settings from a trusted one-plugin FST or FLP. Replaces original settings in the copy.')
    relink.add_argument('--convert-saturn', action='store_true', help='Experimentally replace supported Saturn 2 CLAP instances with VST3. Verify playback and automation in FL Studio.')
    relink.add_argument('project', type=Path)
    relink.add_argument('--targets', type=Path, help='Use a trusted catalog instead of scanning this computer')
    relink.add_argument('--output', '-o', type=Path, required=True, help='New .flp, .fst or .zip, same type as source')
    inspect_parser = commands.add_parser("inspect", help="Report plugin references in an FL Studio project or archive")
    inspect_parser.add_argument('project', type=Path, help='FLP, FST or zipped FLP project')
    inspect_parser.add_argument("--targets", type=Path, help="JSON plugin catalog to compare by product and vendor name")
    inspect_parser.add_argument("--output", "-o", type=Path, help="Write JSON report to this path instead of stdout")
    inventory_parser = commands.add_parser('inventory', aliases=['scan'], help='Scan installed plugins and the local FL database')
    inventory_parser.add_argument('--fl-database', type=Path, help='Read the local FL Studio Plugin database folder too')
    inventory_parser.add_argument("--root", type=Path, action="append", default=[], help="Additional plugin folder to scan; may be repeated")
    inventory_parser.add_argument("--output", "-o", type=Path, help="Write JSON catalog to this path instead of stdout")
    plan_parser = commands.add_parser("plan", help="Create a no-write conversion readiness plan")
    plan_parser.add_argument('project', type=Path, help='FLP, FST or zipped FLP project')
    plan_parser.add_argument('--targets', type=Path, help='Use a trusted catalog instead of scanning this computer')
    plan_parser.add_argument('--to-format', default='auto', help='auto, vst3 or clap (au on macOS arm64)')
    plan_parser.add_argument("--output", "-o", type=Path, help="Write JSON plan to this path instead of stdout")
    args = parser.parse_args(raw_args)
    if args.command == 'scan':
        args.command = 'inventory'

    try:
        if args.output and args.command in {"inspect", "plan"}:
            protected_inputs = [args.project]
            if args.targets is not None:
                protected_inputs.append(args.targets)
            reject_output_aliases(args.output, protected_inputs)

        if args.command == 'export-vst3':
            print(json.dumps(export_vst3(args.project, args.output, args.event_index), indent=2))
            return 0
        if args.command == 'export-saturn':
            print(json.dumps(export_saturn(args.project, args.template, args.output, args.event_index), indent=2))
            return 0
        if args.command == 'convert':
            args.to_format = parse_to_format(args.to_format)
            receipt = relink_project(args.project, args.targets or scan_local(), args.output, convert=True,
                                     try_installed=args.try_installed, embed_auto_tune=args.embed_autotune,
                                     target_format=args.to_format)
            print(json.dumps(receipt, indent=2))
            return 0 if receipt['copy'] else 2
        if args.command == 'relink':
            templates = {}
            for index, path in args.replace_with or ():
                if int(index) in templates:
                    raise ValueError('Only one replacement per event is allowed')
                templates[int(index)] = Path(path)
            targets = args.targets or scan_local()
            receipt = relink_project(args.project, targets, args.output, convert_saturn=args.convert_saturn,
                                     templates=templates)
            print(json.dumps(receipt, indent=2))
            return 0
        if args.command == "inspect":
            report = report_for(args.project, args.targets)
        elif args.command == 'coverage':
            report = coverage(scan_local(args.root, args.fl_database))
        elif args.command == 'inventory':
            report = scan_local(args.root, args.fl_database)
        else:
            args.to_format = parse_to_format(args.to_format)
            catalog = None if args.targets else scan_local()
            report = conversion_plan(report_for(args.project, args.targets, catalog=catalog), args.to_format)
    except (OSError, zipfile.BadZipFile, ValueError, RuntimeError) as error:
        print(f"pluginconverter: {error}", file=sys.stderr)
        return 2

    try:
        if args.output:
            if args.output.suffix.casefold() != '.json':
                raise ValueError('Choose a .json filename for the report.')
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            label = {'inventory': 'catalog', 'plan': 'plan', 'inspect': 'report', 'coverage': 'coverage'}[args.command]
            print(f"Wrote {label} to {args.output}")
        else:
            print(json.dumps(report, indent=2))
    except (OSError, ValueError) as error:
        print(f"pluginconverter: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
