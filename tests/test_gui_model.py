import unittest
from dataclasses import replace

import gui_model


def row(status, *, name='Echo', source_format='CLAP', wrapper=None, candidates=None, reason=''):
    return {
        'status': status,
        'source_plugin': name,
        'source_format': source_format,
        'source_path': '/Mac/Echo.clap',
        'reason': reason or status,
        'wrapper': wrapper if wrapper is not None else {'event_index': 5},
        'target_candidates': candidates or [],
    }


def plan(*rows):
    return {'jobs': list(rows)}


def make_job(**overrides):
    values = dict(
        event_index=1,
        kind='convert',
        name='Echo',
        source_format='CLAP',
        location='Insert 1, slot 2',
        source_path='/Mac/Echo.clap',
        destination=None,
        reason='',
        checked=True,
    )
    values.update(overrides)
    return gui_model.Job(**values)


def option(format='VST3', mode='installed_vst3'):
    return {'mode': mode, 'binary_path': 'C:/Echo.vst3', 'cid': 'B' * 32, 'format': format}


def v2_row(action, status, **overrides):
    identity = {'kind': 'vst3_guid', 'value': 'B' * 32}
    base = {
        'action': action,
        'status': status,
        'source_plugin': 'Echo',
        'source_format': 'CLAP',
        'source_path': '/Mac/Echo.clap',
        'reason': status,
        'wrapper': {'event_index': 5,
                    'mixer_hint': {'insert_index': 1, 'slot_number': 2, 'insert_name': 'Lead'}},
        'target_candidates': [option()] if action == 'convert' else [],
        'target_format': 'VST3' if action in ('convert', 'relink') else None,
        'target_identity': identity if action in ('convert', 'relink') else None,
        'operation': 'clap_to_vst3' if action == 'convert' else ('relink_path' if action == 'relink' else None),
        'verification': 'installed_plugin_readback' if action == 'convert' else (
            'path_only' if action == 'relink' else 'none'),
        'requires_readback': action == 'convert',
        'missing': False,
        'installed_formats': ['VST3'],
        'installed_candidates': [
            {'format': 'VST3', 'binary_path': 'C:/Echo.vst3', 'plugin_id': 'B' * 32},
        ],
        'saved_version_hint': '1.0',
        'installed_version': '1.2',
        'version_diff': '1.0 -> 1.2',
        'version_source': {'saved': 'path_basename', 'installed': 'moduleinfo'},
    }
    base.update(overrides)
    return base


def v2_plan(*rows):
    return {'plan_version': 2, 'readback_available': True, 'missing': [], 'missing_count': 0, 'jobs': list(rows)}


