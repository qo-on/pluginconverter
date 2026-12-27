"""Static checks for the pluginconverter site: structure, theme, copy and assets."""

from html.parser import HTMLParser
from pathlib import Path
import re
import struct
import unittest


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
PAGES = {"en": SITE / "index.html", "ru": SITE / "ru" / "index.html"}
CSS = SITE / "assets" / "styles.css"
JS = SITE / "assets" / "site.js"
FAVICON = SITE / "assets" / "favicon.svg"
DUBIAS = SITE / "assets" / "THIRD-PARTY-DUBIAS.txt"
SCREENSHOT = SITE / "assets" / "desktop-window.png"
TEXT_SUFFIXES = {".html", ".css", ".js", ".txt", ".svg"}
EXCLUDED_DIRS = {"fonts"}

BUTTON_LABELS = {
    "en": {"data-theme-toggle": "Dark theme"},
    "ru": {"data-theme-toggle": "Тёмная тема"},
}

REQUIRED_EN = (
    "CLAP to VST3",
    "AU to VST3",
    "VST3 to CLAP",
    "VST3 to AU",
    "VST3 to VST2",
    "Same format",
    "Verified",
    "Pending CI",
    "Conditional",
    "Not offered",
    "Offered only when the AU probe ClassInfo state round-trip succeeds at runtime",
    "It is not an audio test",
    "Run installed plugins to verify saved settings (trusted projects only)",
    "Open Anyway",
    "still missing in every format",
    "Animated handoff",
    "From Finder to Windows",
    "macOS Finder",
    "Windows 11 Explorer",
    "exampleproject.zip",
    "exampleproject - VST3.zip",
    "Replay animation",
    "pluginconverter is an independent tool. Not affiliated with or endorsed by Image-Line. FL Studio is a trademark of Image-Line Software.",
)
REQUIRED_RU = (
    "CLAP в VST3",
    "AU в VST3",
    "VST3 в CLAP",
    "VST3 в AU",
    "VST3 в VST2",
    "Тот же формат",
    "Проверено",
    "Ожидает CI",
    "Условно",
    "Не предлагается",
    "Только macOS arm64",
    "проверочное чтение состояния AU ClassInfo",
    "Это не проверка звучания",
    "Всё равно открыть",
    "Run installed plugins to verify saved settings (trusted projects only)",
    "Анимированный переход",
    "Из Finder в Windows",
    "macOS Finder",
    "Windows 11 Explorer",
    "exampleproject.zip",
    "exampleproject - VST3.zip",
    "Повторить анимацию",
    "pluginconverter: независимый инструмент. Не связан с Image-Line и не одобрен ею. FL Studio: товарный знак Image-Line Software.",
)
OBSOLETE = (
    "No packaged macOS app",
    "VST3 is not converted back",
    "prefers-color-scheme",
    "Fix the mismatch",
    "Keep the presets",
    "Actual functions",
    "Not just a format swap",
    "Simulated preview",
    "Drag animation",
    "Wordmark motion",
    "Движение слова",
    "has-wordmark",
    "sign-word",
    "Set in Inter",
        "four-level pixel matrix",
        "four-level matrix",
    "Matrix motion",
    "Движение матрицы",
    "Dubias falls behind",
    "Набрано Inter",
    "sign-foot",
    "sign-note",
)


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events = []
        self.ids = {}
        self.headings = []
        self.buttons = []
        self.anchors = []
        self.imgs = []
        self.metas = []
        self.links = []
        self.scripts = []
        self.classes = {}
        self.details = 0
        self.summaries = 0
        self._heading = None
        self._button = None
        self._script = None

    def handle_starttag(self, tag, attrs):
        attrs = {name: (value if value is not None else "") for name, value in attrs}
        self.events.append((tag, attrs))
        for name in attrs.get("class", "").split():
            self.classes.setdefault(name, []).append((tag, attrs))
        if "id" in attrs:
            self.ids[attrs["id"]] = (tag, attrs)
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = [int(tag[1]), attrs, []]
        if tag == "button":
            self._button = [attrs, []]
        if tag == "a":
            self.anchors.append(attrs)
        if tag == "img":
            self.imgs.append(attrs)
        if tag == "meta":
            self.metas.append(attrs)
        if tag == "link":
            self.links.append(attrs)
        if tag == "details":
            self.details += 1
        if tag == "summary":
            self.summaries += 1
        if tag == "script":
            self._script = [attrs, []]

    def handle_endtag(self, tag):
        if self._heading is not None and tag == f"h{self._heading[0]}":
            self.headings.append((self._heading[0], "".join(self._heading[2]).strip(), self._heading[1]))
            self._heading = None
        if tag == "button" and self._button is not None:
            self.buttons.append((self._button[0], "".join(self._button[1]).strip()))
            self._button = None
        if tag == "script" and self._script is not None:
            self.scripts.append((self._script[0], "".join(self._script[1])))
            self._script = None

    def handle_data(self, data):
        if self._heading is not None:
            self._heading[2].append(data)
        if self._button is not None:
            self._button[1].append(data)
        if self._script is not None:
            self._script[1].append(data)


