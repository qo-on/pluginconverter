import struct
import unittest
from dataclasses import replace
from hashlib import sha256

from flp_events import events, wrappers
from test_flp_events import CLAP, VST3, field, wrapper_events, wrapper_payload
from vst3_preset import export_vst3


HEADER = struct.pack('<5I60x', 1, 1, 64, 0, 1)
COMPONENT = b'\0\xffList\x80Comp\0'
CONTROLLER = b'Cont\0\xfe\0'
PARAMETERS = field(4, struct.pack('<3I', 2, 0x80000001, 994))
STATE = HEADER + field(3, COMPONENT) + field(2, CONTROLLER) + PARAMETERS


def record(state=STATE, fields=VST3):
    raw = wrapper_events(wrapper_payload(fields | {53: state}))
    wrapper, = wrappers(list(events(raw)))
    return wrapper


class Vst3PresetTests(unittest.TestCase):
    def test_class_id_directory_and_opaque_bytes(self):
        wrapper = record()
        preset, receipt = export_vst3(wrapper)
        self.assertEqual(preset[:8], b'VST3\x01\0\0\0')
        self.assertEqual(preset[8:40], b'00112233445566778899AABBCCDDEEFF')
        directory, = struct.unpack_from('<Q', preset, 40)
        self.assertEqual(preset[48:directory], COMPONENT + CONTROLLER)
        self.assertEqual(preset[directory:directory+8], b'List\x02\0\0\0')
        self.assertEqual(list(struct.iter_unpack('<4sQQ', preset[directory+8:])), [
            (b'Comp', 48, len(COMPONENT)),
            (b'Cont', 48 + len(COMPONENT), len(CONTROLLER)),
        ])
        self.assertEqual(wrapper.fields[53], STATE)
        self.assertEqual(receipt['vst3_cid'], preset[8:40].decode('ascii'))
        self.assertEqual(receipt['parameter_count'], 2)
        self.assertEqual(receipt['component_bytes'], len(COMPONENT))
        self.assertEqual(receipt['controller_bytes'], len(CONTROLLER))
        self.assertEqual(receipt['host_validation'], 'not_run')
        for key, data in [('preset', preset), ('state_field', STATE),
                          ('component', COMPONENT), ('controller', CONTROLLER)]:
            self.assertEqual(receipt[key + '_sha256'], sha256(data).hexdigest())

    def test_missing_and_empty_controller_have_one_chunk(self):
        for controller in (b'', field(2, b'')):
            with self.subTest(controller=controller):
                state = HEADER + field(3, b'a') + controller + field(4, bytes(4))
                preset, receipt = export_vst3(record(state))
                self.assertEqual(struct.unpack_from('<Q', preset, 40), (49,))
                self.assertEqual(preset[48:], b'a' + struct.pack('<4sI4sQQ', b'List', 1, b'Comp', 48, 1))
                self.assertEqual(receipt['parameter_count'], 0)
                self.assertEqual(receipt['controller_bytes'], 0)
                self.assertIsNone(receipt['controller_sha256'])

    def test_class_identity(self):
        wrapper = record()
        nil = replace(wrapper, fields=wrapper.fields | {52: bytes(16)},
                      identifier='00000000-0000-0000-0000-000000000000')
        for invalid in (record(fields=CLAP), nil,
                        replace(wrapper, event=replace(wrapper.event, payload=b'\x08\0\0\0')),
                        replace(wrapper, identifier='FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF'),
                        replace(wrapper, fields=VST3 | {52: bytes(15), 53: STATE}),
                        replace(wrapper, fields=VST3 | {51: b'ABCD', 53: STATE}),
                        replace(wrapper, fields=VST3 | {58: b'other', 53: STATE})):
            with self.subTest(identifier=invalid.identifier), self.assertRaises(ValueError):
                export_vst3(invalid)

    def test_every_truncation_is_rejected(self):
        for end in range(len(STATE)):
            with self.subTest(end=end), self.assertRaises(ValueError):
                export_vst3(record(STATE[:end]))

    def test_invalid_state_envelope(self):
        for state in (
            b'\x02' + STATE[1:], STATE[:79] + b'\x01' + STATE[80:],
            HEADER + PARAMETERS, HEADER + field(3, b'') + PARAMETERS,
            HEADER + PARAMETERS + field(3, COMPONENT),
            HEADER + struct.pack('<IQ', 3, 2**64 - 1),
            STATE + b'x', STATE + field(99, b''), STATE + field(99, b'unknown'),
            STATE + field(3, b'other'), STATE + field(2, b''), STATE + PARAMETERS,
        ):
            with self.subTest(state=state), self.assertRaises(ValueError):
                export_vst3(record(state))

    def test_parameter_table_requires_exact_count(self):
        for table in (b'', bytes(3), bytes(5), bytes(8), struct.pack('<I', 0xffffffff),
                      struct.pack('<II', 2, 1)):
            with self.subTest(table=table), self.assertRaises(ValueError):
                export_vst3(record(HEADER + field(3, COMPONENT) + field(4, table)))