class JobTests(unittest.TestCase):
    def test_checkable_rows_default_to_selected_and_blocked_rows_do_not(self):
        jobs = gui_model.build_jobs(plan(
            row('conversion_available', wrapper={'event_index': 1, 'conversion': {
                'mode': 'saturn_2', 'binary_path': 'C:/Saturn.vst3', 'cid': 'A' * 32}}),
            row('relink_available', wrapper={'event_index': 2}, candidates=[
                {'binary_path': 'C:/Echo.vst3'}]),
            row('already_linked', wrapper={'event_index': 3}),
            row('no_name_match', wrapper={'event_index': 4}),
        ))

        self.assertEqual([job.kind for job in jobs], ['convert', 'relink', 'linked', 'blocked'])
        self.assertEqual([job.checked for job in jobs], [True, True, False, False])
        self.assertEqual(jobs[0].destination, 'C:/Saturn.vst3')
        self.assertEqual(jobs[1].destination, 'C:/Echo.vst3')
        self.assertEqual(jobs[0].action, 'Convert to VST3 (offline preset adapter)')
        self.assertEqual(jobs[0].target_format, 'VST3')
        self.assertEqual(jobs[0].verification, 'offline_preset_adapter')
        self.assertEqual(jobs[1].operation, 'relink_path')
        self.assertEqual(jobs[3].status, 'no_name_match')
        self.assertTrue(jobs[3].missing)
        self.assertIn('Event 1', jobs[0].details)
        self.assertIn('From: /Mac/Echo.clap', jobs[0].details)
        self.assertIn('C:/Saturn.vst3', jobs[0].details)

    def test_readback_conversion_needs_the_trusted_plugins_tick(self):
        conversion = {'mode': 'installed_vst3', 'binary_path': 'C:/Echo.vst3', 'cid': 'B' * 32}
        jobs = gui_model.build_jobs(plan(
            row('state_test_required', wrapper={'event_index': 7, 'conversion': conversion}),
        ))
        self.assertTrue(jobs[0].requires_readback)
        self.assertEqual(jobs[0].action, 'Convert to VST3 + readback test')

        downgraded = gui_model.selection(jobs, allow_readback=False)
        self.assertFalse(downgraded.actionable)
        self.assertEqual(downgraded.reviewed, {})
        self.assertEqual(downgraded.problems, ())
        self.assertEqual(downgraded.downgraded, (7,))

        allowed = gui_model.selection(jobs, allow_readback=True)
        self.assertTrue(allowed.actionable)
        self.assertEqual(allowed.reviewed, {7: {'option': conversion, 'target_format': 'VST3'}})
        self.assertEqual(allowed.problems, ())
        self.assertEqual(allowed.downgraded, ())

    def test_ticked_path_repairs_become_an_explicit_event_selection(self):
        jobs = gui_model.build_jobs(plan(
            row('relink_available', wrapper={'event_index': 11}, candidates=[
                {'binary_path': 'C:/Echo.vst3'}]),
            row('relink_available', wrapper={'event_index': 12}, candidates=[
                {'binary_path': 'C:/Echo.vst3'}]),
        ))
        jobs = [jobs[0], replace(jobs[1], checked=False)]

        selection = gui_model.selection(jobs, allow_readback=False)

        self.assertEqual(selection.relink_events, frozenset({11}))
        self.assertEqual(selection.reviewed, {})
        self.assertTrue(selection.actionable)
        self.assertEqual(gui_model.counts(jobs), {'convert': 0, 'relink': 2, 'linked': 0, 'blocked': 0})

    def test_ticked_row_without_an_instance_is_reported_not_written(self):
        jobs = gui_model.build_jobs(plan(
            row('conversion_available', wrapper={'event_index': None, 'conversion': {
                'mode': 'saturn_2', 'binary_path': 'C:/Saturn.vst3', 'cid': 'A' * 32}}),
        ))

        selection = gui_model.selection(jobs, allow_readback=True)

        self.assertFalse(selection.actionable)
        self.assertIn('no usable destination', selection.problems[0])


class ActionLabelTests(unittest.TestCase):
    def test_convert_labels_are_format_and_verification_aware(self):
        readback = make_job(requires_readback=True, verification='installed_plugin_readback')
        self.assertEqual(readback.action, 'Convert to VST3 + readback test')
        self.assertEqual(make_job(target_format='CLAP', requires_readback=True,
                                  verification='installed_plugin_readback').action,
                         'Convert to CLAP + readback test')
        self.assertEqual(make_job(target_format='AU', verification='offline_preset_adapter').action,
                         'Convert to AU (offline preset adapter)')
        self.assertEqual(make_job(verification='offline_preset_adapter').action,
                         'Convert to VST3 (offline preset adapter)')
        self.assertEqual(make_job(verification='none').action, 'Convert to VST3')
        self.assertEqual(make_job(readback_unavailable=True, requires_readback=True).action,
                         'Needs readback')

    def test_other_kinds_and_blocked_statuses_use_the_app_copy(self):
        self.assertEqual(make_job(kind='relink').action, 'Repair path')
        self.assertEqual(make_job(kind='linked').action, 'Already linked')
        expected = {
            'already_linked': 'Already linked',
            'no_name_match': 'No installed match',
            'ambiguous_target': 'Multiple matches',
            'blocked_unverified_identity': 'Needs manual review',
            'blocked_unknown_state': 'No preset translator',
            'requested_format_unavailable': 'No target in this format',
            'target_binary_missing': 'Target binary missing',
            'target_not_local': 'Target not available locally',
            'target_binary_unknown': 'Target presence unconfirmed',
            'target_format_not_selected': 'No target format selected',
            'multiple_projects': 'Choose a single project first',
            'preset_export_available': 'Preset only',
            'readback_unavailable': 'Needs readback',
        }
        for status, label in expected.items():
            with self.subTest(status=status):
                self.assertEqual(make_job(kind='blocked', status=status, reason='raw').action, label)
        self.assertEqual(make_job(kind='blocked', status='unknown', reason='Custom reason').action,
                         'Custom reason')


