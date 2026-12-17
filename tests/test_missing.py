import unittest

import gui_model


def group(name, category='missing', *, source_format='VST3', reason='', count=1,
          formats=(), event_indices=(), source_paths=()):
    return {
        'name': name,
        'source_format': source_format,
        'category': category,
        'reason': reason,
        'count': count,
        'formats': list(formats),
        'event_indices': list(event_indices),
        'source_paths': list(source_paths),
    }


def instance(event_index, name, outcome, *, source_format='VST3', installed=(), path='',
             reason=''):
    return {
        'event_index': event_index,
        'project_entry': 'Demo.flp',
        'source_plugin': name,
        'source_format': source_format,
        'source_path': path or f'C:/{name}.{source_format.lower()}',
        'outcome': outcome,
        'operation': None,
        'reason': reason,
        'target_format': 'VST3' if installed else None,
        'installed_formats': list(installed),
        'installed_candidates': [],
    }


def by_key(groups):
    return {(item['name'], item['category']): item for item in groups}


def v1_row(status, name, source_format, *, event=1, path='', candidates=None, wrapper=None):
    row = {
        'status': status,
        'source_plugin': name,
        'source_format': source_format,
        'source_path': path or f'C:/{name}.{source_format.lower()}',
        'reason': status,
        'wrapper': wrapper if wrapper is not None else {'event_index': event},
        'target_candidates': candidates or [],
    }
    return row


