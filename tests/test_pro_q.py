from dataclasses import replace
import struct
import unittest
from unittest.mock import patch

from flp_events import events, wrappers
from preset_transfer import PRO_Q_CID, pro_q_fields
from test_flp_events import CLAP, wrapper_events, wrapper_payload
from vst3_preset import _sections


def counted(value):
    return struct.pack('<I', len(value)) + value


def parse(fields):
    wrapper, = wrappers(list(events(wrapper_events(wrapper_payload(fields)))))
    return wrapper


class ProQTests(unittest.TestCase):
    def setUp(self):
        self.path = '/Plugins/Pro-Q 4.vst3'
        self.component = struct.pack('<4sII600f', b'FFBS', 1, 600, *(i / 602 for i in range(600)))
        self.labels = (struct.pack('<4sI', b'FQ4p', 3) + counted(b'Bass EQ') + struct.pack('<II', 4, 2)
                       + counted('Bäss'.encode()) + bytes(4))
        self.metadata = (struct.pack('<4sII', b'CuSV', 1, 2) + counted(b'key') + counted(b'value')
                         + counted(b'notes') + counted(b''))
        self.state = bytes(4) + self.component + self.labels + self.metadata
        self.source = parse(CLAP | {53: self.state, 54: b'Pro-Q 4', 55: b'/Plugins/Pro-Q 4.clap',
                                    56: b'FabFilter', 58: b'com.FabFilter.Pro-Q.4'})

    def test_offline_conversion_preserves_all_values_labels_and_metadata(self):
        with patch('preset_transfer.readback', side_effect=AssertionError('Unexpected plugin load')):
            result = parse(pro_q_fields(self.source, self.path))
        self.assertEqual(result.path, self.path)
        self.assertEqual(result.format, 'VST3')
        self.assertEqual(result.identifier, 'ED57BD72-5C60-467E-A64D-D2F400758B6F')
        self.assertEqual(result.identifier, PRO_Q_CID)
        self.assertEqual(result.fields[54], b'FabFilter Pro-Q 4')
        self.assertEqual(result.fields[901], self.source.fields[901])
        self.assertNotIn(58, result.fields)
        state = result.fields[53]
        comp, cont, count = _sections(state)
        self.assertEqual(comp, self.component + struct.pack('<4sII', b'FFpr', 1, 0))
        self.assertEqual(cont, self.labels + self.metadata + b'FFed' + bytes(8))
        self.assertEqual(self.source.fields[53], bytes(4) + bytes(comp[:-12]) + bytes(cont[:-12]))
        self.assertEqual(count, 737)
        self.assertEqual(struct.unpack_from('<738I', state, len(state) - 738 * 4),
                         (737, *range(600), *range(0x40000000, 0x40000089)))

    def test_mismatched_plugin_format_flags_and_path_are_rejected(self):
        for change in ({54: b'Pro-Q 3'}, {56: b'Other'}, {58: b'other.id'}, {50: bytes(16)},
                       {52: bytes(16)}, {50: struct.pack('<4I', 11, 0, 1, 0)}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                pro_q_fields(replace(self.source, fields=self.source.fields | change), self.path)
        for path in (self.path + '.clap', 'a\0b.vst3'):
            with self.assertRaises(ValueError):
                pro_q_fields(self.source, path)

    def test_bad_headers_and_nonfinite_values_are_rejected(self):
        for position, value in ((0, 1), (4, 0), (8, 2), (12, 599), (16, 0x7fc00000),
                                (16 + 599 * 4, 0x7f800000)):
            state = self.state[:position] + struct.pack('<I', value) + self.state[position + 4:]
            with self.subTest(position=position), self.assertRaises(ValueError):
                pro_q_fields(parse(self.source.fields | {53: state}), self.path)

    def test_controller_framing_and_metadata_must_be_complete(self):
        controller = self.labels + self.metadata
        bad = [controller[:size] for size in range(len(controller))]
        bad += [controller + b'!', controller.replace(b'FQ4p', b'FQ4x'),
                controller[:4] + bytes(4) + controller[8:], controller[:8] + b'\xff' * 4 + controller[12:],
                self.labels[:-4] + struct.pack('<I', 1) + self.metadata,
                self.labels + b'CuSV' + bytes(4) + self.metadata[8:],
                self.labels + self.metadata[:8] + b'\xff' * 4 + self.metadata[12:],
                self.labels + self.metadata[:-4] + b'\xff' * 4]
        for index, tail in enumerate(bad):
            with self.subTest(case=index), self.assertRaises(ValueError):
                state = bytes(4) + self.component + tail
                pro_q_fields(parse(self.source.fields | {53: state}), self.path)