class PlanV2Tests(unittest.TestCase):
    def test_build_jobs_maps_flat_v2_job_fields(self):
        plan_v2 = v2_plan(
            v2_row('convert', 'state_test_required'),
            v2_row('relink', 'relink_available', source_plugin='Echo Relink',
                   target_candidates=[{'binary_path': 'C:/Echo.vst3', 'format': 'VST3'}],
                   target_format='VST3', operation='relink_path', verification='path_only',
                   requires_readback=False, installed_formats=['VST3'], installed_candidates=[],
                   wrapper={'event_index': 6}, saved_version_hint=None, installed_version=None,
                   version_diff=None, version_source=None),
            v2_row('already_linked', 'already_linked', source_plugin='Echo Linked',
                   target_candidates=[], target_format='VST3', operation=None, verification='path_only',
                   requires_readback=False, installed_formats=['VST3'], wrapper={'event_index': 7},
                   saved_version_hint=None, installed_version=None, version_diff=None,
                   version_source=None),
            v2_row('blocked', 'no_name_match', source_plugin='Echo Missing',
                   target_candidates=[], installed_formats=[], installed_candidates=[],
                   target_format=None, operation=None, verification='none', requires_readback=False,
                   missing=True, wrapper={'event_index': 8}, saved_version_hint=None,
                   installed_version=None, version_diff=None, version_source=None,
                   reason='No matching class ID or product-name candidate was found.'),
        )
        jobs = gui_model.build_jobs(plan_v2)

        self.assertEqual([job.kind for job in jobs], ['convert', 'relink', 'linked', 'blocked'])
        self.assertEqual([job.checked for job in jobs], [True, True, False, False])
        converted = jobs[0]
        self.assertEqual(converted.option, option())
        self.assertEqual(converted.destination, 'C:/Echo.vst3')
        self.assertEqual(converted.target_format, 'VST3')
        self.assertEqual(converted.operation, 'clap_to_vst3')
        self.assertEqual(converted.verification, 'installed_plugin_readback')
        self.assertTrue(converted.requires_readback)
        self.assertEqual(converted.installed_formats, ('VST3',))
        self.assertEqual(converted.saved_version_hint, '1.0')
        self.assertEqual(converted.installed_version, '1.2')
        self.assertEqual(converted.version_diff, '1.0 -> 1.2')
        self.assertEqual(converted.version_source, {'saved': 'path_basename', 'installed': 'moduleinfo'})
        self.assertEqual(converted.location, 'Insert 1, slot 2 (Lead)')
        self.assertEqual(converted.event_index, 5)
        self.assertFalse(converted.missing)
        self.assertFalse(converted.readback_unavailable)
        self.assertEqual(converted.action, 'Convert to VST3 + readback test')

        self.assertIsNone(jobs[1].option)
        self.assertEqual(jobs[1].destination, 'C:/Echo.vst3')
        self.assertEqual(jobs[1].action, 'Repair path')
        self.assertEqual(jobs[2].destination, 'C:/Echo.vst3')
        self.assertEqual(jobs[2].action, 'Already linked')
        self.assertEqual(jobs[3].action, 'No installed match')
        self.assertTrue(jobs[3].missing)
        self.assertEqual(jobs[3].installed_formats, ())

    def test_readback_unavailable_blocks_only_probe_conversions(self):
        probe = v2_row('convert', 'state_test_required')
        offline = v2_row(
            'convert', 'conversion_available', source_plugin='Saturn 2',
            target_candidates=[option(mode='saturn_2')], verification='offline_preset_adapter',
            operation='clap_to_vst3', requires_readback=False, wrapper={'event_index': 9},
        )
        jobs = gui_model.build_jobs(v2_plan(probe, offline), readback_available=False)

        blocked = jobs[0]
        self.assertEqual(blocked.kind, 'blocked')
        self.assertEqual(blocked.status, 'readback_unavailable')
        self.assertEqual(blocked.action, 'Needs readback')
        self.assertTrue(blocked.readback_unavailable)
        self.assertTrue(blocked.requires_readback)
        self.assertFalse(blocked.checked)
        self.assertFalse(blocked.missing)
        self.assertIn('unavailable on this platform', blocked.reason)

        self.assertEqual(jobs[1].kind, 'convert')
        self.assertTrue(jobs[1].checked)
        self.assertFalse(jobs[1].readback_unavailable)
        self.assertEqual(jobs[1].action, 'Convert to VST3 (offline preset adapter)')

    def test_missing_flag_survives_from_the_plan(self):
        jobs = gui_model.build_jobs(v2_plan(
            v2_row('blocked', 'ambiguous_target', missing=False, installed_formats=['VST3', 'CLAP'],
                   target_candidates=[], wrapper={'event_index': 3}),
        ))
        self.assertEqual(jobs[0].kind, 'blocked')
        self.assertFalse(jobs[0].missing)
        self.assertEqual(jobs[0].installed_formats, ('CLAP', 'VST3'))

    def test_allow_readback_false_leaves_probe_rows_unticked_by_default(self):
        jobs = gui_model.build_jobs(v2_plan(v2_row('convert', 'state_test_required')),
                                    readback_available=True, allow_readback=False)
        self.assertEqual(jobs[0].kind, 'convert')
        self.assertFalse(jobs[0].checked)

    def test_v1_fallback_does_not_need_plan_version(self):
        jobs = gui_model.build_jobs({'jobs': [
            row('state_test_required', wrapper={'event_index': 4, 'conversion': option()}),
        ]})
        self.assertEqual(jobs[0].kind, 'convert')
        self.assertEqual(jobs[0].action, 'Convert to VST3 + readback test')
        self.assertEqual(jobs[0].target_format, 'VST3')
        self.assertEqual(jobs[0].verification, 'installed_plugin_readback')
        self.assertTrue(jobs[0].requires_readback)


