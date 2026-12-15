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
        self.assertEqual(jobs[0].action, 'Convert to VST3')
        self.assertIn('Event 1', jobs[0].details)
        self.assertIn('From: /Mac/Echo.clap', jobs[0].details)
        self.assertIn('C:/Saturn.vst3', jobs[0].details)

    def test_readback_conversion_needs_the_trusted_plugins_tick(self):
        conversion = {'mode': 'installed_vst3', 'binary_path': 'C:/Echo.vst3', 'cid': 'B' * 32}
        jobs = gui_model.build_jobs(plan(
            row('state_test_required', wrapper={'event_index': 7, 'conversion': conversion}),
        ))
        self.assertTrue(jobs[0].requires_readback)
        self.assertIn('readback test', jobs[0].action)

        blocked = gui_model.selection(jobs, allow_readback=False)
        self.assertFalse(blocked.actionable)
        self.assertEqual(blocked.reviewed, {})
        self.assertIn('Run installed VST3 plugins', blocked.problems[0])

        allowed = gui_model.selection(jobs, allow_readback=True)
        self.assertTrue(allowed.actionable)
        self.assertEqual(allowed.reviewed, {7: conversion})
        self.assertEqual(allowed.problems, ())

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


if __name__ == '__main__':
    unittest.main()