class StillMissingTests(unittest.TestCase):
    def test_plan_groups_are_merged_with_receipt_outcomes(self):
        plan = {
            'plan_version': 2,
            'missing': [
                group('Waves Tune Real-Time', 'missing', reason='Waves shell does not list it.',
                      count=2, event_indices=[1, 2],
                      source_paths=['C:/a.vst3', 'C:/b.vst3']),
                group('FabFilter Saturn 2', 'not_converted', source_format='CLAP',
                      reason='Multiple matches', count=2, formats=['VST3'], event_indices=[3, 4],
                      source_paths=['C:/c.clap', 'C:/d.clap']),
            ],
            'missing_count': 4,
            'jobs': [],
        }
        receipt = {
            'instances': [
                instance(1, 'Waves Tune Real-Time', 'unresolved', path='C:/a.vst3',
                         reason='still missing'),
                instance(2, 'Waves Tune Real-Time', 'unresolved', path='C:/b.vst3'),
                instance(3, 'FabFilter Saturn 2', 'changed', source_format='CLAP',
                         installed=['VST3'], path='C:/c.clap'),
                instance(4, 'FabFilter Saturn 2', 'unresolved', source_format='CLAP',
                         installed=['VST3'], path='C:/d.clap'),
                instance(5, 'Echo', 'skipped', source_format='CLAP', installed=['VST3'],
                         reason='Readback mismatch'),
                instance(6, 'Ghost', 'unresolved', installed=[]),
                instance(7, 'Linked', 'already_linked', installed=['VST3']),
            ],
        }

        groups = gui_model.still_missing(plan, receipt)
        keyed = by_key(groups)

        waves = keyed[('Waves Tune Real-Time', 'missing')]
        self.assertEqual(waves['count'], 2)
        self.assertEqual(waves['event_indices'], (1, 2))
        self.assertEqual(waves['source_paths'], ('C:/a.vst3', 'C:/b.vst3'))
        self.assertEqual(waves['formats'], ())
        self.assertEqual(waves.name, 'Waves Tune Real-Time')

        saturn = keyed[('FabFilter Saturn 2', 'not_converted')]
        self.assertEqual(saturn['count'], 1)
        self.assertEqual(saturn['event_indices'], (4,))
        self.assertEqual(saturn['formats'], ('VST3',))
        self.assertEqual(saturn['source_paths'], ('C:/d.clap',))

        echo = keyed[('Echo', 'not_converted')]
        self.assertEqual(echo['count'], 1)
        self.assertEqual(echo['event_indices'], (5,))
        self.assertEqual(echo['reason'], 'Readback mismatch')
        self.assertEqual(echo['formats'], ('VST3',))

        ghost = keyed[('Ghost', 'missing')]
        self.assertEqual(ghost['count'], 1)
        self.assertEqual(ghost['event_indices'], (6,))

        self.assertNotIn(('Linked', 'missing'), keyed)
        self.assertNotIn(('Linked', 'not_converted'), keyed)
        self.assertEqual(len(groups), 4)
        self.assertEqual(groups[0]['category'], 'missing')
        self.assertEqual([g['category'] for g in groups], sorted(
            [g['category'] for g in groups], key=lambda c: 0 if c == 'missing' else 1))

    def test_receipt_changes_remove_plan_group_entries(self):
        plan = {'plan_version': 2, 'jobs': [], 'missing': [
            group('Echo', 'not_converted', count=1, formats=['VST3'], event_indices=[11]),
            group('Gone', 'missing', count=1, event_indices=[12]),
        ]}
        receipt = {'instances': [
            instance(11, 'Echo', 'already_linked', installed=['VST3']),
            instance(12, 'Gone', 'changed', installed=['VST3']),
        ]}
        self.assertEqual(gui_model.still_missing(plan, receipt), [])

    def test_receipt_only_instances_are_classified(self):
        receipt = {'instances': [
            instance(1, 'Skipped', 'skipped', installed=['VST3'], reason='Readback mismatch'),
            instance(2, 'UnresolvedInstalled', 'unresolved', installed=['VST3']),
            instance(3, 'UnresolvedMissing', 'unresolved', installed=[]),
            instance(4, 'Changed', 'changed', installed=['VST3']),
            instance(5, 'Linked', 'already_linked', installed=['VST3']),
            instance(6, 'Weird', 'unknown', installed=[]),
        ]}
        groups = by_key(gui_model.still_missing(None, receipt))
        self.assertEqual(set(groups), {
            ('Skipped', 'not_converted'),
            ('UnresolvedInstalled', 'not_converted'),
            ('UnresolvedMissing', 'missing'),
        })

    def test_receipt_groups_are_used_when_no_plan_exists(self):
        receipt = {
            'missing': [group('Waves Tune Real-Time', 'missing', count=2,
                              event_indices=[1, 2], source_paths=['C:/a', 'C:/b'])],
            'missing_count': 2,
            'instances': [instance(1, 'Waves Tune Real-Time', 'unresolved')],
        }
        groups = by_key(gui_model.still_missing(None, receipt))
        self.assertEqual(groups[('Waves Tune Real-Time', 'missing')]['count'], 2)

    def test_v1_fallback_plan_derives_groups_from_blocked_jobs(self):
        plan = {'plan_version': 1, 'jobs': [
            v1_row('no_name_match', 'Waves Tune Real-Time', 'VST3', event=11, path='C:/x'),
            v1_row('no_name_match', 'Waves Tune Real-Time', 'VST3', event=12, path='C:/y'),
            v1_row('ambiguous_target', 'Saturn', 'CLAP', event=13,
                   candidates=[{'format': 'VST3'}, {'format': 'CLAP'}]),
            v1_row('multiple_projects', 'Auto-Key', 'VST3', event=14,
                   candidates=[{'format': 'VST3', 'binary_path': 'C:/Auto-Key.vst3'}]),
            v1_row('conversion_available', 'Converted', 'CLAP', event=15,
                   wrapper={'event_index': 15, 'conversion': {
                       'mode': 'saturn_2', 'binary_path': 'C:/Saturn.vst3', 'cid': 'A' * 32}}),
            v1_row('relink_available', 'Relinked', 'VST3', event=16,
                   candidates=[{'binary_path': 'C:/Relink.vst3'}]),
            v1_row('already_linked', 'Linked', 'VST3', event=17,
                   candidates=[{'binary_path': 'C:/Linked.vst3'}]),
            v1_row('blocked_unknown_state', 'Pro-Q 4', 'VST3', event=18,
                   candidates=[{'format': 'VST3'}]),
            v1_row('preset_export_available', 'Legacy', 'VST3', event=19),
        ]}

        groups = gui_model.still_missing(plan)
        keyed = by_key(groups)

        waves = keyed[('Waves Tune Real-Time', 'missing')]
        self.assertEqual(waves['count'], 2)
        self.assertEqual(waves['event_indices'], (11, 12))
        self.assertEqual(waves['source_paths'], ('C:/x', 'C:/y'))
        self.assertEqual(waves['formats'], ())

        saturn = keyed[('Saturn', 'not_converted')]
        self.assertEqual(saturn['formats'], ('CLAP', 'VST3'))
        self.assertEqual(saturn['count'], 1)

        auto_key = keyed[('Auto-Key', 'not_converted')]
        self.assertEqual(auto_key['formats'], ('VST3',))

        pro_q = keyed[('Pro-Q 4', 'not_converted')]
        self.assertEqual(pro_q['formats'], ('VST3',))

        self.assertIn(('Legacy', 'missing'), keyed)
        for excluded in ('Converted', 'Relinked', 'Linked'):
            self.assertNotIn((excluded, 'missing'), keyed)
            self.assertNotIn((excluded, 'not_converted'), keyed)
        self.assertTrue(gui_model.has_missing(groups))

    def test_receipt_instances_override_v1_plan_guess(self):
        plan = {'plan_version': 1, 'jobs': [
            v1_row('no_name_match', 'Echo', 'CLAP', event=3),
        ]}
        receipt = {'instances': [instance(3, 'Echo', 'unresolved', source_format='CLAP',
                                          installed=['VST3'])]}
        groups = by_key(gui_model.still_missing(plan, receipt))
        self.assertEqual(set(groups), {('Echo', 'not_converted')})
        self.assertFalse(gui_model.has_missing(groups.values()))

    def test_empty_inputs(self):
        self.assertEqual(gui_model.still_missing(None, None), [])
        self.assertEqual(gui_model.still_missing({}, {}), [])


