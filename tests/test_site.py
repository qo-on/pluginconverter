from html.parser import HTMLParser
from pathlib import Path
import re
import struct
import unittest
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
PAGES = {"en": SITE / "index.html", "ru": SITE / "ru" / "index.html"}
TEXT_SUFFIXES = {".html", ".css", ".js", ".txt", ".md"}


class Markup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.ids = set()
        self.text = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        self.elements.append((tag, values))
        if values.get("id"):
            self.ids.add(values["id"])

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        self.text.append(data)


def read_page(path):
    markup = Markup()
    markup.feed(path.read_text(encoding="utf-8"))
    return markup


def local_target(page, reference):
    """Resolve a site link without treating external URLs as local files."""
    parts = urlsplit(reference)
    if parts.scheme or parts.netloc or reference.startswith("/"):
        return None, parts.fragment
    if not parts.path:
        return page, parts.fragment
    target = (page.parent / parts.path).resolve()
    if target.is_dir() or parts.path.endswith("/"):
        target /= "index.html"
    return target, parts.fragment


def hex_contrast(first, second):
    def luminance(value):
        channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def css_rule(css, selector, property_name):
    match = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css, re.S)
    if not match:
        raise AssertionError(f"Missing rule {selector}")
    value = re.search(re.escape(property_name) + r"\s*:\s*([^;]+)", match.group(1))
    if not value:
        raise AssertionError(f"Missing {property_name} in {selector}")
    return value.group(1).strip()


