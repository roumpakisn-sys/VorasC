from datetime import date
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from assignment_store import AssignmentSaveError, save_changes
from greek_holidays import holiday_name, may_day_transfer_pending
import periodic_month_plan as planner
import periodic_visits as visits
import placement_details
from test_assignment_store import Client


class PeriodicMonthPlanTests(unittest.TestCase):
    month = date(2027, 1, 1)

    def setUp(self):
        self.task = {
            'id': str(uuid.uuid4()), 'project_id': 'p', 'name': 'Υαλοπίνακες',
            'start': date(2026, 11, 1), 'visit_target': 2, 'period_months': 1,
        }
        self.context = {
            'assignments': [], 'leaves': [], 'rules': [],
            'employees': [{'id': 'e', 'name': 'Μαρία'}, {'id': 'f', 'name': 'Άννα'}],
        }

    def visit(self, day, crew=('e',), task=None, **fields):
        task = task or self.task
        link = {'task_id': task['id'], 'visit_id': str(uuid.uuid4()), 'name': task['name']}
        return [
            {'id': str(uuid.uuid4()), 'employeeId': employee, 'projectId': task['project_id'],
             'date': day, 'startTime': '08:00', 'endTime': '10:00',
             'notes': visits.combine_notes('[Πραγματικές ώρες: 1.5]', link), **fields}
            for employee in crew
        ]

    def plan(self, rows, tasks=None):
        return planner.propose(tasks or [self.task], rows, self.month, date(2026, 12, 10), self.context)

    def test_selects_weekdays_and_uses_gap_across_months(self):
        first, last = date(2026, 12, 3), date(2026, 12, 19)
        history = self.visit(first, ('e', 'f')) + self.visit(last, ('e', 'f'))
        proposed, notices = self.plan(history)
        self.assertEqual(len(proposed), 2)
        self.assertEqual(notices, [])
        self.assertTrue(all(p.day.weekday() < 5 and p.day.month == 1 for p in proposed))
        for gap in (proposed[0].day - last, proposed[1].day - proposed[0].day):
            self.assertIn(gap.days, range(11, 20))
        for p in proposed:
            self.assertEqual({r['employeeId'] for r in p.rows}, {'e', 'f'})
            self.assertEqual(len({visits.split_notes(r['notes'])[1]['visit_id'] for r in p.rows}), 1)
            self.assertTrue(all('Πραγματικές ώρες' not in r['notes'] for r in p.rows))
        self.assertEqual(self.plan(history)[0], proposed)
        self.assertEqual(self.plan(history + [r for p in proposed for r in p.rows]), ([], []))

    def test_proposals_keep_the_addresses_of_distinct_sites_under_one_project(self):
        first = {**self.task, 'address': 'Εγνατία 10', 'visit_target': 1}
        second = {**first, 'id': str(uuid.uuid4()), 'address': 'Τσιμισκή 20'}
        history = self.visit(date(2026, 12, 4), task=first) + self.visit(date(2026, 12, 18), task=second)
        proposals, notices = self.plan(history, [first, second])
        self.assertEqual(notices, [])
        self.assertEqual({proposal.task_id: placement_details.split_notes(proposal.rows[0]['notes'])[1]['address']
                          for proposal in proposals}, {first['id']: first['address'], second['id']: second['address']})

    def test_uses_existing_partial_month_and_period_exception(self):
        history = self.visit(date(2026, 12, 4)) + self.visit(date(2026, 12, 18))
        current = self.visit(date(2027, 1, 5))
        proposed, _ = self.plan(history + current)
        self.assertEqual(len(proposed), 1)
        self.assertIn((proposed[0].day - current[0]['date']).days, range(11, 20))
        bounds = visits.period_bounds(self.task, self.month)
        reduced = {**self.task, 'period_exceptions': visits.updated_exception(self.task, bounds, 1, 'Αργία')}
        self.assertEqual(self.plan(history + current, [reduced]), ([], []))

    def test_all_overlaps_and_leave_result_in_alternative_days(self):
        history = self.visit(date(2026, 12, 4)) + self.visit(date(2026, 12, 18))
        self.context['leaves'] = [{'employeeId': 'e', 'startDate': '2027-01-04', 'endDate': '2027-01-04'}]
        self.context['assignments'] = self.visit(date(2027, 1, 18), endTime='09:00')
        proposed, notices = self.plan(history)
        self.assertEqual(len(proposed), 2)
        self.assertEqual(notices, [])
        self.assertNotIn(date(2027, 1, 4), [p.day for p in proposed])
        self.assertNotIn(date(2027, 1, 18), [p.day for p in proposed])
        self.assertTrue(any('Επικάλυψη' in p.explanation for p in proposed))
        self.assertTrue(any('Άδεια' in p.explanation for p in proposed))

    def test_planned_work_is_checked_against_other_tasks_and_unavailable_crew(self):
        another = {**self.task, 'id': str(uuid.uuid4()), 'project_id': 'other'}
        rows = [r for task in (self.task, another) for day in (date(2026, 12, 4), date(2026, 12, 18))
                for r in self.visit(day, task=task)]
        proposed, _ = self.plan(rows, [self.task, another])
        self.assertEqual(len(proposed), 4)
        self.assertEqual(len({p.day for p in proposed}), 4)
        self.context['leaves'] = [{'employeeId': 'e', 'startDate': '2027-01-01', 'endDate': '2027-01-31'}]
        proposed, notices = self.plan(rows, [self.task, another])
        self.assertEqual(proposed, [])
        self.assertEqual(len(notices), 2)
        self.assertTrue(all('Άδεια' in text for _, text in notices))

    def test_bimonthly_uses_same_month_of_previous_cycle(self):
        task = {**self.task, 'period_months': 2, 'visit_target': 1}
        history = self.visit(date(2026, 11, 10), task=task)
        proposed, notices = self.plan(history, [task])
        self.assertEqual(notices, [])
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0].preferred_day, date(2027, 1, 10))
        self.assertEqual(proposed[0].day, date(2027, 1, 11))

    def test_calendar_skips_fixed_and_movable_holidays(self):
        task = {**self.task, 'visit_target': 1}
        cases = [
            (date(2026, 12, 6), self.month, date(2027, 1, 6), 'Θεοφάνεια'),
            (date(2027, 2, 15), date(2027, 3, 1), date(2027, 3, 15), 'Καθαρά Δευτέρα'),
            (date(2027, 4, 3), date(2027, 5, 1), date(2027, 5, 3), 'Δευτέρα του Πάσχα'),
            (date(2027, 5, 21), date(2027, 6, 1), date(2027, 6, 21), 'Αγίου Πνεύματος'),
        ]
        for source, month, blocked, name in cases:
            with self.subTest(holiday=name):
                proposed, notices = planner.propose([task], self.visit(source), month, month, self.context)
                self.assertEqual(notices, [])
                proposal, = proposed
                self.assertEqual(proposal.preferred_day, blocked)
                self.assertIsNone(holiday_name(proposal.day))
                self.assertIn(name, proposal.explanation)
                self.assertEqual(proposal.day.month, month.month)
        self.assertIn('Πρωτομαγιά', holiday_name(date(2024, 5, 7)))
        self.assertIsNone(holiday_name(date(2024, 5, 1)))
        self.assertTrue(may_day_transfer_pending(2027))
        self.assertFalse(may_day_transfer_pending(2026))

    def test_overnight_visit_cannot_run_into_a_holiday(self):
        task = {**self.task, 'visit_target': 1}
        source = self.visit(date(2027, 3, 29), startTime='22:00', endTime='02:00')
        proposed, _ = planner.propose([task], source, date(2027, 4, 1), date(2027, 4, 1), self.context)
        proposal, = proposed
        self.assertEqual(proposal.preferred_day, date(2027, 4, 29))
        self.assertNotEqual(proposal.day, proposal.preferred_day)
        self.assertIn('Μεγάλη Παρασκευή', proposal.explanation)
        conflicting = {**proposal.rows[0], 'date': proposal.preferred_day}
        self.assertTrue(any('Μεγάλη Παρασκευή' in message
                            for message in planner.validate_batch([conflicting], self.context)))

    def test_previous_month_visits_keep_their_distinct_crew_hours_and_bar_details(self):
        history = self.visit(
            date(2026, 12, 4), ('e', 'f'), arrivalTime='07:45', colorName='Μπλε', colorHex='#4a86e8',
        ) + self.visit(
            date(2026, 12, 18), ('e',), startTime='10:00', endTime='12:30', arrivalTime='09:45',
            colorName='Μωβ', colorHex='#8e7cc3', is_general=True,
        )
        history += self.visit(date(2026, 12, 22), startTime='16:00', endTime='17:00', is_cancelled=True)
        self.context['assignments'] = self.visit(date(2027, 1, 4), startTime='09:00', endTime='09:30')
        proposed, notices = self.plan(history)
        self.assertEqual(notices, [])
        first, second = proposed
        self.assertNotEqual(first.day, date(2027, 1, 4))
        self.assertIn('Επικάλυψη', first.explanation)
        self.assertEqual({r['employeeId'] for r in first.rows}, {'e', 'f'})
        self.assertEqual({(r['startTime'], r['endTime'], r['arrivalTime'], r['colorName'])
                          for r in first.rows}, {('08:00', '10:00', '07:45', 'Μπλε')})
        self.assertEqual({r['employeeId'] for r in second.rows}, {'e'})
        self.assertEqual({(r['startTime'], r['endTime'], r['arrivalTime'], r['colorName'], r['is_general'])
                          for r in second.rows}, {('10:00', '12:30', '09:45', 'Μωβ', True)})

    def test_explicit_bar_defaults_override_history_and_snapshot_detects_bar_changes(self):
        task = {**self.task, 'visit_target': 1, 'placement_defaults': {
            'color': 'Πράσινο', 'arrival_time': '07:30', 'is_general': False,
        }}
        history = self.visit(
            date(2026, 12, 4), task=task, arrivalTime='07:45', colorName='Μπλε', colorHex='#4a86e8', is_general=True,
        )
        proposals, notices = self.plan(history, [task])
        self.assertFalse(notices)
        row, = proposals[0].rows
        self.assertEqual((row['startTime'], row['endTime']), ('08:00', '10:00'))
        self.assertEqual((row['colorName'], row['colorHex'], row['arrivalTime'], row['is_general']),
                         ('Πράσινο', '#6aa84f', '07:30', False))
        original = planner.visit_snapshot([task], history)
        for changes in ({'colorName': 'Ροζ'}, {'is_general': False}, {'notes': history[0]['notes'] + ' extra'}):
            self.assertNotEqual(original, planner.visit_snapshot([task], [{**history[0], **changes}]))

    def test_multimonth_task_prefers_saved_reference_from_previous_calendar_month(self):
        task = {**self.task, 'period_months': 2, 'visit_target': 2}
        history = self.visit(date(2026, 11, 10), task=task) + self.visit(
            date(2026, 12, 18), task=task, startTime='12:00', endTime='14:00',
        )
        proposed, notices = self.plan(history, [task])
        self.assertFalse(notices)
        proposal, = proposed
        self.assertEqual(proposal.preferred_day, date(2027, 1, 18))
        self.assertEqual(proposal.rows[0]['startTime'], '12:00')

    def test_existing_earlier_visit_in_target_month_supplies_split_hours(self):
        history = self.visit(date(2026, 12, 4)) + self.visit(date(2026, 12, 18))
        current = self.visit(date(2027, 1, 5), startTime='11:00', endTime='12:00')
        current.append({**current[0], 'id': str(uuid.uuid4()), 'startTime': '13:00', 'endTime': '14:00'})
        proposed, _ = self.plan(history + current)
        proposal, = proposed
        self.assertEqual({(r['startTime'], r['endTime']) for r in proposal.rows},
                         {('11:00', '12:00'), ('13:00', '14:00')})

    def test_atomic_save_rechecks_strict_conflicts_and_writes_batch_once(self):
        client = Client()
        client.ctx.update(self.context)
        rows = self.visit(date(2027, 1, 5)) + self.visit(date(2027, 1, 20))
        client.ctx['assignments'] = self.visit(date(2027, 1, 20), endTime='09:00')
        with self.assertRaisesRegex(AssignmentSaveError, 'Επικάλυψη'):
            save_changes(client, [], rows, extra_validation=planner.validate_batch)
        self.assertFalse(any(name == 'save_assignment_changes' for name, _ in client.calls))
        client.ctx['assignments'] = []
        saved = save_changes(client, [], rows, extra_validation=planner.validate_batch)
        self.assertEqual(len(saved['rows']), 2)
        self.assertEqual(sum(name == 'save_assignment_changes' for name, _ in client.calls), 1)

    def test_management_preview_writes_only_on_confirmation(self):
        try:
            import pandas
            import pyarrow
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest('Streamlit AppTest is unavailable')

        import streamlit as st

        pattern = {'id': '85dc499e-b398-4f2e-8eac-62d9090be299', 'projectId': 'p', 'type': visits.TARGET_TYPE,
                   'startDate': '2026-11-01', 'notes': '{"name": "Υαλοπίνακες", "visit_target": 1}'}
        link = {'task_id': pattern['id'], 'visit_id': '82953a62-0eb7-4af0-9cb1-6ba98f3bde5b', 'name': 'Υαλοπίνακες'}
        previous = [{'id': 'old', 'projectId': 'p', 'employeeId': 'e', 'date': date(2026, 12, 4),
                     'startTime': '08:00', 'endTime': '10:00', 'notes': visits.combine_notes('', link)}]
        previous.append({**previous[0], 'id': 'older', 'date': date(2026, 11, 4)})
        context = {'assignments': [], 'leaves': [], 'rules': [], 'employees': [{'id': 'e', 'name': 'Μαρία'}]}

        def save(before, rows, *, extra_validation):
            assert not before and not extra_validation(rows, context)
            st.session_state.saved_count += len(rows)
            return rows

        client = SimpleNamespace(supabase=object(), save_assignment_batch=save)
        # Keep synthetic data providers active during fragment-only reruns.
        with patch.dict('sys.modules', {'utils': client}), patch.object(
            planner, 'read_visits', side_effect=lambda client, tasks, month: previous[1:] if month.month == 12 else previous
        ), patch.object(
            planner, 'read_task_versions', return_value=planner.task_versions([pattern])
        ), patch.object(planner, 'load_recurring_context', return_value=context):
            app = AppTest.from_string(f"""
from datetime import date
import streamlit as st
import periodic_visits as visits
pattern = {pattern!r}
st.session_state.setdefault('saved_count', 0)
visits.render_month_plan(visits.get_targets([pattern]), date(2026, 12, 1),
                         date(2026, 12, 10), {{'p': 'ISOMAT'}}, {{'e': 'Μαρία'}})
""").run()
            self.assertFalse(app.exception)
            app.button(key='periodic_generate_selected_month').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.dataframe[0].value['Πρόταση'].tolist(), ['04/12/2026'])
            self.assertEqual(app.session_state['saved_count'], 0)
            app.button(key='periodic_generate_month').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['saved_count'], 0)
            self.assertEqual(len(app.dataframe), 1)
            app.button(key='periodic_commit_month').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['saved_count'], 1)
            app.run()
            self.assertEqual(len(app.dataframe), 0)
            self.assertEqual(app.session_state['saved_count'], 1)