class WarningTests(unittest.TestCase):
    def test_empty_groups_produce_no_lines(self):
        self.assertEqual(gui_model.warning_lines([]), [])

    def test_sections_are_capped_and_footer_is_exact(self):
        groups = [group(f'Missing {index:02d}', 'missing', reason='not installed', event_indices=[index])
                  for index in range(12)]
        groups += [group(f'Unchanged {index:02d}', 'not_converted', source_format='CLAP',
                         reason='installed but not converted', count=2, formats=['VST3'],
                         event_indices=[100 + index])
                   for index in range(6)]

        lines = gui_model.warning_lines(groups)

        self.assertEqual(lines[0], 'Still missing outright (not installed in any format)')
        self.assertEqual(lines[1], '  1 x Missing 00 (VST3) - not installed')
        self.assertEqual(lines[10], '  1 x Missing 09 (VST3) - not installed')
        self.assertEqual(lines[11], '  ... and 2 more (see the details pane)')
        self.assertEqual(lines[12], '')
        self.assertEqual(lines[13], 'Installed but left unchanged (not missing)')
        self.assertEqual(lines[14],
                         '  2 x Unchanged 00 (CLAP) - installed but not converted')
        self.assertEqual(lines[17],
                         '  2 x Unchanged 03 (CLAP) - installed but not converted')
        self.assertEqual(lines[18], '  ... and 2 more (see the details pane)')
        self.assertEqual(lines[19], '')
        self.assertEqual(lines[20], (
            'The copy keeps these plugins as they were. Install the missing plugins, '
            'then run the converter again on the original project. '
            'Check sound, automation and routing in FL Studio.'
        ))
        self.assertEqual(len(lines), 21)

    def test_custom_limits_and_single_sections(self):
        missing = [group('A', 'missing', event_indices=[1]), group('B', 'missing', event_indices=[2])]
        lines = gui_model.warning_lines(missing, missing_limit=1)
        self.assertIn('  1 x A (VST3)', lines)
        self.assertNotIn('  1 x B (VST3)', lines)
        self.assertIn('  ... and 1 more (see the details pane)', lines)
        self.assertNotIn('Installed but left unchanged (not missing)', lines)

        unchanged = [group('C', 'not_converted', formats=['VST3'], event_indices=[3]),
                     group('D', 'not_converted', formats=['VST3'], event_indices=[4])]
        lines = gui_model.warning_lines(unchanged, unchanged_limit=1)
        self.assertEqual(lines[0], 'Installed but left unchanged (not missing)')
        self.assertIn('  1 x C (VST3)', lines)
        self.assertNotIn('  1 x D (VST3)', lines)
        self.assertIn('  ... and 1 more (see the details pane)', lines)
        self.assertNotIn('Still missing outright (not installed in any format)', lines)

    def test_has_missing(self):
        self.assertFalse(gui_model.has_missing([]))
        self.assertFalse(gui_model.has_missing([
            {'name': 'Echo', 'category': 'not_converted'},
        ]))
        self.assertTrue(gui_model.has_missing([
            {'name': 'Echo', 'category': 'not_converted'},
            gui_model.MissingPlugin(name='Gone', category='missing', count=1),
        ]))


class HelperTests(unittest.TestCase):
    def test_save_label(self):
        self.assertEqual(gui_model.save_label(), 'Convert and save copy')
        convert = gui_model.Job(1, 'convert', 'Echo', 'CLAP', 'Insert 1, slot 1', '/a', None,
                                '', True)
        relink = gui_model.Job(2, 'relink', 'Echo', 'VST3', 'Insert 1, slot 2', '/b', '/c',
                               '', True)
        blocked = gui_model.Job(3, 'blocked', 'Echo', 'VST3', 'Insert 1, slot 3', '/d', None,
                                'none', False)
        self.assertEqual(gui_model.save_label([convert, relink]), 'Convert and save copy')
        self.assertEqual(gui_model.save_label([relink]), 'Repair paths and save copy')
        self.assertEqual(gui_model.save_label([blocked]), 'Save copy')

    def test_selection_downgraded_defaults_to_empty(self):
        selection = gui_model.Selection({}, frozenset(), ())
        self.assertEqual(selection.downgraded, ())
        self.assertFalse(selection.actionable)

    def test_missing_plugin_supports_attribute_access(self):
        item = gui_model.MissingPlugin(name='Echo', source_format='VST3', category='missing',
                                       reason='not installed', count=2, formats=['VST3'],
                                       event_indices=[3, 4], source_paths=['/a', '/b'])
        self.assertEqual(item.name, 'Echo')
        self.assertEqual(item['count'], 2)
        self.assertEqual(item.category, 'missing')


if __name__ == '__main__':
    unittest.main()