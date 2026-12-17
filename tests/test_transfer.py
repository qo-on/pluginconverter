from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import flp_events
import preset_transfer as transfer
from test_flp_events import CLAP, VST3, field, wrapper_events, wrapper_payload


PATH = 'C:/Plug-ins/Écho.vst3'
CID = '00112233-4455-6677-8899-AABBCCDDEEFF'
RAW = b'\x00\xffEcho\x00preset\x01'
HOST = {1: bytes(20), 2: b'source host', 30: bytes(16), 31: bytes(24), 32: bytes(12)}
SOURCE = {k: v for k, v in CLAP.items() if k != 901} | HOST | {53: bytes(4) + RAW}
TARGET = {k: v for k, v in VST3.items() if k not in (53, 901)} | {54: b'Acme Echo'}
FF_PARAMS = struct.pack('<4sII2f', b'FFBS', 1, 2, 0.25, -0.75)
FF_META = struct.pack('<4sII', b'FS2a', 3, 4) + b'Test'
CONTAINER_COMP = b'container processor state\0\xff'
CONTAINER_CONT = b'container controller state\0'
CONTAINER_INFO = (b'<?xml version="1.0" encoding="UTF-8"?>'
                  b'<MetaInfo><Attribute id="PlugInName" type="string" value="Acme Echo"/>'
                  b'<Attribute id="PlugInVendor" type="string" value="Acme"/></MetaInfo>')


def record(fields):
    payload = wrapper_payload(fields)
    if 53 not in fields:
        payload = struct.pack('<I', 8) + payload[4:]
    wrapper, = flp_events.wrappers(list(flp_events.events(wrapper_events(payload))))
    return wrapper


def frames(*parts):
    return b''.join(struct.pack('<I', len(part)) + part for part in parts)


def preset_container(chunks=None, cid=CID.replace('-', ''), version=1, trailing=b''):
    chunks = chunks if chunks is not None else [(b'Comp', CONTAINER_COMP),
                                                (b'Cont', CONTAINER_CONT),
                                                (b'Info', CONTAINER_INFO)]
    offset = 48
    body = bytearray()
    entries = []
    for kind, data in chunks:
        entries.append(struct.pack('<4sQQ', kind, offset, len(data)))
        body.extend(data)
        offset += len(data)
    directory = offset
    listing = b'List' + struct.pack('<I', len(entries)) + b''.join(entries)
    return struct.pack('<4sI32sQ', b'VST3', version, cid.encode('ascii'), directory) + body + listing + trailing


