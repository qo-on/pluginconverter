import struct
import unittest
from uuid import UUID

from flp_events import events, mixer_hints, waves_product, wrappers
from test_flp_events import VST3, field, variable, wrapper_events, wrapper_payload


XML = (
    b'<PresetChunkXMLTree version="3"><Preset><PresetHeader>'
    b'<PluginName><![CDATA[Echo & Delay]]></PluginName>'
    b'<PluginSubComp>ECH1</PluginSubComp><PluginVersion>2.1</PluginVersion>'
    b'</PresetHeader></Preset></PresetChunkXMLTree>'
)


def waves_state(xml=XML):
    prefix = struct.pack("<5I", 1, 1, 64, 0, 1).ljust(80, b"\0")
    header = struct.pack(">III4s4sI4s", len(xml) + 28, 3, 1, b"ECH1", b"setA", len(xml), b"XPst")
    return prefix + field(3, header + xml)


def product(state, code=b"ECH1"):
    cid = UUID(bytes=b"VST" + code + bytes(9)).bytes_le
    fields = VST3 | {52: cid, 53: state, 54: b"WaveShell-VST3", 56: b"Waves"}
    wrapper, = wrappers(list(events(wrapper_events(wrapper_payload(fields)))))
    return waves_product(wrapper)


class WavesProductTests(unittest.TestCase):
    def test_cdata_name_and_matching_ids(self):
        self.assertEqual(product(waves_state()), {
            "name": "Echo & Delay", "subcomponent": "ECH1", "version": "2.1",
        })

    def test_mismatched_cid_or_xml_subcomponent(self):
        self.assertIsNone(product(waves_state(), code=b"ECH2"))
        self.assertIsNone(product(waves_state(XML.replace(b"ECH1", b"ECH2"))))

    def test_malformed_state_or_header(self):
        state = waves_state()
        version = b"<PluginVersion>2.1</PluginVersion>"
        for reason, data in {
            "short header": state[:119],
            "truncated payload": state[:-1],
            "wrong marker": state.replace(b"XPst", b"XXXX"),
            "invalid XML": waves_state(XML[:-1]),
            "invalid UTF-8": waves_state(XML.replace(b"Echo", b"\xff")),
            "duplicate version": waves_state(XML.replace(version, version * 2)),
        }.items():
            with self.subTest(reason=reason):
                self.assertIsNone(product(data))


def mixer_stream(track=1, slot=2, trailing_slot=2):
    inserts = variable(236, b"") + variable(204, "Vocals\0".encode("utf-16le")) + variable(236, b"")
    raw = wrapper_events(wrapper_payload(VST3), named=True)
    header = struct.pack("<II44x", track, slot)
    raw = raw.replace(variable(212, b"\0"), variable(212, header), 1)
    return list(events(inserts + raw + struct.pack("<BH", 98, trailing_slot)))


class MixerHintsTests(unittest.TestCase):
    def test_insert_name_and_one_based_slot(self):
        stream = mixer_stream()
        wrapper, = wrappers(stream)
        self.assertEqual(mixer_hints(stream, [wrapper]), {
            wrapper.event_index: {"insert_index": 1, "insert_name": "Vocals", "slot_number": 3},
        })

    def test_inconsistent_or_out_of_range_slot_and_insert(self):
        for options in ({"trailing_slot": 3}, {"slot": 10, "trailing_slot": 10}, {"track": 0}):
            with self.subTest(**options):
                stream = mixer_stream(**options)
                wrapper, = wrappers(stream)
                self.assertEqual(mixer_hints(stream, [wrapper]), {})
