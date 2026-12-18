"""Native macOS arm64 probe round-trips: CLAP fixture and a built-in Audio Unit.

These run in the GitHub Actions macOS arm64 matrix (python 3.10/3.12) and are skipped
everywhere else. They exercise the real ctypes probe code, the worker child process
and the transfer builders against a compiled CLAP fixture and, when the runner
exposes one, a built-in CoreAudio Audio Unit.
"""

import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

import au_probe  # noqa: E402
import au_transfer  # noqa: E402
import clap_probe  # noqa: E402
import clap_transfer  # noqa: E402
import flp_events  # noqa: E402
import probe_bundle  # noqa: E402
import vst3_preset  # noqa: E402
import vst3_probe  # noqa: E402
from test_transfer import record  # noqa: E402


MACOS_ARM64 = sys.platform == "darwin" and platform.machine().lower() == "arm64"
VST3_GUID = "00112233-4455-6677-8899-AABBCCDDEEFF"
FIXTURE_ID = "com.pluginconverter.fixture"
SYSTEM_CA = Path("/System/Library/Components/CoreAudio.component")
AU_CANDIDATES = (
    "aufx:dcmp:appl",
    "aufx:lmtr:appl",
    "aufx:mrev:appl",
    "aufx:lpas:appl",
    "aufx:hpas:appl",
    "aufx:peq :appl",
    "aufx:dely:appl",
    "aufx:nbqe:appl",
)


def vst3_source(component):
    fields = {
        1: b"host",
        50: struct.pack("<4I", 7, 0, 0, 0),
        52: UUID(VST3_GUID).bytes_le,
        53: vst3_preset.state_bytes(component, b"", (1, 2, 3)),
        54: b"CI Source",
        55: b"/Library/Audio/Plug-Ins/VST3/CI Source.vst3",
        56: b"Acme",
    }
    wrapper = record(fields)
    assert wrapper.format == "VST3" and wrapper.identifier == VST3_GUID
    return wrapper