class WorkerTests(unittest.TestCase):
    def setUp(self):
        capability = patch('vst3_probe.capability', return_value=True)
        capability.start()
        self.addCleanup(capability.stop)

    def test_bundled_worker_uses_its_own_writable_temp_directory(self):
        folders = []

        def run(command, *, env, cwd, stdout, **kwargs):
            self.assertEqual(command, [sys.executable, '--vst3-worker'])
            self.assertEqual({env[k] for k in ('TEMP', 'TMP', 'TMPDIR')}, {cwd})
            folders.append(Path(cwd))
            (Path(cwd) / 'plugin.tmp').write_bytes(b'test')
            stdout.write(frames(RAW, b'', struct.pack('<I', 42)))
            return 0

        original = os.environ.copy()
        with (patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'platform', 'win32'),
              patch.dict(sys.modules, {'worker_desktop': SimpleNamespace(run_isolated=run)})):
            for _ in range(2):
                self.assertEqual(transfer.readback(PATH, transfer.AUTO_TUNE_CID, RAW, b''), (RAW, b'', [42]))
                self.assertFalse(folders[-1].exists())
        self.assertNotEqual(*folders)
        self.assertEqual(os.environ.copy(), original)

    def test_no_writable_directory_prevents_plugin_launch(self):
        with (patch.object(sys, 'platform', 'win32'), patch.object(transfer.subprocess, 'run') as run,
              patch.object(transfer.tempfile, 'TemporaryDirectory', side_effect=PermissionError),
              self.assertRaises(PermissionError)):
            transfer.readback(PATH, CID, RAW, b'')
        run.assert_not_called()

    def run_worker(self, request, probe):
        stdin, stdout = BytesIO(request), BytesIO()
        with (patch.dict(sys.modules, {'vst3_probe': SimpleNamespace(probe=probe)}),
              patch.object(sys, 'stdin', SimpleNamespace(buffer=stdin)),
              patch.object(sys, 'stdout', SimpleNamespace(buffer=stdout)),
              patch.object(sys, 'stderr', StringIO())):
            status = transfer.worker()
        return status, stdout.getvalue()

    def test_worker_binary_frames_and_unsigned_parameter_ids(self):
        probe = Mock(return_value=(RAW, b'controls', [0, 0x80000001]))
        request = frames(json.dumps([PATH, CID]).encode(), RAW, b'')
        expected = frames(RAW, b'controls', struct.pack('<II', 0, 0x80000001))
        self.assertEqual(self.run_worker(request, probe), (0, expected))
        probe.assert_called_once_with(PATH, CID, RAW, b'')

    def test_bad_request_is_rejected_before_probe(self):
        header = frames(json.dumps([PATH, CID]).encode())
        probe = Mock()
        for request in (b'', b'\x01\x00', frames(b'bad json'), frames(b'[]'),
                        header + struct.pack('<I', transfer.LIMIT + 1),
                        header + frames(RAW, b'control')[:-1]):
            with self.subTest(request=request):
                self.assertEqual(self.run_worker(request, probe), (2, b''))
        probe.assert_not_called()

    def test_write_rejects_oversize_before_writing_header(self):
        stream = BytesIO()
        with patch.object(transfer, 'LIMIT', 4), self.assertRaises(ValueError):
            transfer._write_payload(stream, b'12345')
        self.assertEqual(stream.getvalue(), b'')

    def readback(self, response, status=0):
        def run(command, *, stdin, stdout, **kwargs):
            self.assertEqual(command[-1], '--vst3-worker')
            self.assertEqual(json.loads(transfer._read_payload(stdin)), [PATH, CID])
            self.assertEqual(stdin.read(), frames(RAW, b''))
            if isinstance(response, Exception):
                raise response
            stdout.write(response)
            return subprocess.CompletedProcess(command, status)

        with (patch.object(sys, 'platform', 'win32'),
              patch.object(transfer.tempfile, 'TemporaryFile', side_effect=lambda **kwargs: BytesIO()),
              patch.object(transfer.subprocess, 'run', side_effect=run)):
            return transfer.readback(PATH, CID, RAW, b'')

    def test_readback_checks_response_framing_and_parameter_count(self):
        valid = frames(RAW, b'', struct.pack('<II', 42, 0x80000000))
        self.assertEqual(self.readback(valid), (RAW, b'', [42, 0x80000000]))
        for response in (valid[:-1], valid + b'extra', frames(RAW, b'', b'\x01'),
                         frames(RAW, b'', bytes(65537 * 4)), struct.pack('<I', transfer.LIMIT + 1)):
            with self.subTest(size=len(response)), self.assertRaises(ValueError):
                self.readback(response)

    def test_worker_failure_and_timeout_reject_readback(self):
        with self.assertRaisesRegex(ValueError, 'failed'):
            self.readback(frames(RAW, b'', b''), status=2)
        with self.assertRaisesRegex(ValueError, 'timed out'):
            self.readback(subprocess.TimeoutExpired('probe', 20))


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.source, self.target = record(SOURCE), record(TARGET)
        readback = patch.object(transfer, 'readback')
        self.readback = readback.start()
        self.addCleanup(readback.stop)

    def test_processor_data_strips_only_the_clap_header(self):
        self.assertEqual(transfer.processor_data(self.source), RAW)
        for state in (b'', bytes(3), bytes(4), b'\x01\0\0\0' + RAW):
            with self.subTest(state=state), self.assertRaises(ValueError):
                transfer.processor_data(record(SOURCE | {53: state}))
        with patch.object(transfer, 'LIMIT', len(RAW) - 1), self.assertRaises(ValueError):
            transfer.processor_data(self.source)
        with self.assertRaises(ValueError):
            transfer.processor_data(self.target)

    def test_exact_and_juce_readback_preserve_host_and_parameter_order(self):
        for comp in (RAW, RAW + bytes(16) + b'JUCEPrivateData'):
            with self.subTest(comp=comp):
                self.readback.reset_mock()
                self.readback.return_value = comp, b'', [0x80000000, 42, 0]
                fields, receipt = transfer.transfer(self.source, self.target, PATH)
                self.readback.assert_called_once_with(PATH, CID, RAW, b'')
                table = struct.pack('<4I', 3, 0x80000000, 42, 0)
                state = struct.pack('<5I60x', 1, 1, 64, 0, 1) + field(3, comp) + field(4, table)
                self.assertEqual(fields, HOST | TARGET | {55: PATH.encode(), 53: state})
                self.assertEqual(record(fields).identifier, CID)
                self.assertEqual(receipt['processor_sha256'], sha256(RAW).hexdigest())
                self.assertEqual(receipt['target_cid'], CID)
                self.assertEqual(receipt['parameter_count'], 3)
                self.assertEqual(receipt['verification'], 'installed_vst3_state_readback')
                self.assertEqual(self.source.fields, SOURCE)
                self.assertEqual(self.target.fields, TARGET)

    def test_ffbs_requires_both_sections_to_match(self):
        source = record(SOURCE | {53: bytes(4) + FF_PARAMS + FF_META})
        comp = FF_PARAMS + struct.pack('<4sII', b'FFpr', 1, 0)
        cont = FF_META + struct.pack('<4sII', b'FFed', 0, 0)
        self.readback.return_value = comp, cont, [1, 2]
        fields, receipt = transfer.transfer(source, self.target, PATH)
        self.readback.assert_called_once_with(PATH, CID, comp, cont)
        self.assertEqual(fields[53][80:], field(3, comp) + field(2, cont) + field(4, struct.pack('<3I', 2, 1, 2)))
        self.assertEqual(receipt['processor_sha256'], sha256(FF_PARAMS + FF_META).hexdigest())
        for changed in ((comp[:-1], cont), (comp, cont[:-1]), (comp, b''), (comp, cont.replace(b'Test', b'Edit'))):
            self.readback.return_value = *changed, [1, 2]
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                transfer.transfer(source, self.target, PATH)

    def test_self_contained_vst3_preset_matches_cid_and_exact_streams(self):
        container = preset_container()
        parsed = transfer.parse_vst3_preset(container, CID)
        self.assertEqual(parsed, {'cid': CID.replace('-', ''), 'component': CONTAINER_COMP,
                                  'controller': CONTAINER_CONT,
                                  'metadata': {'PlugInName': 'Acme Echo', 'PlugInVendor': 'Acme'},
                                  'metadata_types': {'PlugInName': 'string', 'PlugInVendor': 'string'}})
        self.assertTrue(transfer.has_vst3_preset(container))
        source = record(SOURCE | {53: bytes(4) + container})
        self.readback.return_value = CONTAINER_COMP, CONTAINER_CONT, [1, 2]
        fields, receipt = transfer.transfer(source, self.target, PATH)
        self.readback.assert_called_once_with(PATH, CID, CONTAINER_COMP, CONTAINER_CONT)
        self.assertEqual(transfer.vst3_preset._sections(fields[53])[:2],
                         (CONTAINER_COMP, CONTAINER_CONT))
        self.assertEqual(receipt['verification'], 'installed_vst3_state_readback')

    def test_vst3_preset_rejects_wrong_target_and_invalid_header_or_cid(self):
        valid = preset_container()
        cases = (
            (preset_container(cid='0' * 32), CID),
            (preset_container(cid='Z' * 32), None),
            (preset_container(version=2), None),
            (valid[:47], None),
            (b'other' + valid[5:], None),
        )
        for container, expected in cases:
            with self.subTest(prefix=container[:8], cid=container[8:40]), self.assertRaises(ValueError):
                transfer.parse_vst3_preset(container, expected)
        with self.assertRaisesRegex(ValueError, 'class ID'):
            transfer.parse_vst3_preset(valid, 'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF')
        with self.assertRaises(ValueError):
            transfer.parse_vst3_preset(valid, 'not a class ID')

    def test_vst3_preset_rejects_unknown_program_duplicate_and_missing_chunks(self):
        for chunks in (
                [(b'Comp', CONTAINER_COMP), (b'Prog', b'hidden program state')],
                [(b'Comp', CONTAINER_COMP), (b'Other', b'unknown contents')],
                [(b'Comp', CONTAINER_COMP), (b'Comp', b'duplicate component')],
                [(b'Cont', CONTAINER_CONT)],
                [(b'Comp', b'')],
                [(b'Comp', CONTAINER_COMP), (b'Meta', b'')]):
            container = preset_container(chunks=chunks)
            with self.subTest(chunks=chunks), self.assertRaises(ValueError):
                transfer.parse_vst3_preset(container)

    def test_vst3_preset_rejects_overlaps_gaps_bad_bounds_and_trailing_bytes(self):
        valid = preset_container()
        directory, = struct.unpack_from('<Q', valid, 40)
        entries = directory + 8
        invalid = []
        changed = bytearray(valid)
        struct.pack_into('<Q', changed, entries + 20 + 4, 48)  # Cont overlaps Comp.
        invalid.append(bytes(changed))
        changed = bytearray(valid)
        struct.pack_into('<Q', changed, entries + 20 + 4, 48 + len(CONTAINER_COMP) + 1)
        invalid.append(bytes(changed))
        changed = bytearray(valid)
        struct.pack_into('<Q', changed, entries + 4, directory + 1)  # Chunk begins past the directory.
        invalid.append(bytes(changed))
        changed = bytearray(valid)
        struct.pack_into('<Q', changed, 40, len(valid) - 4)  # Truncated directory.
        invalid.append(bytes(changed))
        invalid.append(valid + b'unlisted trailing data')
        for container in invalid:
            with self.subTest(container=container[-24:]), self.assertRaises(ValueError):
                transfer.parse_vst3_preset(container)

    def test_vst3_preset_metadata_must_be_well_formed_and_state_free(self):
        for metadata in (b'<MetaInfo><Attribute>', b'<!DOCTYPE x><MetaInfo/>',
                         b'<Other/>', b'<MetaInfo><State>hidden</State></MetaInfo>',
                         b'<MetaInfo><Attribute id="x" type="string" value="1"/>'
                         b'<Attribute id="x" type="string" value="2"/></MetaInfo>',
                         b'<MetaInfo><Attribute id="x" value="1"/></MetaInfo>',
                         b'<MetaInfo><Attribute id="x" type="string" value="1">hidden</Attribute></MetaInfo>'):
            container = preset_container([(b'Comp', CONTAINER_COMP), (b'Info', metadata)])
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                transfer.parse_vst3_preset(container)

    def test_vst3_preset_allows_absent_or_empty_controller(self):
        for chunks in ([(b'Comp', CONTAINER_COMP)],
                       [(b'Comp', CONTAINER_COMP), (b'Cont', b'')]):
            parsed = transfer.parse_vst3_preset(preset_container(chunks=chunks))
            self.assertEqual(parsed['component'], CONTAINER_COMP)
            self.assertEqual(parsed['controller'], b'')

    def test_embedded_vst3_readback_requires_exact_component_and_controller(self):
        source = record(SOURCE | {53: bytes(4) + preset_container()})
        for returned in ((CONTAINER_COMP + transfer.JUCE_TRAILER, CONTAINER_CONT, [1]),
                         (CONTAINER_COMP, CONTAINER_CONT + b'changed', [1]),
                         (CONTAINER_COMP, b'', [1])):
            self.readback.return_value = returned
            with self.subTest(returned=returned), self.assertRaisesRegex(ValueError, 'exact embedded'):
                transfer.transfer(source, self.target, PATH)

    def test_malformed_embedded_container_never_falls_back_to_raw_transfer(self):
        for container in (b'VST3', preset_container(version=99),
                          preset_container(chunks=[(b'Comp', CONTAINER_COMP), (b'Prog', b'hidden')])):
            self.readback.reset_mock()
            source = record(SOURCE | {53: bytes(4) + container})
            with self.subTest(container=container[:16]), self.assertRaises(ValueError):
                transfer.transfer(source, self.target, PATH)
            self.readback.assert_not_called()

    def test_malformed_ffbs_cannot_fall_back_to_raw_transfer(self):
        for data in (b'FFBS', b'FFBS' + struct.pack('<II', 2, 2) + FF_META,
                     b'FFBS' + struct.pack('<II', 1, 0) + FF_META,
                     b'FFBS' + struct.pack('<II', 1, 0xffffffff) + FF_META,
                     FF_PARAMS + FF_META[:11], FF_PARAMS + b'X' + FF_META[1:]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                transfer.transfer(record(SOURCE | {53: bytes(4) + data}), self.target, PATH)
        self.readback.assert_not_called()

    def test_unknown_wrapper_fields_flags_and_wrong_role_block_before_readback(self):
        for source, target in ((SOURCE | {99: b'unknown'}, TARGET),
                               (SOURCE | {50: struct.pack('<4I', 11, 1, 0, 0)}, TARGET),
                               (SOURCE, TARGET | {50: struct.pack('<4I', 7, 0, 0, 1)}),
                               (SOURCE, TARGET | {50: struct.pack('<4I', 8, 0, 0, 0)}),
                               (SOURCE, SOURCE), (TARGET, TARGET)):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                transfer.transfer(record(source), record(target), PATH)
        self.readback.assert_not_called()

    def test_modified_processor_and_invalid_parameter_ids_are_rejected(self):
        for comp, ids in ((b'', []), (RAW[:-1] + b'\x02', []), (RAW + b'JUCEPrivateData', []),
                          (RAW + bytes(16) + b'JUCEPrivateData\0', []), (RAW, [7, 7]), (RAW, [0xffffffff])):
            self.readback.return_value = comp, b'', ids
            with self.subTest(comp=comp, ids=ids), self.assertRaises(ValueError):
                transfer.transfer(self.source, self.target, PATH)
