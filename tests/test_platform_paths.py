import unittest
from pathlib import Path
from unittest.mock import patch

import pluginconverter


class InventoryPathTests(unittest.TestCase):
    def inventory_paths(self, platform):
        root = Path("plugins")
        walk_results = [
            (str(root), ["Vendor", "vendor"], []),
            (str(root / "Vendor"), [], ["Echo.clap"]),
            (str(root / "vendor"), [], ["Echo.clap"]),
        ]
        with (
            patch.object(pluginconverter.sys, "platform", platform),
            patch.object(pluginconverter, "standard_plugin_roots", return_value=[]),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "resolve", new=lambda path, strict=False: path),
            patch.object(Path, "exists", return_value=True),
            patch.object(pluginconverter.os, "walk", return_value=iter(walk_results)),
        ):
            report = pluginconverter.inventory_plugins([root])
        return [plugin["binary_path"] for plugin in report["plugins"]]

    def test_linux_keeps_case_distinct_paths(self):
        self.assertCountEqual(
            self.inventory_paths("linux"),
            [str(Path("plugins/Vendor/Echo.clap")), str(Path("plugins/vendor/Echo.clap"))],
        )

    def test_windows_collapses_paths_differing_only_by_case(self):
        self.assertEqual(self.inventory_paths("win32"), [str(Path("plugins/Vendor/Echo.clap"))])