def parse(path):
    page = Page()
    page.feed(path.read_text(encoding="utf-8"))
    return page


def png_size(path):
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


def parse_tokens(css):
    cleaned = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    blocks = {}
    for selector in (":root", ':root[data-theme="dark"]'):
        match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", cleaned)
        if not match:
            raise AssertionError(f"CSS block missing: {selector}")
        pairs = re.findall(r"--([a-z0-9-]+)\s*:\s*([^;]+);", match.group(1))
        blocks[selector] = {name: value.strip() for name, value in pairs}
    return blocks


def luminance(color):
    color = color.lstrip("#")
    if len(color) == 3:
        color = "".join(part * 2 for part in color)
    channels = [int(color[index:index + 2], 16) / 255 for index in (0, 2, 4)]

    def linear(value):
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + 0.05) / (low + 0.05)


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {language: parse(path) for language, path in PAGES.items()}
        cls.texts = {language: path.read_text(encoding="utf-8") for language, path in PAGES.items()}
        cls.css = CSS.read_text(encoding="utf-8")
        cls.js = JS.read_text(encoding="utf-8")

    def resolve_local(self, page_path, href):
        target = (page_path.parent / href.split("#", 1)[0].split("?", 1)[0]).resolve()
        self.assertTrue(target.is_relative_to(SITE.resolve()), f"{href} escapes the site")
        if target.is_dir():
            target = target / "index.html"
        self.assertTrue(target.is_file(), f"{href} does not exist in {page_path}")
        return target

    def test_titles_and_favicon(self):
        for language, page in self.pages.items():
            titles = re.findall(r"<title>(.*?)</title>", self.texts[language], flags=re.S)
            self.assertEqual(titles, ["pluginconverter"], language)
            icons = [link for link in page.links if "icon" in link.get("rel", "").split()]
            self.assertEqual(len(icons), 1, language)
            self.assertEqual(icons[0].get("type"), "image/svg+xml")
            self.assertFalse(icons[0]["href"].startswith(("http:", "https:", "//")))
            target = self.resolve_local(PAGES[language], icons[0]["href"])
            self.assertEqual(target.name, "favicon.svg")
            svg = target.read_text(encoding="utf-8")
            self.assertTrue(svg.lstrip().startswith("<svg"))
            self.assertIn("viewBox=", svg)
            self.assertNotIn("<text", svg)
            self.assertNotIn("<image", svg)
            self.assertNotIn("href=", svg)
            self.assertGreaterEqual(len(re.findall(r"#[0-9A-Fa-f]{6}", svg)), 2)
            for alternate in page.events:
                if alternate[0] == "meta" and alternate[1].get("property") == "og:title":
                    self.assertEqual(alternate[1]["content"], "pluginconverter")

    def test_theme_bootstrap_and_tokens(self):
        self.assertNotIn("prefers-color-scheme", self.css)
        self.assertNotIn("prefers-color-scheme", self.js)
        for language, page in self.pages.items():
            theme_meta = [meta for meta in page.metas if meta.get("name") == "theme-color"]
            self.assertEqual(len(theme_meta), 1, language)
            self.assertEqual(theme_meta[0]["content"], "#F2EFE6")
            schemes = [meta for meta in page.metas if meta.get("name") == "color-scheme"]
            self.assertEqual(len(schemes), 1)
            self.assertEqual(schemes[0]["content"], "light dark")
            self.assertIn('data-theme="light"', self.texts[language])
            order = [tag for tag, attrs in page.events if (tag == "script" and not attrs.get("src")) or tag == "link"]
            inline = next(index for index, (tag, attrs) in enumerate(page.events)
                          if tag == "script" and not attrs.get("src"))
            stylesheet = next(index for index, (tag, attrs) in enumerate(page.events)
                              if tag == "link" and attrs.get("rel") == "stylesheet")
            self.assertLess(inline, stylesheet)
            bootstrap = self.texts[language][self.texts[language].index("pluginconverter-theme") - 200:
                                             self.texts[language].index("pluginconverter-theme") + 700]
            self.assertIn("#14130F", bootstrap)
            self.assertIn("#F2EFE6", bootstrap)
            self.assertTrue(order)
        tokens = parse_tokens(self.css)
        light, dark = tokens[":root"], tokens[':root[data-theme="dark"]']
        self.assertEqual(light["paper"], "#F2EFE6")
        self.assertEqual(light["ink"], "#17150F")
        self.assertEqual(light["accent"], "#B73C17")
        self.assertEqual(light["accent-ink"], "#FFF7F0")
        self.assertEqual(dark["paper"], "#14130F")
        self.assertEqual(dark["ink"], "#EDE9DD")
        self.assertEqual(dark["accent"], "#FF8A5C")
        self.assertEqual(dark["accent-ink"], "#1B0F09")
        self.assertIn("color-scheme: light", self.css)
        self.assertIn("color-scheme: dark", self.css)
        self.assertNotIn("#FF7A1A", self.css.upper())

    def test_local_assets_and_single_image(self):
        for language, page_path in PAGES.items():
            page = self.pages[language]
            for tag, attrs in page.events:
                for attribute in ("src", "href", "poster", "data"):
                    value = attrs.get(attribute)
                    if not value:
                        continue
                    if value.startswith("#"):
                        continue
                    if tag == "a" and value.startswith(("https://", "http://", "mailto:")):
                        continue
                    if tag == "link" and attrs.get("rel") in ("canonical", "alternate"):
                        continue
                    self.assertFalse(value.startswith(("http:", "https:", "//")), f"external {tag} {attribute}={value}")
                    self.resolve_local(page_path, value)
            for link in page.links:
                if link.get("rel") in ("stylesheet", "preload", "icon"):
                    self.assertFalse(link["href"].startswith(("http:", "https:", "//")))
            self.assertEqual([tag for tag, _ in page.events].count("img"), 1)
            image = page.imgs[0]
            self.assertEqual(image.get("width"), "1080")
            self.assertEqual(image.get("height"), "640")
            self.assertEqual(png_size(SCREENSHOT), (1080, 640))
            self.assertTrue(image.get("alt", "").strip())
            self.assertEqual(image.get("fetchpriority"), "high")
            self.assertNotEqual(image.get("loading"), "lazy")
            self.assertTrue(image["src"].endswith("assets/desktop-window.png"))
            icons = page.classes.get("platform-icon", [])
            self.assertEqual(len(icons), 6, language)
            for tag, attrs in icons:
                self.assertEqual(tag, "svg")
                self.assertEqual(attrs.get("aria-hidden"), "true")
                self.assertEqual(attrs.get("focusable"), "false")
            self.assertIn("shot", page.classes)
            figure = page.classes["shot"][0][1]
            self.assertIn("figure", [tag for tag, _ in page.classes.get("shot", [])])
            self.assertTrue(figure is not None)
        self.assertTrue((SITE / "assets" / "fonts" / "inter-latin-wght-normal.woff2").is_file())
        self.assertTrue((SITE / "assets" / "fonts" / "inter-cyrillic-wght-normal.woff2").is_file())
        self.assertTrue((SITE / "assets" / "fonts" / "Inter-LICENSE.txt").is_file())
        self.assertTrue(DUBIAS.is_file())

    def test_structure_and_language_parity(self):
        expected_ids = ["hero", "handoff", "what", "formats", "trust", "download"]
        for language, page in self.pages.items():
            tags = [tag for tag, _ in page.events]
            self.assertEqual(tags.count("main"), 1)
            self.assertEqual(tags.count("header"), 1)
            self.assertEqual(tags.count("footer"), 1)
            main = page.ids.get("main")
            self.assertIsNotNone(main)
            self.assertEqual(main[1].get("tabindex"), "-1")
            first_anchor = next(attrs for tag, attrs in page.events if tag == "a")
            self.assertEqual(first_anchor.get("class"), "skip-link")
            self.assertEqual(first_anchor.get("href"), "#main")
            h1 = [heading for heading in page.headings if heading[0] == 1]
            self.assertEqual(len(h1), 1, language)
            self.assertEqual(h1[0][1], "plugin-converter")
            levels = [heading[0] for heading in page.headings]
            self.assertEqual(levels[0], 1)
            for previous, current in zip(levels, levels[1:]):
                self.assertLessEqual(current - previous, 1, f"heading jump in {language}: {page.headings}")
            sections = [attrs["id"] for tag, attrs in page.events if tag == "section" and "id" in attrs]
            self.assertEqual(sections, expected_ids)
            self.assertGreaterEqual(page.details, 1)
            self.assertGreaterEqual(page.summaries, 1)
        en_ids = set(self.pages["en"].ids)
        ru_ids = set(self.pages["ru"].ids)
        self.assertEqual(en_ids, ru_ids)
        en_headings = [(level, text) for level, text, _ in self.pages["en"].headings]
        ru_headings = [(level, text) for level, text, _ in self.pages["ru"].headings]
        self.assertEqual([level for level, _ in en_headings], [level for level, _ in ru_headings])
        for language, page in self.pages.items():
            nav = page.classes.get("site-nav", [])
            self.assertEqual(len(nav), 1)
            menu = page.classes.get("menu", [])
            self.assertEqual(len(menu), 1)
            active = [anchor for anchor in page.anchors if anchor.get("aria-current") == "page"]
            self.assertEqual(len(active), 1, language)
            self.assertEqual(active[0].get("lang"), language)

    def test_buttons_and_controls(self):
        for language, page in self.pages.items():
            self.assertEqual(len(page.buttons), 2, language)
            labels = {}
            for attrs, text in page.buttons:
                self.assertEqual(attrs.get("type"), "button")
                self.assertIn("hidden", attrs)
                controls = [key for key in attrs if key.startswith("data-")]
                self.assertEqual(len(controls), 1)
                if "data-theme-toggle" in attrs:
                    self.assertEqual(attrs.get("aria-pressed"), "false")
                labels[controls[0]] = text
            self.assertEqual(labels["data-theme-toggle"], BUTTON_LABELS[language]["data-theme-toggle"])
            self.assertEqual(labels["data-handoff-replay"], "Replay animation" if language == "en" else "Повторить анимацию")
            raw = self.texts[language]
        for forbidden in ("data-matrix-toggle", "data-pause-label", "data-play-label", "data-replay-label", "onclick=", "setInterval"):
            self.assertNotIn(forbidden, raw)
        self.assertNotIn("http://", self.js)
        self.assertNotIn("https://", self.js)
        self.assertNotIn("http://", self.css)
        self.assertNotIn("https://", self.css)
        self.assertNotIn("setInterval", self.js)
        self.assertIn("button.hidden = false", self.js)
        self.assertIn("prefers-reduced-motion: reduce", self.css)
        self.assertNotIn("motion-toggle", self.css)

    def test_hero_text_and_matrix_script(self):
        for language, page in self.pages.items():
            heading = page.ids.get("hero-title")
            self.assertIsNotNone(heading)
            self.assertEqual(heading[0], "h1")
            self.assertNotIn("role", heading[1])
            self.assertEqual(self.texts[language].count('<h1 class="sign" id="hero-title">plugin-converter</h1>'), 1)
            canvases = page.classes.get("hero-matrix", [])
            self.assertEqual(len(canvases), 1)
            self.assertEqual(canvases[0][1].get("aria-hidden"), "true")
            self.assertIn("data-matrix-canvas", canvases[0][1])
            self.assertEqual(canvases[0][0], "canvas")
            self.assertNotIn("data-wordmark", self.texts[language])
            self.assertEqual(len(page.classes.get("sign-wrap", [])), 0)
            self.assertEqual(len(page.classes.get("sign-foot", [])), 0)
        self.assertEqual(self.js.count("// rain-core:start"), 1)
        self.assertEqual(self.js.count("// rain-core:end"), 1)
        core = self.js.split("// rain-core:start", 1)[1].split("// rain-core:end", 1)[0]
        for symbol in ("function hash", "function rainValue", "const fract", "const mod", "const step"):
            self.assertIn(symbol, core)
        for token in ("REST", "STILL_TIME", "document."):
            self.assertNotIn(token, core)
        self.assertIn("const LEVELS = [0, 0.25, 0.5, 0.75, 1];", self.js)
        self.assertIn("function quantizeLevel", self.js)
        self.assertIn("rainValue(col, row, cols, rows, time, seed, false)", self.js)
        self.assertIn("quantized = true", self.js)
        self.assertIn("const STILL_TIME = 3.7;", self.js)
        self.assertIn("ResizeObserver", self.js)
        self.assertIn("MutationObserver", self.js)
        self.assertIn("requestAnimationFrame", self.js)
        self.assertIn("visibilitychange", self.js)
        self.assertIn('matchMedia("(prefers-reduced-motion: reduce)")', self.js)
        self.assertIn("--ink", self.js)
        self.assertIn("BASE_ALPHA", self.js)
        self.assertNotIn("fillText", self.js)
        self.assertNotIn("getImageData", self.js)
        self.assertNotIn("OVERLAY", self.js)
        self.assertNotIn("MASK_MIN", self.js)
        self.assertNotIn("FPS = 24", self.js)
        self.assertNotIn("setInterval", self.js)
        self.assertNotIn("has-wordmark", self.js)

    def test_handoff_animation_markup_and_script(self):
        for language, page in self.pages.items():
            self.assertIn("handoff", page.ids, language)
            self.assertEqual(len(page.classes.get("handoff-stage", [])), 1, language)
            self.assertEqual(len(page.classes.get("handoff-scene", [])), 1, language)
            self.assertEqual(len(page.classes.get("finder-window", [])), 1, language)
            self.assertEqual(len(page.classes.get("explorer-window", [])), 1, language)
            self.assertEqual(len(page.classes.get("app-window", [])), 1, language)
            self.assertEqual(len(page.classes.get("handoff-tooltip", [])), 1, language)
            self.assertEqual(len(page.classes.get("handoff-target-file", [])), 1, language)
            self.assertEqual(len(page.classes.get("handoff-ghost", [])), 1, language)
            self.assertEqual(len(page.classes.get("handoff-output", [])), 1, language)
            self.assertEqual(len(page.classes.get("tooltip-formats", [])), 1, language)
            scene = page.classes["handoff-scene"][0][1]
            self.assertEqual(scene.get("role"), "img", language)
            self.assertIn("exampleproject.zip", scene.get("aria-label", ""), language)
            self.assertIn("exampleproject - VST3.zip", scene.get("aria-label", ""), language)
            self.assertIn("macOS Finder", scene.get("aria-label", ""), language)
            self.assertIn("Windows 11 Explorer", scene.get("aria-label", ""), language)
            for code in (".au", ".vst2", ".clap", ".vst3"):
                self.assertIn(code, self.texts[language])
            self.assertIn("exampleproject.zip", self.texts[language])
            self.assertIn("exampleproject - VST3.zip", self.texts[language])
        self.assertIn("data-handoff-stage", self.texts["en"])
        self.assertIn("data-handoff-replay", self.texts["en"])
        self.assertIn("initHandoff", self.js)
        self.assertIn("data-handoff-stage", self.js)
        self.assertIn("prefers-reduced-motion: reduce", self.js)
        self.assertIn("setTimeout", self.js)
        self.assertIn("ResizeObserver", self.js)
        self.assertIn("handoff-flight", self.css)
        self.assertIn("handoff-output-in", self.css)
        self.assertIn("is-armed", self.css)
        self.assertIn(".handoff-replay:focus-visible", self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        self.assertNotIn("handoff", self.js.split("// rain-core:start", 1)[1].split("// rain-core:end", 1)[0])

    def test_css_quality_and_contrast(self):
        css = self.css
        self.assertIsNone(re.search(r"overflow\s*:\s*hidden", css))
        self.assertIsNone(re.search(r"overflow-x\s*:\s*hidden", css))
        self.assertIsNone(re.search(r"outline\s*:\s*(none|0)\b", css))
        self.assertIn(":focus-visible", css)
        self.assertIn("outline: 2px solid var(--accent)", css)
        self.assertIn("outline-offset: 3px", css)
        for selector in ("a[href]", "button", "summary", "label"):
            self.assertIn(selector, css)
        self.assertIn("cursor: pointer", css)
        self.assertIn("cursor: not-allowed", css)
        self.assertNotIn("backdrop-filter", css)
        self.assertIn(".hero-matrix", css)
        self.assertRegex(css, r"\.hero-matrix\s*\{[^}]*max-width:\s*none;[^}]*\}")
        self.assertRegex(css, r"\.hero-matrix\s*\{[^}]*z-index:\s*0;[^}]*\}")
        self.assertRegex(css, r"\.hero-inner\s*\{[^}]*position:\s*relative;[^}]*z-index:\s*1;[^}]*\}")
        self.assertIn("mask-image: linear-gradient", css)
        self.assertNotIn(".sign-matrix", css)
        self.assertNotIn(".sign-wrap", css)
        self.assertNotIn(".sign-word", css)
        self.assertNotIn("has-wordmark", css)
        self.assertIn("--serif:", css)
        self.assertIn("--mono:", css)
        self.assertIn("Georgia", css)
        self.assertIn('--font: "Inter"', css)
        self.assertIn("font-family: var(--serif);", css)
        self.assertIn("font-family: var(--mono);", css)
        self.assertIn(".sign {", css)
        media = re.findall(r"@media\s*\(([^)]*)\)", css)
        self.assertGreaterEqual(len([item for item in media if "max-width" in item]), 3)
        self.assertTrue(any("prefers-reduced-motion" in item for item in media))
        self.assertTrue(any("forced-colors" in item for item in media))
        tokens = parse_tokens(css)
        pairs = [
            (":root", "ink", "paper", 7.0),
            (":root", "muted", "paper", 4.5),
            (":root", "ink", "surface", 7.0),
            (":root", "muted", "surface", 4.5),
            (":root", "accent", "paper", 4.5),
            (":root", "accent-ink", "accent", 4.5),
            (":root", "accent-ink", "ink", 7.0),
            (':root[data-theme="dark"]', "ink", "paper", 7.0),
            (':root[data-theme="dark"]', "muted", "paper", 4.5),
            (':root[data-theme="dark"]', "ink", "surface", 7.0),
            (':root[data-theme="dark"]', "muted", "surface", 4.5),
            (':root[data-theme="dark"]', "accent", "paper", 4.5),
            (':root[data-theme="dark"]', "accent-ink", "accent", 4.5),
            (':root[data-theme="dark"]', "accent-ink", "ink", 7.0),
        ]
        for selector, first, second, minimum in pairs:
            ratio = contrast(tokens[selector][first], tokens[selector][second])
            self.assertGreaterEqual(ratio, minimum, f"{selector} {first}/{second} = {ratio:.2f}")
        self.assertIn("scroll-padding-top", css)
        self.assertIn("min-height: 44px", css)
        self.assertRegex(css, r"\.hero-actions\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\);")
        self.assertRegex(css, r"\.download \.btn\s*\{[^}]*width:\s*16rem;[^}]*")
        self.assertIn("margin-top: auto", css)
        narrow_media = css[css.index("@media (max-width: 54rem)"):css.index("@media (max-width: 46rem)")]
        self.assertIn(".download .btn {\n    width: 100%;", narrow_media)
        self.assertIn(".platform-icon", css)
        self.assertIn(".handoff-stage", css)
        self.assertIn("@keyframes handoff-flight", css)
        self.assertIn('prefers-reduced-motion: reduce', css)
        self.assertNotIn("btn-quiet", css)
        self.assertRegex(css, r"\.lang a\s*\{[^}]*min-width:\s*44px;[^}]*min-height:\s*44px;")
        self.assertRegex(css, r"\.menu nav a\s*\{[^}]*min-height:\s*44px;")
        self.assertRegex(css, r"@media \(max-width: 46rem\)\s*\{\s*html\s*\{\s*scroll-padding-top:\s*10rem;")
        self.assertIn("overflow-wrap: break-word", css)
        self.assertIn(".state-ok", css)
        self.assertIn(".state-wait", css)
        self.assertIn(".state-cond", css)
        self.assertIn(".state-off", css)

    def test_copy_truthfulness(self):
        version_source = (ROOT / "pluginconverter.py").read_text(encoding="utf-8")
        match = re.search(r"^VERSION = '([^']+)'", version_source, flags=re.M)
        self.assertIsNotNone(match)
        version = match.group(1)
        self.assertEqual(version, "1.0.0")
        windows = "https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-windows-x64.zip"
        macos = "https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-macos-arm64.zip"
        for language, text in self.texts.items():
            self.assertIn(version, text)
            self.assertIn(windows, text)
            self.assertIn(macos, text)
        for phrase in REQUIRED_EN:
            self.assertIn(phrase, self.texts["en"], phrase)
        for phrase in REQUIRED_RU:
            self.assertIn(phrase, self.texts["ru"], phrase)
        en_row = re.search(r"<th scope=\"row\">VST3 to AU</th>(.*?)</tr>", self.texts["en"], flags=re.S).group(1)
        self.assertNotIn("Verified", en_row)
        self.assertIn("Conditional", en_row)
        self.assertIn("stays unchanged otherwise", en_row)
        ru_row = re.search(r"<th scope=\"row\">VST3 в AU</th>(.*?)</tr>", self.texts["ru"], flags=re.S).group(1)
        self.assertNotIn("Проверено", ru_row)
        self.assertIn("Условно", ru_row)
        en_clap_row = re.search(r"<th scope=\"row\">VST3 to CLAP</th>(.*?)</tr>", self.texts["en"], flags=re.S).group(1)
        self.assertIn("Verified", en_clap_row)
        ru_clap_row = re.search(r"<th scope=\"row\">VST3 в CLAP</th>(.*?)</tr>", self.texts["ru"], flags=re.S).group(1)
        self.assertIn("Проверено", ru_clap_row)
        for language, text in self.texts.items():
            self.assertNotIn("Подтверждено", text)
        self.assertNotIn("audio-equivalence is proven", self.texts["en"])
        for language, page in self.pages.items():
            external = [anchor["href"] for anchor in page.anchors if anchor.get("href", "").startswith("https://")]
            self.assertTrue(external)
            for href in external:
                self.assertTrue(
                    href.startswith("https://github.com/qo-on/pluginconverter")
                    or href == "https://www.scanrepo.dev/scan/github/qo-on/pluginconverter",
                    href,
                )
            self.assertIn("https://www.scanrepo.dev/scan/github/qo-on/pluginconverter", external)
            self.assertIn("139a78f", self.texts[language])
        self.assertIn("point-in-time heuristic scan, not a guarantee", self.texts["en"])
        self.assertIn("а не гарантия безопасности", self.texts["ru"])

    def test_text_files_clean(self):
        files = [path for path in SITE.rglob("*")
                 if path.is_file() and path.suffix in TEXT_SUFFIXES
                 and not any(part in EXCLUDED_DIRS for part in path.parts)]
        self.assertIn(PAGES["en"], files)
        self.assertIn(PAGES["ru"], files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, f"em dash in {path}")
            self.assertNotIn("saturn", text.casefold(), f"saturn in {path}")
            self.assertNotIn("60fps", text, f"60fps in {path}")
            for phrase in OBSOLETE:
                if phrase in ("prefers-color-scheme",):
                    continue
                self.assertNotIn(phrase, text, f"{phrase} in {path}")

    def test_attribution_and_footer_links(self):
        text = DUBIAS.read_text(encoding="utf-8")
        self.assertIn("MIT License", text)
        self.assertIn("Copyright (c) 2026 xqy2006", text)
        self.assertIn("Permission is hereby granted, free of charge", text)
        self.assertIn("github.com/Ikaleio/dubias", text)
        for language, page in self.pages.items():
            hrefs = [anchor.get("href") for anchor in page.anchors]
            for expected in ("assets/fonts/Inter-LICENSE.txt" if language == "en" else "../assets/fonts/Inter-LICENSE.txt",
                             "assets/THIRD-PARTY-DUBIAS.txt" if language == "en" else "../assets/THIRD-PARTY-DUBIAS.txt"):
                self.assertIn(expected, hrefs, language)
        self.assertIn("adapted from Dubias", self.js.split("\n", 1)[0])

    def test_release_manifest_lists_site_extras(self):
        import build_release

        for name in (
            "site/index.html",
            "site/ru/index.html",
            "site/.nojekyll",
            "site/assets/styles.css",
            "site/assets/site.js",
            "site/assets/desktop-window.png",
            "site/assets/favicon.svg",
            "site/assets/THIRD-PARTY-DUBIAS.txt",
            "site/assets/fonts/inter-latin-wght-normal.woff2",
            "site/assets/fonts/inter-cyrillic-wght-normal.woff2",
            "site/assets/fonts/Inter-LICENSE.txt",
        ):
            self.assertIn(name, build_release.EXTRAS, name)
        self.assertFalse(any("vst2" in name for name in build_release.CORE + build_release.EXTRAS + build_release.TESTS))


if __name__ == "__main__":
    unittest.main()
