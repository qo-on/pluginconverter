import struct
import unittest
from hashlib import sha256

from flp_events import encode_length, events, parse_wrapper, render_stream, wrappers


def variable(tag, payload):
    return bytes([tag]) + encode_length(len(payload)) + payload


def field(key, value):
    return struct.pack("<IQ", key, len(value)) + value


PATH = b"/Mac/Echo.vst3"
STATE = b"\x04\0\0\0FFBS\xff\0" + PATH
VST3 = {
    50: struct.pack("<4I", 7, 0, 0, 0),
    52: bytes.fromhex("33221100554477668899aabbccddeeff"),
    54: b"Echo",
    55: PATH,
    53: STATE,
    901: b"\xff\x00opaque" + PATH,
    56: b"Acme",
}
CLAP = {key: value for key, value in VST3.items() if key != 52}
CLAP.update({50: struct.pack("<4I", 11, 0, 0, 0), 55: b"/Mac/Echo.clap", 58: b"acme.echo"})


def wrapper_payload(fields):
    return struct.pack("<I", 12) + b"".join(field(k, v) for k, v in fields.items())


def wrapper_events(payload, *, named=False):
    return (
        variable(201, "Fruity Wrapper\0".encode("utf-16le"))
        + variable(212, b"\x00")
        + (variable(203, b"Echo") if named else b"")
        + b"\x9bABCD\x80EFGH\x29I"
        + variable(213, payload)
    )


class EventTests(unittest.TestCase):
    def test_event_class_boundaries_and_absolute_offsets(self):
        raw = b"\x00a\x3fb\x40cd\x7fef\x80ghij\xbfklmn\xc0\0\xff\x02op"
        stream = list(events(raw, base=22))
        self.assertEqual([e.tag for e in stream], [0, 63, 64, 127, 128, 191, 192, 255])
        self.assertEqual([e.offset for e in stream], [22, 24, 26, 29, 32, 37, 42, 44])
        self.assertEqual([e.start for e in stream], [23, 25, 27, 30, 33, 38, 44, 46])
        self.assertEqual([e.payload for e in stream], [b"a", b"b", b"cd", b"ef", b"ghij", b"klmn", b"", b"op"])
        self.assertEqual(render_stream(stream, {}), raw)
        for event in stream[:6]:
            with self.subTest(tag=event.tag), self.assertRaises(ValueError):
                event.render(b"")

    def test_uint32_length_encoding(self):
        for size, encoded in (
            (0, b"\0"), (127, b"\x7f"), (128, b"\x80\x01"),
            (16383, b"\xff\x7f"), (16384, b"\x80\x80\x01"),
            (0xFFFFFFFF, b"\xff\xff\xff\xff\x0f"),
        ):
            with self.subTest(size=size):
                self.assertEqual(encode_length(size), encoded)
        for size in (-1, 1 << 32):
            with self.subTest(size=size), self.assertRaises(ValueError):
                encode_length(size)

    def test_invalid_lengths_report_absolute_event_offset(self):
        for length, error in (
            (b"", "Truncated"), (b"\x80", "Truncated"),
            (b"\x80" * 4 + b"\x10", "Oversized"), (b"\x80" * 5 + b"\0", "Oversized"),
        ):
            with self.subTest(length=length), self.assertRaisesRegex(ValueError, f"{error} event length at 24"):
                list(events(b"\x01a\xc0" + length, base=22))

    def test_truncated_payloads(self):
        for raw in (b"\x00", b"\x40a", b"\x80abc", b"\xc0\x03ab", b"\xff\x80\x01" + bytes(127)):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "exceeds FLdt bounds"):
                list(events(raw))

    def test_noncanonical_length_survives_same_size_edit(self):
        raw = b"\xff\x82\x80\x00ab"
        event, = events(raw)
        self.assertEqual(event.payload, b"ab")
        self.assertEqual(event.render(), raw)
        self.assertEqual(event.render(b"cd"), b"\xff\x82\x80\x00cd")
        self.assertEqual(event.render(b"e"), b"\xff\x01e")