class SelectionAndDetailsTests(unittest.TestCase):
    def test_probe_downgrade_is_not_a_save_blocking_problem(self):
        jobs = gui_model.build_jobs(v2_plan(v2_row('convert', 'state_test_required')))
        selection = gui_model.selection(jobs, allow_readback=False)
        self.assertEqual(selection.reviewed, {})
        self.assertEqual(selection.problems, ())
        self.assertEqual(selection.downgraded, (5,))
        self.assertFalse(selection.actionable)
        self.assertEqual(gui_model.Selection({}, frozenset(), ()).downgraded, ())

    def test_details_include_operation_verification_formats_and_versions(self):
        job = gui_model.build_jobs(v2_plan(v2_row('convert', 'state_test_required')))[0]
        details = job.details
        self.assertIn('Operation: clap_to_vst3', details)
        self.assertIn('Verification: installed plugin readback', details)
        self.assertIn('Installed formats: VST3', details)
        self.assertIn('Saved version: 1.0 (path_basename)', details)
        self.assertIn('Installed version: 1.2 (moduleinfo)', details)
        self.assertIn('Installed version differs.', details)
        self.assertIn('Readback: required', details)

    def test_details_for_offline_and_unavailable_rows(self):
        offline = gui_model.build_jobs(v2_plan(v2_row(
            'convert', 'conversion_available', target_candidates=[option(mode='pro_q_4')],
            verification='offline_preset_adapter', requires_readback=False,
            installed_formats=[], saved_version_hint=None, installed_version=None,
            version_diff=None, version_source=None,
        )))[0]
        self.assertIn('Verification: offline preset adapter', offline.details)
        self.assertIn('Installed formats: none', offline.details)
        self.assertIn('Readback: offline', offline.details)
        self.assertNotIn('Saved version', offline.details)
        self.assertNotIn('Installed version', offline.details)

        blocked = gui_model.build_jobs(v2_plan(v2_row(
            'blocked', 'blocked_unknown_state', missing=False, saved_version_hint=None,
            installed_version=None, version_diff=None, version_source=None,
            wrapper={'event_index': 5},
        )), readback_available=False)[0]
        self.assertEqual(blocked.action, 'No preset translator')
        self.assertIn('Verification: not run', blocked.details)
        self.assertIn('Installed formats: VST3', blocked.details)

    def test_a_checked_unusable_blocked_row_is_a_problem(self):
        job = replace(make_job(kind='blocked', status='ambiguous_target', option=None), checked=True)
        selection = gui_model.selection([job], allow_readback=True)
        self.assertEqual(selection.problems, ('Echo: this row cannot be applied (Multiple matches).',))

    def test_counts_and_save_label(self):
        jobs = [
            make_job(kind='convert'),
            make_job(kind='relink'),
            make_job(kind='linked'),
            make_job(kind='blocked'),
        ]
        self.assertEqual(gui_model.counts(jobs), {'convert': 1, 'relink': 1, 'linked': 1, 'blocked': 1})
        self.assertEqual(gui_model.save_label(), 'Convert and save copy')
        self.assertEqual(gui_model.save_label(jobs), 'Convert and save copy')
        self.assertEqual(gui_model.save_label([jobs[1]]), 'Repair paths and save copy')
        self.assertEqual(gui_model.save_label([jobs[2], jobs[3]]), 'Save copy')


if __name__ == '__main__':
    unittest.main()