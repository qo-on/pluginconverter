import hashlib
import io
import stat
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

import package_copy
from package_copy import write_project_copy


def flp(payload):
    return b"FLhd\x06\0\0\0" + bytes(6) + b"FLdt" + len(payload).to_bytes(4, "little") + payload


ORIGINAL = flp(b"original")
REPLACEMENT = flp(b"modified project")


class ProjectCopyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "source.zip"
        self.output = self.root / "copy.ZIP"

    def make_archive(self, entries):
        with warnings.catch_warnings(), zipfile.ZipFile(self.source, "w") as archive:
            warnings.filterwarnings("ignore", message="Duplicate name:")
            archive.comment = b"project\x00comment\xff"
            for name, data in entries:
                archive.writestr(name, data)

    def test_standalone(self):
        source = self.root / "old.FLP"
        output = self.root / "copy.flp"
        source.write_bytes(ORIGINAL)
        report = write_project_copy(source, output, REPLACEMENT)
        self.assertEqual(source.read_bytes(), ORIGINAL)
        self.assertEqual(output.read_bytes(), REPLACEMENT)
        self.assertEqual(report["container_type"], "flp")
        self.assertEqual(report["source_flp_sha256"], hashlib.sha256(ORIGINAL).hexdigest())
        self.assertEqual(report["output_flp_sha256"], hashlib.sha256(REPLACEMENT).hexdigest())
        self.assertEqual(report["non_flp_member_count"], 0)

    def test_duplicate_members_are_copied_and_verified_by_position(self):
        audio = zipfile.ZipInfo("samples/音.wav", (2020, 1, 2, 3, 4, 6))
        audio.compress_type = zipfile.ZIP_DEFLATED
        audio.comment = b"track 1"
        entries = [
            ("samples/", b""),
            (audio, bytes(range(256)) * 5000),
            ("sample.wav", b"first"),
            ("nested/song.FLP", ORIGINAL),
            ("sample.wav", b"second"),
            ("../never-extracted.txt", b"path-like name"),
            ("empty.wav", b""),
        ]
        self.make_archive(entries)
        original = self.source.read_bytes()
        with patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError), patch.object(
            zipfile.ZipFile, "extract", side_effect=AssertionError
        ):
            report = write_project_copy(
                self.source, self.output, REPLACEMENT, expected_source_sha256=hashlib.sha256(ORIGINAL).hexdigest()
            )
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})
        self.assertEqual(report["project_entry"], "nested/song.FLP")
        self.assertEqual(report["non_flp_member_count"], 5)
        self.assertEqual([item["index"] for item in report["non_flp_members"]], [1, 2, 4, 5, 6])
        with zipfile.ZipFile(self.source) as src, zipfile.ZipFile(self.output) as dst:
            self.assertEqual(src.namelist(), dst.namelist())
            self.assertEqual(src.comment, dst.comment)
            for index, info in enumerate(dst.infolist()):
                before = src.infolist()[index]
                self.assertEqual(info.comment, before.comment)
                self.assertEqual(info.date_time, before.date_time)
                self.assertEqual(info.compress_type, before.compress_type)
                self.assertEqual(dst.read(info), REPLACEMENT if index == 3 else src.read(before))
            for item in report["non_flp_members"]:
                data = dst.read(dst.infolist()[item["index"]])
                self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest())

    def test_rejects_zero_or_multiple_projects_including_duplicate_names(self):
        for names in [("audio.wav", "empty.flp/"), ("a.flp", "a.flp"), ("a.FLP", "sub/b.flp")]:
            with self.subTest(names=names):
                self.make_archive([(name, ORIGINAL) for name in names])
                with self.assertRaisesRegex(ValueError, "exactly one FLP"):
                    write_project_copy(self.source, self.output, REPLACEMENT)
                self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_rejects_mismatched_or_unsupported_extensions(self):
        for source, output in [("song.flp", "copy.zip"), ("song.zip", "copy.flp"), ("a.wav", "b.wav")]:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "extension"):
                write_project_copy(self.root / source, self.root / output, REPLACEMENT)

    def test_refuses_overwrite_including_same_path(self):
        self.make_archive([("song.flp", ORIGINAL)])
        self.output.write_bytes(b"existing")
        for output in [self.source, self.output]:
            before = output.read_bytes()
            with self.assertRaises(FileExistsError):
                write_project_copy(self.source, output, REPLACEMENT)
            self.assertEqual(output.read_bytes(), before)

    def test_refuses_output_created_during_copy_and_cleans_up(self):
        self.make_archive([("song.flp", ORIGINAL)])
        publish = package_copy._publish

        def competing_writer(temporary, output):
            self.assertEqual(temporary.parent, output.parent)
            self.assertFalse(output.exists())
            with zipfile.ZipFile(temporary) as archive:
                self.assertEqual(archive.read("song.flp"), REPLACEMENT)
            output.write_bytes(b"other writer")
            publish(temporary, output)

        with patch.object(package_copy, "_publish", competing_writer), self.assertRaises(FileExistsError):
            write_project_copy(self.source, self.output, REPLACEMENT)
        self.assertEqual(self.output.read_bytes(), b"other writer")
        self.assertEqual(set(self.root.iterdir()), {self.source, self.output})

    def test_stale_input_digest_prevents_publication(self):
        self.make_archive([("song.flp", ORIGINAL)])
        standalone = self.root / "song.flp"
        standalone.write_bytes(ORIGINAL)
        for source in [self.source, standalone]:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "Source FLP SHA-256"):
                write_project_copy(
                    source, self.output.with_suffix(source.suffix), REPLACEMENT,
                    expected_source_sha256=hashlib.sha256(b"stale").hexdigest(),
                )
            self.assertEqual(set(self.root.iterdir()), {self.source, standalone})

    def test_source_changed_during_verification_prevents_publication(self):
        self.make_archive([("song.flp", ORIGINAL)])
        copy_zip = package_copy._copy_zip

        def concurrent_change(source, *args):
            copy_zip(source, *args)
            self.make_archive([("song.flp", flp(b"changed while copying"))])

        with patch.object(package_copy, "_copy_zip", concurrent_change), self.assertRaisesRegex(
            ValueError, "Source changed"
        ):
            write_project_copy(self.source, self.output, REPLACEMENT)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_rejects_encrypted_companion(self):
        self.make_archive([("song.flp", ORIGINAL), ("audio.wav", b"audio")])
        data = bytearray(self.source.read_bytes())
        flags = data.rindex(b"PK\x01\x02") + 8
        data[flags] |= 1
        self.source.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "Encrypted ZIP member"):
            write_project_copy(self.source, self.output, REPLACEMENT)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_rejects_symbolic_link_project(self):
        project = zipfile.ZipInfo("song.flp")
        project.create_system = 3
        project.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.make_archive([(project, b"target")])
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            write_project_copy(self.source, self.output, REPLACEMENT)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_source_crc_errors_abort_copy_even_for_replaced_member(self):
        for data in [ORIGINAL, b"audio payload"]:
            with self.subTest(data=data):
                self.make_archive([("song.flp", ORIGINAL), ("audio.wav", b"audio payload")])
                damaged = self.source.read_bytes().replace(data, b"!" * len(data), 1)
                self.source.write_bytes(damaged)
                with self.assertRaises(zipfile.BadZipFile):
                    write_project_copy(self.source, self.output, REPLACEMENT)
                self.assertEqual(self.source.read_bytes(), damaged)
                self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_sha256_check_rejects_different_bytes_even_with_valid_crc(self):
        self.make_archive([("song.flp", ORIGINAL), ("audio.wav", b"first"), ("audio.wav", b"other")])
        sha256 = package_copy._sha256

        def corrupt_copy(reader, destination=None):
            if destination is not None:
                data = reader.read()
                destination.write(b"wrong" if data == b"first" else data)
                reader = io.BytesIO(data)
            return sha256(reader)

        with patch.object(package_copy, "_sha256", corrupt_copy), self.assertRaisesRegex(
            ValueError, "SHA-256 mismatch for ZIP member 1"
        ):
            write_project_copy(self.source, self.output, REPLACEMENT)
        self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
