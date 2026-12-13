"""Publish a verified copy of a standalone FLP or a single-project ZIP."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import warnings
import zipfile
import zlib
from copy import copy
from pathlib import Path, PurePosixPath
from typing import BinaryIO


def _sha256(stream: BinaryIO, destination: BinaryIO | None = None) -> str:
    digest = hashlib.sha256()
    while block := stream.read(1024 * 1024):
        digest.update(block)
        if destination is not None:
            destination.write(block)
    return digest.hexdigest()


def _project_member(entries: list[zipfile.ZipInfo]) -> zipfile.ZipInfo:
    projects = []
    for entry in entries:
        if entry.flag_bits & 1:
            raise ValueError(f"Encrypted ZIP member: {entry.filename!r}")
        if "\0" in entry.orig_filename:
            raise ValueError("ZIP member name contains a null byte")
        name = PurePosixPath(entry.filename.replace("\\", "/"))
        if not entry.is_dir() and name.suffix.casefold() == ".flp":
            projects.append(entry)
    if len(projects) != 1:
        raise ValueError(f"Expected exactly one FLP in the ZIP, found {len(projects)}")
    project = projects[0]
    if stat.S_ISLNK(project.external_attr >> 16):
        raise ValueError("Cannot replace an FLP stored as a symbolic link")
    return project


def _copy_zip(source: Path, temporary: BinaryIO, replacement: bytes, report: dict) -> None:
    with zipfile.ZipFile(source) as original:
        entries = original.infolist()
        project = _project_member(entries)
        report["project_entry"] = project.filename
        expected = []
        with zipfile.ZipFile(temporary, "w") as result, warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Duplicate name:", category=UserWarning)
            result.comment = original.comment
            for index, entry in enumerate(entries):
                # ZipFile.open(..., 'w') mutates the ZipInfo, including its source offset.
                target = copy(entry)
                target.filename = entry.orig_filename
                with original.open(entry) as reader:
                    if entry is project:
                        report["source_flp_sha256"] = _sha256(reader)
                        result.writestr(target, replacement)
                        digest = report["output_flp_sha256"]
                    else:
                        with result.open(target, "w") as writer:
                            digest = _sha256(reader, writer)
                        if not entry.is_dir():
                            report["non_flp_members"].append(
                                {
                                    "index": index,
                                    "name": entry.filename,
                                    "size_bytes": entry.file_size,
                                    "sha256": digest,
                                }
                            )
                    if reader.tell() != entry.file_size:
                        raise zipfile.BadZipFile(f"Incorrect ZIP member size: {entry.filename!r}")
                expected.append(digest)

        with zipfile.ZipFile(temporary) as check:
            if check.comment != original.comment or len(check.infolist()) != len(entries):
                raise ValueError("ZIP comment or member count changed during copy")
            for index, actual in enumerate(check.infolist()):
                before = entries[index]
                if (actual.orig_filename, actual.filename) != (before.orig_filename, before.filename):
                    raise ValueError(f"ZIP member name or order changed at index {index}")
                with check.open(actual) as reader:
                    if _sha256(reader) != expected[index]:
                        raise ValueError(f"SHA-256 mismatch for ZIP member {index}: {actual.filename!r}")


def _publish(temporary: Path, output: Path) -> None:
    # POSIX rename overwrites an output created after the initial existence check.
    if os.name == "nt":
        os.rename(temporary, output)
    else:
        os.link(temporary, output)


def write_project_copy(
    source: Path, output: Path, replacement_flp: bytes, *, expected_source_sha256: str | None = None
) -> dict:
    """Publish a copy only if the source FLP matches the optional hex digest.

    The caller validates FLP contents. ZIP digests refer to uncompressed bytes.
    """
    extension = source.suffix.casefold()
    if extension not in {'.flp', '.fst', '.zip'} or output.suffix.casefold() != extension:
        raise ValueError('Source and output must have the same .flp, .fst or .zip extension')
    if os.path.lexists(output):
        raise FileExistsError(f"Refusing to overwrite existing output: {output}")
    before = source.stat()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("Source must be a regular file")
    report = {
        "container_type": extension[1:],
        "output": str(output),
        "project_entry": source.name,
        "output_flp_sha256": hashlib.sha256(replacement_flp).hexdigest(),
        "non_flp_members": [],
    }
    stream = tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            if extension == ".zip":
                try:
                    _copy_zip(source, stream, replacement_flp, report)
                except (RuntimeError, EOFError, zlib.error) as error:
                    raise ValueError(f"Unsupported or invalid ZIP: {error}") from error
            else:
                with source.open("rb") as original:
                    report["source_flp_sha256"] = _sha256(original)
                stream.write(replacement_flp)
                stream.seek(0)
                if _sha256(stream) != report["output_flp_sha256"]:
                    raise ValueError("SHA-256 mismatch for output FLP")
        if expected_source_sha256 is not None and report["source_flp_sha256"] != expected_source_sha256.lower():
            raise ValueError("Source FLP SHA-256 does not match the expected digest")
        after = source.stat()
        if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size, after.st_mtime_ns
        ):
            raise ValueError("Source changed while writing project copy")
        _publish(temporary, output)
        if os.name == "nt":
            temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    report["non_flp_member_count"] = len(report["non_flp_members"])
    return report