class WrapperTests(unittest.TestCase):
    def test_vst3_identity_slot_offsets_and_state(self):
        raw = wrapper_events(wrapper_payload(VST3), named=True) + b"\x62\x02\x01"
        wrapper, = wrappers(list(events(raw, base=22)))
        self.assertEqual(wrapper.event_index, 6)
        self.assertEqual(wrapper.offset, 22 + raw.index(PATH))
        self.assertEqual(wrapper.slot, 258)
        self.assertEqual(wrapper.format, "VST3")
        self.assertEqual(wrapper.identifier, "00112233-4455-6677-8899-AABBCCDDEEFF")
        self.assertEqual(wrapper.fields, VST3)
        metadata = wrapper.metadata()
        self.assertEqual(metadata["state_field_bytes"], len(STATE))
        self.assertEqual(metadata["state_field_sha256"], sha256(STATE).hexdigest())
        self.assertEqual(metadata["state_marker"], "FFBS")
        self.assertEqual(metadata["plugin_id_namespace"], "FL VST3 GUID")

    def test_clap_path_cannot_change_format(self):
        raw = wrapper_events(wrapper_payload(CLAP))
        stream = list(events(raw))
        wrapper, = wrappers(stream)
        self.assertEqual(wrapper.format, "CLAP")
        self.assertEqual(wrapper.identifier, "acme.echo")
        self.assertEqual(wrapper.metadata()["plugin_id_namespace"], "FL CLAP field 58")
        self.assertIsNone(wrapper.slot)
        self.assertEqual(render_stream(stream, {}), raw)
        changed = render_stream(stream, {wrapper.event_index: 'C:/Echo.clap'})
        self.assertEqual(render_stream(list(events(changed)), {wrapper.event_index: wrapper.path}), raw)
        with self.assertRaises(ValueError):
            render_stream(stream, {wrapper.event_index: 'C:/Echo.vst3'})

    def test_invalid_payloads_stay_opaque(self):
        valid = wrapper_payload(VST3)
        invalid = {
            "version": b"\x0b" + valid[1:],
            "short header": valid + bytes(11),
            "short value": valid[:-1],
            "64-bit overflow of remaining data": valid + struct.pack("<IQ", 902, 1 << 32),
            "duplicate path": valid + field(55, PATH),
            "duplicate unknown": valid + field(901, b""),
            "missing state": wrapper_payload({k: v for k, v in VST3.items() if k != 53}),
            "short kind": wrapper_payload(VST3 | {50: b"\x07"}),
            "short GUID": wrapper_payload(VST3 | {52: bytes(15)}),
            "mixed identities": wrapper_payload(VST3 | {58: b"acme.echo"}),
            "wrong extension": wrapper_payload(VST3 | {55: b"Echo.clap"}),
            "invalid UTF-8": wrapper_payload(VST3 | {55: b"\xff.vst3"}),
            "NUL in path": wrapper_payload(VST3 | {55: b"Echo\0.vst3"}),
            "empty CLAP identity": wrapper_payload(CLAP | {58: b""}),
            "NUL in CLAP identity": wrapper_payload(CLAP | {58: b"acme\0.echo"}),
        }
        for reason, payload in invalid.items():
            with self.subTest(reason=reason):
                raw = wrapper_events(payload)
                stream = list(events(raw))
                with self.assertRaises(ValueError):
                    parse_wrapper(stream, 5)
                self.assertEqual(list(wrappers(stream)), [])
                self.assertEqual(render_stream(stream, {}), raw)
                with self.assertRaises(ValueError):
                    render_stream(stream, {5: "C:/Echo.vst3"})

    def test_matching_payload_without_wrapper_context_is_ignored(self):
        payload = wrapper_payload(VST3)
        for raw in (variable(213, payload), wrapper_events(payload).replace(b"F\0r\0", b"X\0r\0")):
            with self.subTest(raw=raw):
                stream = list(events(raw))
                self.assertEqual(list(wrappers(stream)), [])
                with self.assertRaises(ValueError):
                    render_stream(stream, {len(stream) - 1: "C:/Echo.vst3"})

    def test_growth_and_shrink_across_varint_boundary_are_byte_reversible(self):
        fields = VST3 | {53: STATE.ljust(16128, b"\xff")}
        prefix = b"\xff\x81\x00x"
        suffix = b"\x62\x01\x00" + wrapper_events(wrapper_payload(VST3))
        original = prefix + wrapper_events(wrapper_payload(fields)) + suffix
        stream = list(events(original))
        first, second = wrappers(stream)
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(first.event.length_bytes), 2)
        path = "C:/" + "音" * 64 + "/Echo.VST3"
        grown = render_stream(stream, {first.event_index: path})
        expected = wrapper_payload(fields | {55: path.encode("utf-8")})
        self.assertEqual(grown, prefix + wrapper_events(expected) + suffix)
        updated = list(events(grown))
        changed, untouched = wrappers(updated)
        self.assertEqual(len(changed.event.length_bytes), 3)
        self.assertEqual(changed.path, path)
        self.assertEqual(untouched.path, second.path)
        self.assertEqual(render_stream(updated, {changed.event_index: first.path}), original)

    def test_invalid_vst3_targets_are_rejected(self):
        stream = list(events(wrapper_events(wrapper_payload(VST3))))
        for path in ("C:/Echo.clap", "C:/Echo.dll", "C:/Echo\0.vst3"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                render_stream(stream, {5: path})
