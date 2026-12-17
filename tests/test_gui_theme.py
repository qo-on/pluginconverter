"""Checks for the dark Tk theme palette, contrast and import hygiene."""

from pathlib import Path
import re
import unittest
from unittest import mock

import gui_theme


EXPECTED_PALETTE = {
    'bg': '#151612',
    'surface': '#1d1f18',
    'elevated': '#262922',
    'ink': '#f3efe4',
    'muted': '#b8b3a4',
    'line': '#444639',
    'accent': '#ff8b68',
    'on_accent': '#1b120f',
    'accent_hover': '#ff9e80',
    'accent_pressed': '#e97a5c',
    'disabled': '#8a877c',
    'selected': '#2f3427',
}

EXPECTED_ROW_TAGS = {
    'convert': '#7ddc9a',
    'relink': '#82b8ff',
    'linked': '#a7a294',
    'blocked': '#f2b45c',
    'missing': '#ff7b7b',
}

HEX = re.compile(r'^#[0-9a-f]{6}$')


class PaletteTests(unittest.TestCase):
    def test_palette_matches_the_spec(self):
        self.assertEqual(gui_theme.PALETTE, EXPECTED_PALETTE)

    def test_row_tags_match_the_spec(self):
        self.assertEqual(gui_theme.ROW_TAGS, EXPECTED_ROW_TAGS)

    def test_colours_are_lowercase_six_digit_hex(self):
        for name, value in {**gui_theme.PALETTE, **gui_theme.ROW_TAGS}.items():
            self.assertRegex(value, HEX, name)

    def test_primary_text_pairs_pass_wcag_aa(self):
        for first, second in (('ink', 'bg'), ('ink', 'surface'), ('muted', 'surface'),
                              ('accent', 'on_accent')):
            ratio = gui_theme.contrast_ratio(gui_theme.PALETTE[first], gui_theme.PALETTE[second])
            self.assertGreaterEqual(ratio, 4.5,
                                    f'{first}/{second} contrast {ratio:.2f} is below 4.5')

    def test_row_tag_colours_pass_on_the_surface(self):
        surface = gui_theme.PALETTE['surface']
        for tag, colour in gui_theme.ROW_TAGS.items():
            ratio = gui_theme.contrast_ratio(colour, surface)
            self.assertGreaterEqual(ratio, 4.5,
                                    f'{tag} on surface contrast {ratio:.2f} is below 4.5')

    def test_selected_row_keeps_readable_text(self):
        self.assertGreaterEqual(
            gui_theme.contrast_ratio(gui_theme.PALETTE['ink'], gui_theme.PALETTE['selected']), 4.5)
        for tag, colour in gui_theme.ROW_TAGS.items():
            self.assertGreaterEqual(
                gui_theme.contrast_ratio(colour, gui_theme.PALETTE['selected']), 4.5,
                f'{tag} on the selected row')

    def test_dark_theme_is_skipped_for_high_contrast(self):
        self.assertTrue(gui_theme.should_use_dark(False))
        self.assertFalse(gui_theme.should_use_dark(True))


class ImportHygieneTests(unittest.TestCase):
    def test_no_top_level_tkinter_import(self):
        source = Path(gui_theme.__file__).read_text(encoding='utf-8')
        for number, line in enumerate(source.splitlines(), 1):
            self.assertFalse(line.startswith('import tkinter'),
                             f'line {number} imports tkinter at module level')
            self.assertFalse(line.startswith('from tkinter'),
                             f'line {number} imports tkinter at module level')

    def test_no_segoe_ui_literal(self):
        source = Path(gui_theme.__file__).read_text(encoding='utf-8')
        self.assertNotIn('Segoe UI', source)

    def test_high_contrast_is_false_off_windows(self):
        with mock.patch.object(gui_theme.sys, 'platform', 'linux'):
            self.assertFalse(gui_theme.high_contrast_enabled())
        with mock.patch.object(gui_theme.sys, 'platform', 'darwin'):
            self.assertFalse(gui_theme.high_contrast_enabled())

    def test_high_contrast_windows_errors_are_safe(self):
        with mock.patch.object(gui_theme.sys, 'platform', 'win32'), \
                mock.patch('ctypes.windll', new=None, create=True):
            self.assertFalse(gui_theme.high_contrast_enabled())


if __name__ == '__main__':
    unittest.main()