class SiteTests(unittest.TestCase):
    def test_local_links_resources_and_images_resolve_under_the_project_path(self):
        pages = {language: read_page(path) for language, path in PAGES.items()}
        for language, markup in pages.items():
            for tag, attrs in markup.elements:
                if tag not in {"a", "link", "script", "img"}:
                    continue
                reference = attrs.get("href") or attrs.get("src")
                if not reference:
                    continue
                parts = urlsplit(reference)
                if parts.scheme or parts.netloc:
                    if tag in {"script", "img"} or (
                            tag == "link" and attrs.get("rel") in {"stylesheet", "preload", "icon", "manifest"}):
                        self.fail(f"External resource in {language}: {reference}")
                    continue
                self.assertFalse(reference.startswith("/"), f"Root-relative path breaks project Pages: {reference}")
                target, fragment = local_target(PAGES[language], reference)
                self.assertTrue(target.is_relative_to(SITE), f"Local link leaves site: {reference}")
                self.assertTrue(target.is_file(), f"Missing local target {reference} in {language}")
                if fragment and target.suffix == ".html":
                    target_markup = pages[language] if target == PAGES[language].resolve() else read_page(target)
                    self.assertIn(fragment, target_markup.ids, f"Missing anchor {reference} in {language}")

        for language, markup in pages.items():
            images = [attrs for tag, attrs in markup.elements if tag == "img"]
            self.assertEqual(len(images), 1)
            image = images[0]
            self.assertTrue(image.get("alt", "").strip())
            self.assertTrue(image.get("width", "").isdigit())
            self.assertTrue(image.get("height", "").isdigit())
            self.assertNotEqual(image.get("loading"), "lazy")
            self.assertEqual(image.get("fetchpriority"), "high")
            with (PAGES[language].parent / image["src"]).resolve().open("rb") as stream:
                header = stream.read(24)
            self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", header[16:24]), (int(image["width"]), int(image["height"])))

    def test_language_switch_lands_on_the_matching_page(self):
        for language, path in PAGES.items():
            markup = read_page(path)
            switch = [attrs for tag, attrs in markup.elements
                      if tag == "a" and attrs.get("hreflang") in {"en", "ru"} and "aria-current" not in attrs]
            self.assertEqual([attrs["hreflang"] for attrs in switch], [other for other in ("en", "ru") if other != language])
            target, _ = local_target(path, switch[0]["href"])
            self.assertEqual(target, PAGES[switch[0]["hreflang"]].resolve())
            active = [attrs for tag, attrs in markup.elements
                      if tag == "a" and attrs.get("aria-current") == "page"]
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["lang"], language)
            active_match = re.search(r'<a\b[^>]*aria-current="page"[^>]*>(.*?)</a>',
                                     path.read_text(encoding="utf-8"), re.S)
            self.assertIsNotNone(active_match)
            active_text = re.sub(r"<[^>]+>", "", active_match.group(1)).strip()
            self.assertEqual(active_text, "EN" if language == "en" else "RU")

    def test_document_landmarks_headings_and_accessible_names(self):
        for language, path in PAGES.items():
            markup = read_page(path)
            tags = [tag for tag, _ in markup.elements]
            self.assertEqual(tags.count("h1"), 1)
            for landmark in ("header", "nav", "main", "footer"):
                self.assertGreaterEqual(tags.count(landmark), 1, f"{language} lacks {landmark}")
            self.assertIn(("html", language), [(tag, attrs.get("lang")) for tag, attrs in markup.elements if tag == "html"])
            self.assertTrue(next(attrs.get("content", "").strip() for tag, attrs in markup.elements
                                 if tag == "meta" and attrs.get("name") == "description"))
            self.assertTrue(next(attrs.get("content", "").strip() for tag, attrs in markup.elements
                                 if tag == "meta" and attrs.get("name") == "viewport"))
            self.assertFalse(any(attrs.get("content") for tag, attrs in markup.elements
                                 if tag == "meta" and attrs.get("name") == "viewport"
                                 and ("user-scalable=no" in attrs["content"] or "maximum-scale=1" in attrs["content"])))
            levels = [int(tag[1]) for tag, _ in markup.elements if re.fullmatch(r"h[1-6]", tag)]
            self.assertEqual(levels[0], 1)
            for before, after in zip(levels, levels[1:]):
                self.assertLessEqual(after, before + 1)
            for tag, attrs in markup.elements:
                if (tag in {"a", "button"} and "href" not in attrs
                        and "data-theme-toggle" not in attrs and "data-matrix-toggle" not in attrs):
                    self.fail(f"Control without a destination in {language}: {tag}")
                if tag == "button":
                    self.assertEqual(attrs.get("type"), "button")
            self.assertFalse(any("onclick" in attrs for _, attrs in markup.elements))
            self.assertIn('class="skip-link" href="#main"', path.read_text(encoding="utf-8"))
            buttons = [attrs for tag, attrs in markup.elements if tag == "button"]
            self.assertEqual(len(buttons), 2)
            self.assertEqual({attrs.get("type") for attrs in buttons}, {"button"})
            theme_button = next(attrs for attrs in buttons if "data-theme-toggle" in attrs)
            matrix_button = next(attrs for attrs in buttons if "data-matrix-toggle" in attrs)
            self.assertIn("hidden", theme_button)
            self.assertIn("hidden", matrix_button)
            self.assertEqual(theme_button.get("aria-pressed"), "false")
            self.assertEqual(matrix_button.get("aria-pressed"), "false")
            self.assertTrue(matrix_button.get("data-pause-label"))
            self.assertTrue(matrix_button.get("data-play-label"))

    def test_theme_controls_and_responsive_css_are_present(self):
        css = (SITE / "assets" / "styles.css").read_text(encoding="utf-8")
        script = (SITE / "assets" / "site.js").read_text(encoding="utf-8")
        self.assertIn('addEventListener("click"', script)
        self.assertIn(".hidden = false", script)
        self.assertIn('setAttribute("aria-pressed"', script)
        self.assertIn('data-matrix-toggle', script)
        self.assertIn("requestAnimationFrame", script)
        self.assertIn('prefers-reduced-motion', script)
        self.assertIn("dataset.pauseLabel", script)
        self.assertIn("dataset.playLabel", script)
        self.assertIn(":focus-visible", css)
        self.assertIn("outline-offset", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn("prefers-color-scheme", css)
        self.assertGreaterEqual(len(re.findall(r"@media\s*\(max-width:", css)), 2)
        self.assertNotRegex(css, r"outline\s*:\s*(none|0)\b")
        self.assertNotRegex(css, r"overflow\s*:\s*hidden")
        self.assertNotIn("http://", css)
        self.assertNotIn("https://", css)
        self.assertIn(".download-panel code", css)
        self.assertIn("background: transparent", css)
        self.assertIn("color: inherit", css)
        for font in re.findall(r"url\(([^)]+)\)", css):
            relative = font.strip("\"'")
            self.assertTrue((SITE / "assets" / relative).is_file(), relative)

    def test_matrix_is_shared_animated_canvas(self):
        patterns = []
        for language, path in PAGES.items():
            text = path.read_text(encoding="utf-8")
            match = re.search(r'<canvas class="signal-matrix".*?</canvas>', text, re.S)
            self.assertIsNotNone(match, language)
            canvas = match.group(0)
            self.assertIn('data-matrix', canvas)
            self.assertIn('PLUGIN CONVERTER', canvas)
            self.assertIn('data-matrix-toggle', text)
            self.assertIn("requestAnimationFrame", (SITE / "assets" / "site.js").read_text(encoding="utf-8"))
            patterns.append(re.sub(r'aria-label="[^"]+"', 'aria-label=""', canvas))
        self.assertEqual(patterns[0], patterns[1])

    def test_light_and_dark_palette_pass_contrast(self):
        css = (SITE / "assets" / "styles.css").read_text(encoding="utf-8")
        light = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", re.search(r":root\s*\{([^{}]+)\}", css).group(1)))
        dark = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})",
                              re.search(r':root\[data-theme="dark"\]\s*\{([^{}]+)\}', css).group(1)))
        pairs = (("ink", "bg"), ("muted", "bg"), ("accent", "bg"), ("ink", "surface"),
                 ("muted", "surface"), ("accent", "surface"), ("bg", "ink"), ("on-accent", "accent"))
        for mode, tokens in (("light", light), ("dark", dark)):
            for foreground, background in pairs:
                self.assertGreaterEqual(hex_contrast(tokens[foreground], tokens[background]), 4.5, (mode, foreground, background))
            self.assertGreaterEqual(hex_contrast(tokens["accent"], tokens["bg"]), 3.0, (mode, "focus outline"))

    def test_copy_is_bilingual_generic_and_excludes_saturn(self):
        for path in PAGES.values():
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("saturn", text.casefold())
            self.assertNotIn("\u2014", text)
            for phrase in ("FabFilter Pro-Q 4", "Auto-Key", "CLAP", "Audio Unit", "VST3"):
                self.assertIn(phrase, text)
        for path in SITE.rglob("*"):
            if path.is_file() and (path.suffix in TEXT_SUFFIXES or path.name == ".nojekyll"):
                self.assertNotIn("saturn", path.read_text(encoding="utf-8", errors="ignore").casefold(), path)
        en = PAGES["en"].read_text(encoding="utf-8")
        ru = PAGES["ru"].read_text(encoding="utf-8")
        self.assertIn("Actual functions", en)
        self.assertIn("Not just a format swap", en)
        self.assertIn("Реальные функции", ru)
        self.assertIn("Не просто смена формата", ru)
        self.assertIn("macOS", en)
        self.assertIn("macOS", ru)
        self.assertIn("No packaged macOS app", en)
        self.assertIn("Упакованного приложения для macOS нет", ru)
        self.assertIn("VST3 is not converted back", en)
        self.assertIn("Обратно VST3", ru)
        self.assertIn("Waves WaveShell", en)
        self.assertIn("Waves WaveShell", ru)
        self.assertTrue(re.search(r"[А-Яа-яЁё]", ru))

    def test_translations_keep_the_same_structure(self):
        def structure(path):
            markup = read_page(path)
            return ([tag for tag, _ in markup.elements if tag in {"header", "main", "footer", "section"}],
                    [int(tag[1]) for tag, _ in markup.elements if re.fullmatch(r"h[1-4]", tag)],
                    sorted(markup.ids))
        self.assertEqual(structure(PAGES["en"]), structure(PAGES["ru"]))

    def test_font_files_are_present_with_a_license(self):
        fonts = SITE / "assets" / "fonts"
        for name in ("inter-latin-wght-normal.woff2", "inter-cyrillic-wght-normal.woff2"):
            data = (fonts / name).read_bytes()
            self.assertEqual(data[:4], b"wOF2")
            self.assertGreater(len(data), 10_000)
        self.assertIn("SIL OPEN FONT LICENSE", (fonts / "Inter-LICENSE.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
