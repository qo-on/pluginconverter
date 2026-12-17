"""Reference vectors for the Dubias rain port; runs the extracted JS core with node."""

import json
import math
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SITE_JS = ROOT / "site" / "assets" / "site.js"
COLS = 90
ROWS = 24
TOLERANCE = 1e-9
START = "// rain-core:start"
END = "// rain-core:end"

# (col, row top-down, time seconds, seed, expected raw alpha). cols=90, rows=24.
VECTORS = (
    (2, 22, 0.0, 0.0, 1.0),
    (0, 0, 0.0, 7.25, 1.0),
    (2, 19, 0.0, 0.0, 0.291097700),
    (0, 0, 0.37, 7.25, 0.307977481),
    (2, 9, 1.23, 63.9, 0.064416999),
    (0, 17, 3.7, 0.0, 0.0),
    (0, 0, 0.0, 0.0, 0.0),
    (0, 0, 3.7, 0.0, 0.0),
    (0, 21, 3.7, 0.0, 1.0),
    (0, 16, 3.7, 0.0, 0.085179995),
    (0, 9, 12.5, 63.9, 0.054861790),
    (0, 7, 1.23, 7.25, 1.0),
)


def extract_core():
    source = SITE_JS.read_text(encoding="utf-8")
    if source.count(START) != 1 or source.count(END) != 1:
        raise AssertionError("site/assets/site.js must contain exactly one rain-core marker pair")
    start = source.index(START) + len(START)
    end = source.index(END)
    if end <= start:
        raise AssertionError("rain-core markers are out of order")
    return source[start:end]


def python_fract(value):
    return value - math.floor(value)


def python_mod(value, divisor):
    return value - divisor * math.floor(value / divisor)


def python_step(edge, value):
    return 0.0 if value < edge else 1.0


def python_hash(px, py, seed):
    a = python_fract((px + seed) * 0.1031)
    b = python_fract((py + seed) * 0.1031)
    c = a
    d = a * (b + 33.33) + b * (c + 33.33) + c * (a + 33.33)
    a += d
    b += d
    c += d
    return python_fract((a + b) * c)


def python_rain_value(col, row, cols, rows, time, seed):
    t = math.floor(time * 20) / 20
    h = python_hash(col, 7, seed)
    length = 3 + math.floor(python_hash(col, 11, seed) * 8)
    span = rows + length * 2
    travel = t * (5 + h * 9) + h * 50
    d = python_mod(travel, span) - length - row
    active = python_step(0.45, python_hash(col, math.floor(travel / span), seed))
    trail = python_step(0, d) * python_step(d, length) * (1 - d / (length + 1))
    k = math.floor(t * 9)
    glyph = python_step(0.3, python_hash(col + k * 3, (rows - 1 - row) + k, seed))
    lead = python_step(0, d) * (1 - python_step(1, d))
    return min(max(active * max(trail * trail * glyph * 0.8, lead), 0), 1)


class RainPortTests(unittest.TestCase):
    def test_python_reference_matches_the_recorded_vectors(self):
        for col, row, time, seed, expected in VECTORS:
            value = python_rain_value(col, row, COLS, ROWS, time, seed)
            self.assertAlmostEqual(value, expected, delta=TOLERANCE,
                                   msg=(col, row, time, seed))

    def test_extracted_js_core_matches_vectors_and_python_reference(self):
        core = extract_core()
        self.assertIn("function rainValue", core)
        self.assertIn("function hash", core)
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed; the JS rain core could not be executed here")
        vectors = json.dumps([[col, row, time, seed] for col, row, time, seed, _ in VECTORS])
        harness = (
            core
            + "\nconst vectors = " + vectors + ";\n"
            + "const cols = " + str(COLS) + ", rows = " + str(ROWS) + ";\n"
            + "const out = vectors.map(([col, row, time, seed]) => rainValue(col, row, cols, rows, time, seed));\n"
            + "process.stdout.write(JSON.stringify(out));\n"
        )
        completed = subprocess.run([node], input=harness, text=True, capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        values = json.loads(completed.stdout)
        self.assertEqual(len(values), len(VECTORS))
        for (col, row, time, seed, expected), value in zip(VECTORS, values):
            self.assertAlmostEqual(value, expected, delta=TOLERANCE, msg=(col, row, time, seed))
            reference = python_rain_value(col, row, COLS, ROWS, time, seed)
            self.assertAlmostEqual(value, reference, delta=TOLERANCE, msg=(col, row, time, seed))

    def test_core_markers_and_rest_floor_are_outside_the_core(self):
        core = extract_core()
        self.assertNotIn("REST", core)
        self.assertNotIn("STILL_TIME", core)
        self.assertNotIn("document.", core)
        source = SITE_JS.read_text(encoding="utf-8")
        self.assertIn("STILL_TIME = 3.7", source)
        self.assertNotIn("FPS = 24", source)
        self.assertNotIn("REST =", source)
        self.assertIn("const LEVELS = [0, 0.25, 0.5, 0.75, 1];", source)
        self.assertIn("function quantizeLevel", source)
        self.assertIn("rainValue(col, row, cols, rows, time, seed, false)", source)
        self.assertIn("requestAnimationFrame", source)
        self.assertNotIn("has-wordmark", source)

    def test_js_smooth_mode_and_four_levels(self):
        core = extract_core()
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed; the JS rain core could not be executed here")
        harness = (
            core
            + "\nconst levels = [0, 0.25, 0.5, 0.75, 1];\n"
            + "function quantizeLevel(value) {\n"
            + "  const clamped = Math.min(1, Math.max(0, value));\n"
            + "  return levels[Math.round(clamped * 4)];\n"
            + "}\n"
            + "const exact = rainValue(2, 19, 90, 24, 0, 0);\n"
            + "const smoothA = rainValue(2, 19, 90, 24, 0.004, 0, false);\n"
            + "const smoothB = rainValue(2, 19, 90, 24, 0.004, 0, true);\n"
            + "const quantized = [0, 0.1, 0.13, 0.37, 0.38, 0.62, 0.63, 0.88, 1].map(quantizeLevel);\n"
            + "process.stdout.write(JSON.stringify({ exact, smoothA, smoothB, quantized }));\n"
        )
        completed = subprocess.run([node], input=harness, text=True, capture_output=True, timeout=120)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = json.loads(completed.stdout)
        self.assertAlmostEqual(data["exact"], 0.291097700, delta=TOLERANCE)
        # The smooth mode does not snap time to the 20 fps step used by the reference vectors.
        self.assertNotAlmostEqual(data["smoothA"], data["exact"], delta=1e-6)
        self.assertAlmostEqual(data["smoothB"], data["exact"], delta=TOLERANCE)
        self.assertEqual(data["quantized"], [0, 0, 0.25, 0.25, 0.5, 0.5, 0.75, 1, 1])


if __name__ == "__main__":
    unittest.main()
