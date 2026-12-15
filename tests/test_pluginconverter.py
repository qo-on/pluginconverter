import json
import io
import plistlib
import tempfile
import unittest
import warnings
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

import pluginconverter as converter


def synthetic_flp(payload):
    return b"FLhd" + (6).to_bytes(4, "little") + bytes(6) + b"FLdt" + len(payload).to_bytes(4, "little") + payload


class PluginConverterTests(unittest.TestCase):
    def test_inspects_plugin_path_and_platform(self):
        data = synthetic_flp(b"prefix\x00/Library/Audio/Plug-Ins/CLAP/FabFilter Saturn 2.clap\x00suffix")
        references = converter.inspect_project(data, "demo.flp")

        self.assertEqual(len(references), 1)
        self.assertEqual(references[0].plugin_name, "FabFilter Saturn 2")
        self.assertEqual(references[0].format, "CLAP")
        self.assertEqual(references[0].platform_hint, "macOS")

    def test_summarizes_repeated_path_strings_without_claiming_instance_counts(self):
        references = [
            converter.PluginReference("demo.flp", 10, "/Plugins/Shared.vst3", "Shared", "VST3", "macOS"),
            converter.PluginReference("demo.flp", 40, "/Plugins/Shared.vst3", "Shared", "VST3", "macOS"),
            converter.PluginReference("demo.flp", 70, "C:\\Plugins\\Other.clap", "Other", "CLAP", "Windows"),
            converter.PluginReference("demo.flp", 90, "/plugins/shared.vst3", "shared", "VST3", "macOS"),
        ]

        summary = converter.summarize_path_references(references)

        self.assertEqual(summary["path_reference_count"], 4)
        self.assertEqual(summary["distinct_path_string_count"], 3)
        self.assertEqual(summary["by_format"], {"CLAP": 1, "VST3": 3})
        self.assertEqual(summary["by_platform_hint"], {"macOS": 3, "Windows": 1})
        self.assertEqual(summary["paths"][0]["occurrence_count"], 2)
        self.assertEqual(summary["paths"][0]["offsets"], [10, 40])
        self.assertIn("not distinct plugin instances", summary["count_semantics"])

    def test_rejects_truncated_chunk(self):
        with self.assertRaisesRegex(ValueError, "exceeds file bounds"):
            converter.parse_flp_container(b"FLhd" + (64).to_bytes(4, "little") + bytes(6))

    def test_recognizes_aax_bundle(self):
        self.assertEqual(converter.format_for_path("/Library/Application Support/Avid/Audio/Plug-Ins/Test.aaxplugin"), "AAX")

    def test_reads_vst3_classes_and_unique_ids(self):
        module_info = {
            "Factory Info": {"Vendor": "FabFilter"},
            "Version": "2.0.0",
            "Classes": [
                {"CID": "cid-saturn", "Name": "Saturn 2"},
                {"CID": "cid-proq", "Name": "Pro-Q 4"},
            ],
        }

        identities = converter.parse_vst3_moduleinfo(json.dumps(module_info).encode())

        self.assertEqual([item["name"] for item in identities], ["Saturn 2", "Pro-Q 4"])
        self.assertEqual(identities[0]["vendor"], "FabFilter")
        self.assertEqual(identities[0]["plugin_id"], "cid-saturn")

    def test_reads_audio_unit_component_identity(self):
        info = {
            "AudioComponents": [
                {"name": "Saturn 2", "type": "aufx", "subtype": "Sat2", "manufacturer": "Ffbl", "version": "2"}
            ]
        }

        identities = converter.parse_au_info_plist(plistlib.dumps(info))

        self.assertEqual(identities[0]["name"], "Saturn 2")
        self.assertEqual(identities[0]["plugin_id"], "AU:aufx:Sat2:Ffbl")
        self.assertEqual(identities[0]["plugin_id_namespace"], "AudioComponentDescription")

    def test_matches_name_candidate_but_marks_state_unknown(self):
        reference = converter.PluginReference(
            project_entry="demo.flp",
            offset=0,
            path="/Library/Audio/Plug-Ins/CLAP/FabFilter Saturn 2.clap",
            plugin_name="FabFilter Saturn 2",
            format="CLAP",
            platform_hint="macOS",
        )
        catalog = {
            "plugins": [
                {
                    "name": "Saturn 2",
                    "vendor": "FabFilter",
                    "format": "VST3",
                    "binary_path": "C:/Plugins/Saturn 2.vst3",
                    "binary_exists": True,
                    "plugin_id": "vst3-cid",
                    "plugin_id_namespace": "VST3 CID",
                }
            ]
        }

        candidate = converter.target_candidates(reference, catalog)[0]
        self.assertTrue(candidate["format_change"])
        self.assertIn("unknown", candidate["state_compatibility"])
        self.assertEqual(candidate["plugin_id_namespace"], "VST3 CID")

    def test_dry_run_plan_blocks_format_changes_and_never_allows_writes(self):
        report = {
            "input": "demo.zip",
            "archive": {"non_flp_member_count": 3},
            "projects": [
                {
                    "entry": "demo.flp",
                    "references": [
                        {
                            "offset": 123,
                            "path": "/Library/Audio/Plug-Ins/CLAP/Saturn.clap",
                            "plugin_name": "Saturn 2",
                            "format": "CLAP",
                            "target_candidates": [
                                {"format": "VST3", "format_change": True, "binary_exists": True}
                            ],
                        }
                    ],
                }
            ],
        }

        plan = converter.conversion_plan(report, "VST3")

        self.assertEqual(plan["jobs"][0]["status"], "blocked_unknown_state")
        self.assertEqual(plan["archive"]["non_flp_member_count"], 3)
        self.assertIn("not distinct plugin instances", plan["job_basis"])
        gates = plan["jobs"][0]["readiness_gates"]
        self.assertEqual(gates["plugin_identity"]["status"], "manual_review_required")
        self.assertEqual(gates["requested_format"]["status"], "candidate_found")
        self.assertEqual(gates["target_binary"]["status"], "present")
        self.assertEqual(gates["state_translation"]["status"], "translator_unavailable")
        self.assertEqual(gates["project_writer"]["status"], "unavailable")
        self.assertEqual(gates["host_validation"]["status"], "not_run")
        self.assertFalse(plan["jobs"][0]["conversion_ready"])
        self.assertFalse(plan["project_modified"])
        self.assertEqual(plan["mode"], "dry-run")

    def test_plan_reports_unavailable_requested_format(self):
        report = {
            "projects": [
                {
                    "entry": "demo.flp",
                    "references": [
                        {
                            "target_candidates": [
                                {"format": "VST3", "format_change": True, "binary_exists": True}
                            ]
                        }
                    ],
                }
            ]
        }

        plan = converter.conversion_plan(report, "CLAP")

        self.assertEqual(plan["jobs"][0]["status"], "requested_format_unavailable")
        self.assertEqual(plan["jobs"][0]["target_candidates"], [])
        self.assertEqual(plan["jobs"][0]["readiness_gates"]["requested_format"]["status"], "unavailable")
        self.assertEqual(plan["jobs"][0]["readiness_gates"]["target_binary"]["status"], "requested_format_unavailable")
        self.assertTrue(plan["jobs"][0]["requires_manual_identity_review"])

    def test_plan_requires_explicit_destination_format(self):
        report = {
            "projects": [
                {
                    "references": [
                        {
                            "format": "CLAP",
                            "target_candidates": [
                                {"format": "VST3", "format_change": True, "binary_exists": True}
                            ],
                        }
                    ]
                }
            ]
        }

        plan = converter.conversion_plan(report)

        job = plan["jobs"][0]
        self.assertEqual(job["status"], "target_format_not_selected")
        self.assertEqual(job["readiness_gates"]["requested_format"]["status"], "not_selected")
        self.assertEqual(job["readiness_gates"]["target_binary"]["status"], "present")
        self.assertEqual(job["readiness_gates"]["state_translation"]["status"], "target_format_not_selected")

    def test_inventory_discovers_bundles_and_does_not_descend_into_them(self):
        root = Path("fake-plugin-root")
        walk_results = [
            (str(root), ["FabFilter"], []),
            (str(root / "FabFilter"), ["Saturn 2.vst3"], ["Other.clap"]),
        ]
        with (
            patch.object(converter, "standard_plugin_roots", return_value=[]),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "resolve", new=lambda path, strict=False: path),
            patch.object(Path, "exists", return_value=True),
            patch.object(converter.os, "walk", return_value=iter(walk_results)),
        ):
            report = converter.inventory_plugins([root])

        self.assertEqual(report["target_count"], 2)
        formats = {plugin["format"] for plugin in report["plugins"]}
        self.assertEqual(formats, {"VST3", "CLAP"})

    def test_reads_flp_from_zip(self):
        buffer = io.BytesIO()
        payload = synthetic_flp(b"/Library/Audio/Plug-Ins/CLAP/FabFilter Saturn 2.clap\x00")
        with zipfile.ZipFile(buffer, "w") as output:
            output.writestr("demo.flp", payload)
            output.writestr("audio.wav", b"not a project")

        buffer.seek(0)
        with zipfile.ZipFile(buffer) as archive:
            projects = list(converter.archive_project_payloads(archive))

        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0][0], "demo.flp")
        self.assertEqual(converter.inspect_project(projects[0][1], "demo.flp")[0].format, "CLAP")

    def test_zip_manifest_lists_non_flp_metadata_without_reading_those_members(self):
        buffer = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
                output.writestr("demo.flp", synthetic_flp(b""))
                output.writestr("nested/K3.FLP", synthetic_flp(b""))
                output.writestr("media/audio.wav", b"audio")
                output.writestr("dup.wav", b"first duplicate")
                output.writestr("dup.wav", b"second duplicate")
                output.writestr("media/empty.bin", b"")
                output.writestr("../outside.mp3", b"not extracted")
                output.writestr("media/compressed.wav", b"A" * 4096)
                output.writestr("unicodé.mp3", b"unicode filename")
                output.writestr("media/", b"")

        buffer.seek(0)
        with zipfile.ZipFile(buffer) as archive:
            with patch.object(archive, "open", wraps=archive.open) as open_spy:
                manifest = converter.archive_member_manifest(archive)
                projects = list(converter.archive_project_payloads(archive))
            opened_names = [call.args[0].filename for call in open_spy.call_args_list]

        self.assertEqual(manifest["member_count"], 9)
        self.assertEqual(manifest["flp_member_count"], 2)
        self.assertEqual(manifest["non_flp_member_count"], 7)
        self.assertEqual(len(manifest["non_flp_members"]), 7)
        self.assertEqual(
            manifest["non_flp_uncompressed_bytes"],
            sum(item["size_bytes"] for item in manifest["non_flp_members"]),
        )
        self.assertEqual(
            manifest["non_flp_compressed_bytes"],
            sum(item["compressed_bytes"] for item in manifest["non_flp_members"]),
        )
        self.assertEqual([item[0] for item in projects], ["demo.flp", "nested/K3.FLP"])
        self.assertEqual(opened_names, ["demo.flp", "nested/K3.FLP"])
        duplicates = [item for item in manifest["non_flp_members"] if item["name"] == "dup.wav"]
        self.assertEqual(len(duplicates), 2)
        self.assertNotEqual(duplicates[0]["crc32"], duplicates[1]["crc32"])
        self.assertEqual(next(item for item in manifest["non_flp_members"] if item["name"] == "media/empty.bin")["crc32"], "00000000")
        compressed = next(item for item in manifest["non_flp_members"] if item["name"] == "media/compressed.wav")
        self.assertLess(compressed["compressed_bytes"], compressed["size_bytes"])
        self.assertTrue(any(item["name"] == "../outside.mp3" for item in manifest["non_flp_members"]))
        self.assertIn("not read or extracted", manifest["metadata_scope"])

        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "project-bundle.zip"
            archive_path.write_bytes(buffer.getvalue())
            report = converter.report_for(archive_path)
            self.assertEqual(report["projects_found"], 2)
            self.assertEqual(report["archive"]["non_flp_member_count"], 7)

    def test_standalone_flp_report_does_not_claim_archive_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            project_path = Path(directory) / "standalone.flp"
            project_path.write_bytes(synthetic_flp(b""))

            report = converter.report_for(project_path)

        self.assertEqual(report["projects_found"], 1)
        self.assertNotIn("archive", report)

    def test_zip_without_flp_still_reports_non_project_members(self):
        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "assets.zip"
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("README.txt", b"assets only")

            report = converter.report_for(archive_path)

        self.assertEqual(report["projects_found"], 0)
        self.assertEqual(report["archive"]["flp_member_count"], 0)
        self.assertEqual(report["archive"]["non_flp_member_count"], 1)

    def test_auto_plan_offers_vst3_for_clap_and_audio_units(self):
        report = {
            "projects": [
                {
                    "entry": "demo.flp",
                    "references": [
                        {
                            "offset": 1,
                            "path": "/Library/Audio/Plug-Ins/CLAP/Echo.clap",
                            "plugin_name": "Echo",
                            "format": "CLAP",
                            "wrapper": {"event_index": 5},
                            "target_candidates": [
                                {"format": "VST3", "format_change": True, "binary_exists": True,
                                 "binary_path": "C:/Plugins/Echo.vst3",
                                 "identity_match": "product display-name match"},
                            ],
                        }
                    ],
                }
            ]
        }

        job = converter.conversion_plan(report, "auto")["jobs"][0]

        self.assertEqual(job["target_format_requested"], "VST3")
        self.assertEqual(job["status"], "blocked_unknown_state")

    def test_waves_installation_lists_shell_and_products(self):
        shell = "C:/VST3/WaveShell1-VST3 17.9_x64.vst3"
        catalog = {"plugins": [
            {"format": "VST3", "name": "Waves Tune Real-Time Stereo", "binary_path": shell},
            {"format": "VST3", "name": "C4 Mono", "binary_path": shell},
            {"format": "VST3", "name": "Other", "binary_path": "C:/VST3/Other.vst3"},
        ]}

        info = converter.waves_installation(catalog)

        self.assertEqual(info["shell"], "WaveShell1-VST3 17.9_x64.vst3")
        self.assertEqual(info["products"], ["C4 Mono", "Waves Tune Real-Time Stereo"])
        self.assertIsNone(converter.waves_installation(
            {"plugins": [{"format": "VST3", "name": "Other", "binary_path": "C:/Other.vst3"}]}))
        self.assertIsNone(converter.waves_installation(None))

    def test_uninstalled_waves_product_reason_names_the_installed_shell(self):
        report = {
            "projects": [{
                "entry": "demo.flp",
                "references": [{
                    "offset": 1,
                    "path": "/Library/Audio/Plug-Ins/VST3/WaveShell1-VST3 17.1.vst3",
                    "plugin_name": "AudioTrack",
                    "format": "VST3",
                    "wrapper": {"event_index": 9, "role": "Effects"},
                    "target_candidates": [],
                    "waves_shell": {
                        "shell": "WaveShell1-VST3 17.9_x64.vst3",
                        "products": ["Waves Tune Real-Time Stereo", "C4 Mono"],
                    },
                }],
            }]
        }

        job = converter.conversion_plan(report, "auto")["jobs"][0]

        self.assertEqual(job["status"], "no_name_match")
        self.assertIn("WaveShell1-VST3 17.9_x64.vst3", job["reason"])
        self.assertIn("Waves Tune Real-Time, C4", job["reason"])
        self.assertIn("AudioTrack", job["reason"])
        self.assertIn("Waves Central", job["reason"])

    def test_waves_relink_reason_mentions_the_installed_shell_version(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "WaveShell1-VST3 17.9_x64.vst3"
            binary.touch()
            report = {
                "projects": [{
                    "entry": "demo.flp",
                    "references": [{
                        "offset": 1,
                        "path": "/Library/Audio/Plug-Ins/VST3/WaveShell1-VST3 17.1.vst3",
                        "plugin_name": "Waves Tune Real-Time",
                        "format": "VST3",
                        "wrapper": {"event_index": 9, "role": "Effects"},
                        "target_candidates": [{
                            "format": "VST3", "format_change": False, "binary_exists": True,
                            "identity_match": "exact_vst3_guid",
                            "binary_path": str(binary),
                            "plugin_id": "{5653544C-564C-5377-6176-65732074756E}",
                        }],
                        "waves_shell": {"shell": binary.name, "products": []},
                    }],
                }]
            }

            job = converter.conversion_plan(report, "auto")["jobs"][0]

        self.assertEqual(job["status"], "relink_available")
        self.assertIn("WaveShell1-VST3 17.9_x64.vst3", job["reason"])
        self.assertIn("17.1", job["reason"])

    def test_cli_refuses_to_overwrite_project_or_target_catalog(self):
        with tempfile.TemporaryDirectory() as directory:
            project_path = Path(directory) / "project.flp"
            project_bytes = synthetic_flp(b"")
            project_path.write_bytes(project_bytes)
            target_path = Path(directory) / "targets.json"
            target_bytes = b'{"plugins": []}\n'
            target_path.write_bytes(target_bytes)

            with redirect_stderr(io.StringIO()):
                project_result = converter.main(
                    ["inspect", str(project_path), "--output", str(project_path)]
                )
                target_result = converter.main(
                    ["plan", str(project_path), "--targets", str(target_path), "--output", str(target_path)]
                )

            self.assertEqual(project_result, 2)
            self.assertEqual(target_result, 2)
            self.assertEqual(project_path.read_bytes(), project_bytes)
            self.assertEqual(target_path.read_bytes(), target_bytes)


if __name__ == "__main__":
    unittest.main()
