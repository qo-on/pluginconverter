import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pluginconverter
from test_flp_events import CLAP, VST3, variable, wrapper_events, wrapper_payload
from test_pluginconverter import synthetic_flp


class InspectionPathTests(unittest.TestCase):
    def test_prefixed_paths_report_the_first_path_byte(self):
        path = r"C:\Effects\Echo.vst3"
        for encoding, prior in (
            ("ascii", b""),
            ("utf-16le", b""),
            ("utf-16le", b"\x00\xd8"),
            ("utf-16le", b"\x00\xdc"),
        ):
            for alignment in (0, 1):
                with self.subTest(encoding=encoding, prior=prior, alignment=alignment):
                    text = ("plugin=" + path + "\0").encode(encoding)
                    data = synthetic_flp(bytes(alignment) + prior + text)
                    reference, = pluginconverter.inspect_project(data, "mix.flp")
                    self.assertEqual(reference.path, path)
                    self.assertEqual(reference.offset, data.index(path.encode(encoding)))

    def test_report_keeps_raw_paths_only_outside_recognized_wrappers(self):
        state = b"\0/State/Hidden.clap\0" + "/State/Other.vst3\0".encode("utf-16le")
        data = synthetic_flp(
            variable(255, b"/Raw/Before.vst3\0")
            + wrapper_events(wrapper_payload(VST3 | {53: state}))
            + variable(255, b"/Raw/Between.vst3\0")
            + wrapper_events(wrapper_payload(CLAP))
            + variable(255, b"/Raw/After.clap\0")
        )

        project, = pluginconverter.project_report_records([("mix.flp", data)], None)

        self.assertEqual(project["event_stream"]["recognized_wrappers"], 2)
        self.assertEqual(project["plugin_path_summary"]["path_reference_count"], 5)
        self.assertEqual(
            [(ref["path"], ref["wrapper"] is not None) for ref in project["references"]],
            [
                ("/Raw/Before.vst3", False),
                (VST3[55].decode(), True),
                ("/Raw/Between.vst3", False),
                (CLAP[55].decode(), True),
                ("/Raw/After.clap", False),
            ],
        )

    def test_vst3_controller_is_excluded_even_with_same_name_as_processor(self):
        classes = [
            {"Name": "Echo", "Category": "Component Controller Class", "CID": "controller"},
            {"Name": "Echo", "Category": "Audio Module Class", "CID": "processor"},
            {"Name": "Legacy", "CID": "uncategorized"},
        ]
        identities = pluginconverter.parse_vst3_moduleinfo(json.dumps({"Classes": classes}).encode())
        self.assertEqual([item["plugin_id"] for item in identities], ["processor", "uncategorized"])

    def test_inventory_cli_makes_relative_root_and_binary_paths_absolute(self):
        def walk(root, **kwargs):
            yield str(root), [], ["Echo.clap"]

        output = io.StringIO()
        with (
            patch.object(pluginconverter, 'default_database', return_value=None),
            patch.object(pluginconverter, 'saved_roots', return_value=[]),
            patch.object(pluginconverter, "standard_plugin_roots", return_value=[]),
            patch.object(pluginconverter.os, "walk", walk),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "exists", return_value=True),
            patch.object(Path, "resolve", lambda path, strict=False: path),
            redirect_stdout(output),
        ):
            self.assertEqual(pluginconverter.main(["inventory", "--root", "fake-plugins"]), 0)

        catalog = json.loads(output.getvalue())
        root = Path.cwd() / "fake-plugins"
        self.assertEqual(catalog["inspected_roots"], [str(root)])
        plugin, = catalog["plugins"]
        self.assertEqual(plugin["binary_path"], str(root / "Echo.clap"))