@unittest.skipUnless(MACOS_ARM64, "native macOS arm64 probe tests only")
class MacProbeNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="pc-native-"))
        cls.addClassCleanup(shutil.rmtree, cls.work, ignore_errors=True)
        compiler = shutil.which("clang") or shutil.which("cc")
        if not compiler:
            raise unittest.SkipTest("no C compiler available to build the CLAP fixture")
        source = ROOT / "tests" / "native" / "clap_fixture.c"
        fixture = cls.work / "pc_fixture.clap"
        result = subprocess.run(
            [compiler, "-std=c99", "-shared", "-fPIC", "-o", str(fixture), str(source)],
            capture_output=True, text=True, timeout=120)
        if result.returncode != 0:
            raise AssertionError(f"CLAP fixture build failed: {result.stderr}")
        cls.clap = fixture
        script = str(ROOT / "pluginconverter.py")
        patches = [
            patch.object(clap_probe, "_worker_command",
                         lambda: [sys.executable, "-E", "-B", "-S", script, "--clap-worker"]),
            patch.object(au_probe, "_worker_command",
                         lambda: [sys.executable, "-E", "-B", "-S", script, "--au-worker"]),
        ]
        for item in patches:
            item.start()
        cls.addClassCleanup(lambda: [item.stop() for item in patches])

    def test_probe_capabilities_and_arm64_slice(self):
        self.assertTrue(au_probe.capability())
        self.assertTrue(clap_probe.capability())
        self.assertTrue(vst3_probe.capability())
        if SYSTEM_CA.is_dir():
            binary = probe_bundle.binary_for(SYSTEM_CA, "AU", "darwin")
            self.assertIsNotNone(binary)
            self.assertTrue(probe_bundle.check_arch(binary, "arm64"))
        self.assertTrue(probe_bundle.check_arch(sys.executable, "arm64"))

    def test_clap_fixture_descriptor_and_state_round_trip(self):
        state = b"pluginconverter-clap-ci\x00\x01\x02" * 4
        entries = clap_probe.descriptors(self.clap)
        self.assertIn(FIXTURE_ID, [entry.get("id") for entry in entries])
        saved, info = clap_probe.probe(self.clap, "COM.PLUGINCONVERTER.FIXTURE", state)
        self.assertEqual(saved, state)
        self.assertEqual(info["plugin_id"], FIXTURE_ID)
        self.assertEqual(info["name"], "PC Fixture")
        self.assertEqual(info["vendor"], "pluginconverter")
        self.assertEqual(info["state_in_len"], len(state))
        self.assertEqual(info["state_out_len"], len(state))
        with self.assertRaises(ValueError):
            clap_probe.probe(self.clap, "com.example.missing", state)

    def test_clap_worker_readback_and_transfer(self):
        state = b"pluginconverter-clap-transfer\x00\x07" * 6
        self.assertEqual(clap_probe.clap_readback(self.clap, FIXTURE_ID, state), state)
        target = {"format": "CLAP", "identifier": FIXTURE_ID, "name": "PC Fixture",
                  "vendor": "pluginconverter", "role": "Effects"}
        fields, proof = clap_transfer.transfer_vst3_to_clap(vst3_source(state), target, self.clap)
        self.assertEqual(fields[50], struct.pack("<4I", 11, 0, 0, 0))
        self.assertEqual(fields[53], bytes(4) + state)
        self.assertEqual(fields[54], b"PC Fixture")
        self.assertEqual(fields[55], str(self.clap).encode("utf-8"))
        self.assertEqual(fields[56], b"pluginconverter")
        self.assertEqual(fields[58], FIXTURE_ID.encode("utf-8"))
        self.assertEqual(proof["verification"], "installed_clap_state_readback")
        wrapper = record(fields)
        self.assertEqual(wrapper.format, "CLAP")
        self.assertEqual(wrapper.identifier, FIXTURE_ID)

    def test_builtin_audio_unit_classinfo_round_trip_and_transfer(self):
        self.assertTrue(SYSTEM_CA.is_dir(), f"{SYSTEM_CA} is missing")
        found = None
        errors = []
        # CoreAudio's component registry can take a while to come up on a fresh
        # runner; poll for up to 90 seconds before skipping the AU check.
        deadline = time.monotonic() + 90
        while found is None:
            errors = []
            for identifier in AU_CANDIDATES:
                try:
                    template_plist, _template_info = au_probe.read_class_info(SYSTEM_CA, identifier)
                    payload, key = au_probe.extract_au_payload(template_plist)
                    if not payload:
                        raise ValueError("the Audio Unit template has no saved state")
                    # Round-trip the template's own payload: proves AudioToolbox
                    # AudioComponentInstanceNew/GetProperty/SetProperty/serialize on arm64.
                    final_plist, round_info = au_probe.transfer_class_info(SYSTEM_CA, identifier, payload)
                except ValueError as error:
                    errors.append(f"{identifier}: {error}")
                    continue
                if round_info.get("exact_match") is True and au_probe.extract_au_payload(final_plist) == (payload, key):
                    found = (identifier, payload)
                    break
                errors.append(f"{identifier}: round-trip did not return the template payload")
            if found is not None:
                break
            if time.monotonic() >= deadline:
                if errors and all("was not found" in error for error in errors):
                    self.skipTest("the runner exposes no built-in Audio Unit for the ClassInfo round-trip")
                self.fail("no built-in Audio Unit accepted the ClassInfo round-trip: " + "; ".join(errors))
            time.sleep(2)
        identifier, payload = found

        # A foreign payload must either be accepted with exact equality or rejected
        # by the Audio Unit (the runtime fail-closed gate).
        foreign = b"pluginconverter-au-ci\x00\x01\x02" * 3
        try:
            foreign_plist, foreign_info = au_probe.transfer_class_info(SYSTEM_CA, identifier, foreign)
        except ValueError:
            pass
        else:
            self.assertIs(foreign_info.get("exact_match"), True)
            self.assertEqual(au_probe.extract_au_payload(foreign_plist)[0], foreign)

        # Full VST3 -> AU transfer through the worker child using the real plist payload.
        source = vst3_source(payload)
        target = {"format": "AU", "identifier": identifier, "name": "CI AU", "role": "Effects"}
        fields, proof = au_transfer.transfer_vst3_to_au(source, target, SYSTEM_CA)
        self.assertEqual(proof["verification"], "installed_au_classinfo_readback")
        self.assertEqual(sorted(key for key in fields if key >= 50), [50, 52, 53, 54])
        wrapper = record(fields)
        self.assertEqual(wrapper.format, "AU")
        self.assertEqual(wrapper.identifier, identifier)
        _identity, _codes, stored = flp_events.au_state(fields[53])
        self.assertEqual(stored, payload)


if __name__ == "__main__":
    unittest.main()
