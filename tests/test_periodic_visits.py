from copy import deepcopy
from datetime import date, time
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

import config
import periodic_visits as visits
from periodic_visits_runtime import load_periodic_visits
import placement_company
import placement_details
import placement_hours
import placement_roles
from test_placement_details import chart
from test_regression_smoke import get_source_functions


ROOT = Path(__file__).resolve().parents[1]


class PeriodicVisitRuntimeTests(unittest.TestCase):
    def test_live_update_loads_missing_features_from_disk_only_once(self):
        stale = ModuleType('periodic_visits')
        stale.render_management = lambda _: None
        with patch.dict('sys.modules', {'periodic_visits': stale}):
            loaded = load_periodic_visits()
            self.assertIs(loaded, stale)
            self.assertTrue(callable(loaded.spacing_review_control))
            self.assertTrue(callable(loaded.confirm_spacing))
            self.assertTrue(callable(loaded.target_for_period))
            with patch('periodic_visits_runtime.reload', side_effect=AssertionError('unexpected reload')):
                self.assertIs(load_periodic_visits(), loaded)


class PeriodicVisitTests(unittest.TestCase):
    def setUp(self):
        self.task_id = str(uuid.uuid4())
        self.pattern = {'id': self.task_id, 'projectId': 'p', 'type': visits.TARGET_TYPE,
                        'startDate': '2026-11-01',
                        'notes': json.dumps({'name': 'Υαλοπίνακες', 'monthly_target': 2, 'active': True})}
        self.task = visits.get_targets([self.pattern])[0]
        self.day = date(2026, 11, 18)
        self.link = visits.make_link(self.task_id, 'p', [self.pattern])
        self.row = dict(id='a', employeeId='e', projectId='p', date=self.day,
                        startTime='09:00', endTime='12:00', notes=visits.combine_notes('', self.link))

    def test_crew_bar_splits_and_vacancies_count_once_and_separate_visits_count_twice(self):
        rows = [self.row, {**self.row, 'id': 'b', 'employeeId': 'e2', 'endTime': '13:00'},
                {**self.row, 'id': 'vacancy', 'employeeId': ''}]
        self.assertEqual(len(visits.count_visits(self.task, rows, self.day)), 1)
        other = visits.make_link(self.task_id, 'p', [self.pattern])
        rows.append({**self.row, 'id': 'c', 'notes': visits.combine_notes('', other)})
        self.assertEqual(len(visits.count_visits(self.task, rows, self.day)), 2)
        self.assertEqual(visits.remaining_visits([self.task], rows, self.day), 0)
        self.assertEqual(len(chart(rows)[1]), 3)  # one hours split plus a separate visit

    def test_linked_sites_with_the_same_names_resolve_current_addresses_without_rekeying_bars(self):
        def pattern_at(address, pattern_id):
            return {**self.pattern, 'id': pattern_id, 'notes': json.dumps({
                **json.loads(self.pattern['notes']), 'address': address,
            })}

        patterns = [pattern_at('Εγνατία 10', self.task_id), pattern_at('Τσιμισκή 20', str(uuid.uuid4()))]
        tasks = visits.get_targets(patterns)
        self.assertNotEqual(visits.task_label(tasks[0], {'p': 'GOODYS'}), visits.task_label(tasks[1], {'p': 'GOODYS'}))
        self.assertTrue(visits._task_exists(tasks, 'p', {'name': 'υαλοπίνακες', 'address': '  ΕΓΝΑΤΊΑ  10 '}))
        self.assertFalse(visits._task_exists(tasks, 'p', {'name': 'Υαλοπίνακες', 'address': 'Μητροπόλεως 25'}))
        rows = [self.row, {
            **self.row, 'id': 'b', 'notes': visits.combine_notes('', visits.make_link(
                patterns[1]['id'], 'p', patterns,
            )),
        }]
        _, before, _ = chart(rows, periodic_patterns=patterns)
        patterns[0] = pattern_at('Εγνατία 12', self.task_id)
        _, after, export = chart(rows, periodic_patterns=patterns)
        self.assertEqual(list(before), list(after))
        self.assertEqual([group['ProjectDetails']['address'] for group in after.values()],
                         ['Εγνατία 12', 'Τσιμισκή 20'])
        self.assertIn('Εγνατία 12', export[0]['Έργο'])
        self.assertEqual(visits.split_notes(rows[0]['notes'])[1]['task_id'], self.task_id)

    def test_cancel_delete_move_month_and_unlink_recalculate_from_assignments(self):
        self.assertEqual(self.task['period_months'], 1)  # persisted monthly-only format
        self.assertEqual(visits.remaining_visits([self.task], [self.row], self.day), 1)
        for rows in ([], [{**self.row, 'is_cancelled': True}],
                     [{**self.row, 'date': date(2026, 12, 1)}],
                     [{**self.row, 'notes': visits.combine_notes(self.row['notes'], None)}],
                     [{**self.row, 'projectId': 'other'}]):
            self.assertEqual(visits.remaining_visits([self.task], rows, self.day), 2)
        moved = [{**self.row, 'date': date(2026, 12, 1)}]
        self.assertEqual(visits.remaining_visits([self.task], moved, date(2026, 12, 1)), 1)
        self.assertEqual(visits.remaining_visits([self.task], [], date(2026, 10, 1)), 0)

    def test_bimonthly_visits_count_in_either_month_and_reset_at_the_boundary(self):
        task = {**self.task, 'start': date(2026, 12, 1), 'period_months': 2, 'visit_target': 1}
        december = date(2026, 12, 31)
        january = date(2027, 1, 31)
        february = date(2027, 2, 1)
        row = {**self.row, 'date': january}
        self.assertEqual(visits.period_bounds(task, january), (date(2026, 12, 1), february))
        self.assertEqual(visits.remaining_visits([task], [row], december), 0)
        self.assertEqual(visits.remaining_visits([task], [row], january), 0)
        self.assertEqual(visits.remaining_visits([task], [row], february), 1)

    def test_semiannual_counter_includes_the_last_day_and_excludes_neighboring_periods(self):
        task = {**self.task, 'period_months': 6}
        days = [date(2026, 10, 31), date(2026, 11, 1), date(2027, 4, 30), date(2027, 5, 1)]
        rows = [{**self.row, 'date': day, 'id': str(i)} for i, day in enumerate(days)]
        self.assertEqual(visits.count_visits(task, rows, days[0]), [])
        cycle = visits.count_visits(task, rows, date(2027, 2, 15))
        self.assertEqual([day for (day, _), _ in cycle], days[1:3])
        self.assertEqual(visits.remaining_visits([task], rows, days[-1]), 1)

    def test_previous_calendar_month_does_not_follow_the_visit_cycle(self):
        task = {**self.task, 'start': date(2026, 11, 1), 'period_months': 6}
        december = {**self.row, 'date': date(2026, 12, 31)}
        rows = [self.row, december, {**december, 'id': 'crew'},
                {**december, 'id': 'cancelled', 'is_cancelled': True},
                {**december, 'id': 'unlinked', 'notes': ''},
                {**december, 'id': 'january', 'date': date(2027, 1, 1)}]
        previous, = visits.previous_month_visits(task, rows, date(2027, 1, 22))
        self.assertEqual(previous[0][0], date(2026, 12, 31))
        self.assertEqual([r['id'] for r in previous[1]], ['a', 'crew'])
        self.assertEqual(len(visits.count_visits(task, rows, date(2027, 1, 1))), 3)

    def test_optional_defaults_are_copied_into_new_placement(self):
        from test_ui_storage import State

        self.assertEqual(visits._placement_defaults(None, None, []), {})
        with self.assertRaises(ValueError):
            visits._placement_defaults(time(8), None, [])
        with self.assertRaises(ValueError):
            visits._placement_defaults(time(12), time(8), [])

        defaults = visits._placement_defaults(time(8, 15), time(12), ['e'], 'manifest',
                                             color='Μωβ', arrival=time(7, 55), general=True)
        state = State()
        ui = SimpleNamespace(session_state=state, switch_page=Mock())
        with patch.dict('sys.modules', {'streamlit': ui}), patch(
            'gantt_helpers.get_local_today', return_value=date(2026, 12, 1),
        ):
            visits.prepare_new_placement({**self.task, 'placement_defaults': defaults}, date(2026, 12, 1))
        self.assertEqual(state.qa_form_prefill, {
            'first_date': date(2026, 12, 1), 'project_id': 'p',
            'periodic_task_id': self.task_id, 'employee_ids': ['e'],
            'start_time': '08:15', 'end_time': '12:00', 'company': 'manifest',
            'color': 'Μωβ', 'arrival_time': '07:55', 'is_general': True, 'use_arrival': True,
        })
        ui.switch_page.assert_called_once_with('pages/1_Gantt_Dashboard.py')

    def test_periodic_company_defaults_to_blue_and_can_be_overridden(self):
        from test_ui_storage import State

        defaults = visits._placement_defaults(None, None, [], "truework")
        pattern = {**self.pattern, 'notes': json.dumps({**json.loads(self.pattern['notes']),
                                                       'placement_defaults': defaults})}
        task, = visits.get_targets([pattern])
        state = State()
        ui = SimpleNamespace(session_state=state, switch_page=Mock())
        with patch.dict('sys.modules', {'streamlit': ui}):
            visits.prepare_new_placement(task, date(2026, 12, 1))
        self.assertEqual((state.qa_form_prefill['company'], state.qa_form_prefill['color']), ("truework", "Μπλε"))
        resolve = placement_company.for_placement
        for choice, expected in ((placement_company.FROM_PERIODIC_TASK, "truework"), ("manifest", "manifest"), ("", "")):
            self.assertEqual(resolve(choice, config.BLUE_STACK_HEX, self.task_id, [pattern]), expected)
        self.assertEqual(resolve(placement_company.FROM_PERIODIC_TASK, config.BASIC_COLORS["Κίτρινο"],
                                 self.task_id, [pattern]), "")

    def test_semiannual_deadline_is_shown_from_30_days_and_only_for_missing_visits(self):
        task = {**self.task, 'period_months': 6}
        first_notice_day = date(2027, 3, 31)
        self.assertEqual(visits.semiannual_deadlines([task], [], date(2027, 3, 30)), [])
        row = {**self.row, 'date': date(2027, 4, 30)}
        crew = [row, {**row, 'id': 'b', 'employeeId': 'e2'}]
        notice, = visits.semiannual_deadlines([task], crew, first_notice_day)
        self.assertEqual(notice['deadline'], row['date'])
        self.assertEqual(notice['days_left'], 30)
        self.assertEqual(notice['remaining'], 1)
        fulfilled = {**task, 'visit_target': 1}
        self.assertEqual(visits.semiannual_deadlines([fulfilled], crew, first_notice_day), [])
        cancelled = [{**row, 'is_cancelled': True}]
        notice, = visits.semiannual_deadlines([fulfilled], cancelled, row['date'])
        self.assertEqual(notice['days_left'], 0)

    def test_overdue_cycle_survives_reset_even_if_next_cycle_is_scheduled(self):
        task = {**self.task, 'period_months': 6, 'visit_target': 1}
        today = date(2027, 5, 1)
        row = {**self.row, 'date': date(2027, 5, 2)}
        notice, = visits.semiannual_deadlines([task], [row], today)
        self.assertEqual(notice['start'], date(2026, 11, 1))
        self.assertEqual(notice['deadline'], date(2027, 4, 30))
        self.assertEqual(notice['days_left'], -1)
        self.assertEqual(notice['remaining'], 1)
        inactive = {**task, 'active': False}
        self.assertEqual(visits.semiannual_deadlines([inactive, self.task], [], today), [])

    def test_exception_changes_only_selected_cycle_and_its_deadline_notice(self):
        task = {**self.task, 'period_months': 6, 'visit_target': 1}
        bounds = visits.period_bounds(task, self.day)
        with self.assertRaises(ValueError):
            visits.updated_exception(task, bounds, 1, ' ')
        task['period_exceptions'] = visits.updated_exception(task, bounds, 1, 'Κλειστό το έργο')
        self.assertEqual(visits.remaining_visits([task], [], date(2027, 4, 1)), 0)
        self.assertEqual(visits.remaining_visits([task], [], date(2027, 5, 1)), 1)
        self.assertEqual(visits.semiannual_deadlines([task], [], date(2027, 5, 1)), [])
        task['period_exceptions'] = visits.updated_exception(task, bounds, 0, '')
        self.assertEqual(len(visits.semiannual_deadlines([task], [], date(2027, 5, 1))), 1)

    def test_spacing_checks_neighbors_across_months_and_ignores_crew_duplicates(self):
        info = json.loads(self.pattern['notes'])
        info.update(min_gap_days=10, max_gap_days=20)
        pattern = {**self.pattern, 'notes': json.dumps(info)}
        next_link = visits.make_link(self.task_id, 'p', [pattern])
        existing = [self.row, {**self.row, 'id': 'b', 'employeeId': 'e2'}]
        candidate = {**self.row, 'id': 'next', 'notes': visits.combine_notes('', next_link)}
        for target, expected in ((date(2026, 11, 25), 'ελάχιστο 10'),
                                 (date(2026, 11, 28), None),
                                 (date(2026, 12, 8), None),
                                 (date(2026, 12, 9), 'μέγιστο 20')):
            warnings = visits.spacing_warnings([pattern], existing, [], [{**candidate, 'date': target}])
            if expected:
                warning, = warnings
                self.assertIn(expected, warning)
            else:
                self.assertEqual(warnings, [])
        self.assertEqual(visits.spacing_warnings([pattern], existing, [], [{**candidate, 'is_cancelled': True}]), [])

    def test_spacing_detects_new_gap_after_rescheduling_or_cancelling(self):
        info = json.loads(self.pattern['notes'])
        info.update(max_gap_days=20)
        pattern = {**self.pattern, 'notes': json.dumps(info)}
        middle = {**self.row, 'id': 'middle', 'date': date(2026, 12, 1),
                  'notes': visits.combine_notes('', visits.make_link(self.task_id, 'p', [pattern]))}
        last = {**self.row, 'id': 'last', 'date': date(2026, 12, 16),
                'notes': visits.combine_notes('', visits.make_link(self.task_id, 'p', [pattern]))}
        before = [self.row, middle, last]
        cancelled = {**middle, 'is_cancelled': True}
        warning, = visits.spacing_warnings([pattern], before, [middle], [cancelled])
        self.assertIn('Απόσταση 28 ημερών (μέγιστο 20)', warning)
        self.assertEqual(visits.spacing_warnings([pattern], before, [middle], [{**middle, 'employeeId': 'e2'}]), [])

    def test_note_updates_preserve_metadata_and_multiday_copy_uses_new_visits(self):
        notes = placement_hours.combine_notes(placement_roles.combine_notes(
            placement_details.combine_notes('Κλειδιά [Άδεια: Άννα]', {'address': 'Εγνατία 10'}),
            {'supervisor': 'Νίκος'}), 6.5)
        linked = visits.combine_notes(notes, self.link)
        self.assertEqual(visits.split_notes(linked), (notes, self.link))
        self.assertEqual(visits.combine_notes(linked, None), notes)
        bulk = get_source_functions(ROOT / 'retired_pages/8_Bulk_Gantt.py', ('build_delta',), {
            'placement_roles': placement_roles, 'placement_details': placement_details, 're': __import__('re')})
        updated = bulk['build_delta']({'notes': linked}, 'Αντικατάσταση παρατήρησης', {'notes': 'Νέα'})['notes']
        self.assertEqual(visits.split_notes(updated)[1], self.link)
        links = visits.links_for_dates(self.task_id, 'p', [self.pattern], [self.day, date(2026, 11, 19)], self.link)
        self.assertEqual(links[self.day], self.link)
        self.assertNotEqual(links[self.day]['visit_id'], links[date(2026, 11, 19)]['visit_id'])
        with self.assertRaises(ValueError):
            visits.make_link(self.task_id, 'other', [self.pattern])

    def test_target_is_not_a_fixed_recurring_schedule(self):
        from test_ui_storage import RecurringFlowTests
        flow = RecurringFlowTests()
        module = flow.setup_flow()
        flow.state.recurring_patterns = [deepcopy(self.pattern)]
        with patch.dict('sys.modules', {'utils': flow.utils}), patch.object(module, 'load_recurring_context') as load:
            module.auto_extend_recurring_patterns()
        load.assert_not_called()
        self.assertEqual(flow.state.assignments, [])


try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


@unittest.skipIf(AppTest is None, 'Install Streamlit UI dependencies')
class PeriodicVisitFormTests(unittest.TestCase):
    def test_changed_gap_requires_a_fresh_confirmation_before_saving(self):
        source = '''
from datetime import date
import json
import streamlit as st
import periodic_visits as visits
task_id = '00000000-0000-4000-8000-000000000001'
st.session_state.recurring_patterns = [dict(
    id=task_id, projectId='p', type=visits.TARGET_TYPE, startDate='2026-11-01',
    notes=json.dumps(dict(name='Υαλοπίνακες', visit_target=2, min_gap_days=10)))]
link = dict(task_id=task_id, visit_id='00000000-0000-4000-8000-000000000002', name='Υαλοπίνακες')
st.session_state.assignments = [dict(id='a', projectId='p', date=date(2026, 11, 16),
    notes=visits.combine_notes('', link))]
st.session_state.setdefault('saved_days', [])
with st.form('placement'):
    day = st.date_input('Ημερομηνία', value=date(2026, 11, 18))
    save = st.form_submit_button('Καταχώρηση')
    override = visits.spacing_review_control('placement')
    if save or override:
        next_link = visits.make_link(task_id, 'p', st.session_state.recurring_patterns)
        row = dict(id='b', projectId='p', date=day, notes=visits.combine_notes('', next_link))
        visits.confirm_spacing([], [row], 'placement', override=override)
        st.session_state.saved_days.append(day)
'''
        app = AppTest.from_string(source).run()
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['saved_days'], [])
        self.assertIn('Απόσταση 2 ημερών', app.warning[0].value)
        app.date_input[0].set_value(date(2026, 11, 20))
        next(b for b in app.button if b.label == 'Αποθήκευση με απόκλιση').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['saved_days'], [])
        self.assertIn('Απόσταση 4 ημερών', app.warning[0].value)
        next(b for b in app.button if b.label == 'Αποθήκευση με απόκλιση').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['saved_days'], [date(2026, 11, 20)])

    def test_manual_holiday_placement_is_saved_without_a_holiday_confirmation(self):
        source = '''
from datetime import date
import streamlit as st
import periodic_visits as visits
st.session_state.setdefault('saved', [])
with st.form('placement'):
    save = st.form_submit_button('Καταχώρηση')
    override = visits.spacing_review_control('placement')
    if save or override:
        row = dict(id='b', projectId='p', date=date(2027, 1, 6), startTime='09:00', endTime='11:00')
        visits.confirm_spacing([], [row], 'placement', override=override)
        st.session_state.saved.append(row)
'''
        app = AppTest.from_string(source).run()
        app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state['saved']), 1)
        self.assertFalse(app.warning)

    def test_management_confirms_storage_before_showing_new_target(self):
        source = '''
from datetime import date
import streamlit as st
from types import SimpleNamespace
from unittest.mock import Mock, patch
from assignment_store import serial
import gantt_helpers
import periodic_bar_updates
import periodic_visits
st.session_state.setdefault('recurring_patterns', [])
st.session_state.setdefault('projects', [{'id': 'p', 'name': 'ISOMAT'}])
st.session_state.setdefault('employees', [])
st.session_state.setdefault('assignments', [])
st.checkbox('Αποτυχία βάσης', key='fail_db')
def read_scope(client, project, first):
    return [serial(row) for row in st.session_state.assignments
            if row['projectId'] == project and (first is None or row['date'] >= first)]
def rename(name, params):
    if name == 'save_periodic_settings':
        source = next(row for row in st.session_state.recurring_patterns if row['id'] == params['p_task_id'])
        change = params['p_project_change']
        rows = (params['p_bar_edit'] or {}).get('records', [])
        project = None
        moved = []
        if change['kind'] == 'reassign':
            assert change['target_id'] == 'chain'
            assert change['ids'] == ['future', 'past']
            assert params['p_bar_edit']['from'] == '2026-12-17'
            moved = change['ids']
            source = {**source, 'projectId': 'chain'}
            rows = [{**row, 'projectId': 'chain'} for row in rows]
        else:
            assert change == {'kind': 'rename', 'old_name': 'ISOMAT', 'new_name': 'GOODYS'}
            project = {**st.session_state.projects[0], 'name': 'GOODYS'}
        return SimpleNamespace(execute=lambda: SimpleNamespace(data={
            'request_id': params['p_request_id'], 'rows': rows, 'deleted_ids': [],
            'moved_ids': moved, 'project': project, 'pattern': {**source, 'notes': params['p_notes']},
        }))
    if name == 'save_periodic_edit':
        st.session_state.test_scope_first = params['p_from']
        return SimpleNamespace(execute=lambda: SimpleNamespace(data={
            'request_id': params['p_request_id'], 'rows': params['p_records'], 'deleted_ids': [],
            'pattern': {**st.session_state.recurring_patterns[0], 'notes': params['p_notes']},
        }))
    raise AssertionError(name)
class Query:
    def insert(self, data):
        self.data = data
        return self
    def update(self, data):
        self.data = data
        return self
    def eq(self, field, value):
        if field == 'notes':
            assert value == st.session_state.recurring_patterns[0]['notes']
        return self
    def execute(self):
        if st.session_state.fail_db:
            raise RuntimeError('offline')
        return SimpleNamespace(data=[self.data])
fake = SimpleNamespace(supabase=SimpleNamespace(table=lambda _: Query(), rpc=rename),
    serialize_dates=lambda data: data, mark_data_changed=lambda: None,
    touch_app_sync_state=lambda: None, log_activity=lambda *args, **kwargs: None)
with patch.dict('sys.modules', {'utils': fake}), patch.object(
    periodic_bar_updates, '_read_scope', side_effect=read_scope,
), patch('periodic_email_export.render_download'), patch(
    'periodic_project_moves._read_scope', side_effect=lambda client, project: read_scope(client, project, None),
), patch.object(
    gantt_helpers, 'get_local_today', return_value=date(2026, 12, 17),
):
    periodic_visits.render_management(True)
'''
        app = AppTest.from_string(source).run()
        app.checkbox(key='fail_db').set_value(True).run()
        next(t for t in app.text_input if t.label == 'Όνομα εργασίας').set_value('Υαλοπίνακες')
        next(b for b in app.button if b.label == 'Δημιουργία').click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.error)
        self.assertEqual(app.session_state['recurring_patterns'], [])
        app.checkbox(key='fail_db').set_value(False).run()
        next(t for t in app.text_input if t.label == 'Όνομα εργασίας').set_value('Υαλοπίνακες')
        next(s for s in app.selectbox if s.label == 'Συχνότητα').set_value(6)
        next(t for t in app.text_input if t.label == 'Διεύθυνση').set_value('Τσιμισκή 20')
        next(t for t in app.text_area if t.label == 'Περιγραφή εργασιών').set_value('Υαλοπίνακες και πλαίσια')
        next(b for b in app.button if b.label == 'Δημιουργία').click().run()
        self.assertFalse(app.exception)
        tasks = visits.get_targets(app.session_state['recurring_patterns'])
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]['visit_target'], 1)
        self.assertEqual(tasks[0]['period_months'], 6)
        self.assertTrue(any(metric.label == 'Απομένουν' and metric.value == '1' for metric in app.metric))
        self.assertTrue(any('Ανά εξάμηνο' in caption.value for caption in app.caption))
        self.assertEqual(tasks[0]['address'], 'Τσιμισκή 20')
        self.assertEqual(tasks[0]['description'], 'Υαλοπίνακες και πλαίσια')
        notes = visits.combine_notes('', visits.make_link(
            tasks[0]['id'], 'p', app.session_state['recurring_patterns'],
        ))
        app.session_state.assignments = [
            {'id': ident, 'projectId': 'p', 'date': date(2026, 12, day),
             'startTime': '09:00', 'endTime': '11:00', 'notes': notes, 'employeeId': ''}
            for ident, day in [('past', 16), ('future', 18)]
        ]
        app.run()

        edit, = [expander for expander in app.expander if expander.label.startswith('✏️ Επεξεργασία')]
        next(t for t in edit.text_input if t.label == 'Όνομα εργασίας').set_value('Νέο όνομα')
        next(t for t in edit.text_input if t.label == 'Διεύθυνση').set_value('Εγνατία 10')
        next(t for t in edit.text_area if t.label == 'Περιγραφή εργασιών').set_value('Εξωτερικοί υαλοπίνακες')
        next(b for b in edit.button if b.label == 'Αποθήκευση ρύθμισης').click().run()
        self.assertFalse(app.exception)
        edited, = visits.get_targets(app.session_state['recurring_patterns'])
        self.assertEqual(edited['id'], tasks[0]['id'])
        self.assertEqual(edited['name'], 'Νέο όνομα')
        self.assertEqual(edited['address'], 'Εγνατία 10')
        self.assertEqual(edited['description'], 'Εξωτερικοί υαλοπίνακες')
        self.assertEqual(edited['period_months'], 6)
        self.assertEqual(app.session_state.test_scope_first, '2026-12-17')
        saved = {row['id']: row for row in app.session_state.assignments}
        self.assertEqual(placement_details.split_notes(saved['future']['notes'])[1]['address'], 'Εγνατία 10')
        self.assertEqual(saved['past']['notes'], notes)

        edit, = [expander for expander in app.expander if expander.label.startswith('✏️ Επεξεργασία')]
        next(t for t in edit.selectbox if t.label == 'Χρώμα μπάρας (προαιρετικό)').set_value('Μωβ')
        next(t for t in edit.checkbox if t.label == 'Ενημέρωση μπαρών και για προηγούμενες ημέρες').set_value(True)
        next(b for b in edit.button if b.label == 'Αποθήκευση ρύθμισης').click().run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.session_state.test_scope_first)
        self.assertEqual({row['colorName'] for row in app.session_state.assignments}, {'Μωβ'})
        edited, = visits.get_targets(app.session_state['recurring_patterns'])

        edit, = [expander for expander in app.expander if expander.label.startswith('✏️ Επεξεργασία')]
        project_name = next(t for t in edit.text_input if t.label == 'Όνομα έργου / πελάτη')
        self.assertEqual(project_name.value, 'ISOMAT')
        project_name.set_value(' GOODYS ')
        next(t for t in edit.text_area if t.label == 'Περιγραφή εργασιών').set_value('Νέα περιγραφή')
        submit, = edit.button
        self.assertEqual(submit.label, 'Αποθήκευση ρύθμισης')
        submit.click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.projects, [{'id': 'p', 'name': 'GOODYS'}])
        renamed_task, = visits.get_targets(app.session_state.recurring_patterns)
        self.assertEqual(renamed_task['id'], edited['id'])
        self.assertEqual(renamed_task['description'], 'Νέα περιγραφή')

        def create_site(address):
            new, = [expander for expander in app.expander if expander.label == '➕ Νέα περιοδική εργασία']
            next(t for t in new.text_input if t.label == 'Όνομα εργασίας').set_value('Νέο όνομα')
            next(t for t in new.text_input if t.label == 'Διεύθυνση').set_value(address)
            next(b for b in new.button if b.label == 'Δημιουργία').click().run()
            self.assertFalse(app.exception)

        create_site('Τσιμισκή 20')
        create_site('Μητροπόλεως 25')
        tasks = visits.get_targets(app.session_state.recurring_patterns)
        self.assertEqual({task['project_id'] for task in tasks}, {'p'})
        self.assertEqual({task['address'] for task in tasks}, {'Εγνατία 10', 'Τσιμισκή 20', 'Μητροπόλεως 25'})
        self.assertEqual(len(tasks), 3)
        create_site('ΤΣΙΜΙΣΚΉ  20')
        self.assertTrue(app.error)
        self.assertEqual(len(app.session_state.recurring_patterns), 3)

        first = next(task for task in tasks if task['address'] == 'Εγνατία 10')
        other = next(task for task in tasks if task['address'] == 'Τσιμισκή 20')
        other_link = visits.make_link(other['id'], 'p', app.session_state.recurring_patterns)
        app.session_state.projects = [*app.session_state.projects, {'id': 'chain', 'name': 'EVEREST'}]
        app.session_state.assignments = [*app.session_state.assignments, {
            **app.session_state.assignments[0], 'id': 'another-location',
            'notes': visits.combine_notes('', other_link),
        }]
        app.run()
        edit, = [expander for expander in app.expander
                 if expander.label.startswith('✏️ Επεξεργασία') and 'Εγνατία 10' in expander.label]
        next(t for t in edit.text_input if t.label == 'Όνομα έργου / πελάτη').set_value(' everest ')
        next(t for t in edit.text_input if t.label == 'Διεύθυνση').set_value('Βενιζέλου 11')
        next(t for t in edit.checkbox if t.label == 'Ενημέρωση μπαρών και για προηγούμενες ημέρες').set_value(False)
        next(b for b in edit.button if b.label == 'Αποθήκευση ρύθμισης').click().run()
        self.assertFalse(app.exception)
        saved = {task['id']: task for task in visits.get_targets(app.session_state.recurring_patterns)}
        self.assertEqual((saved[first['id']]['project_id'], saved[first['id']]['address']), ('chain', 'Βενιζέλου 11'))
        self.assertEqual(saved[other['id']]['project_id'], 'p')
        self.assertEqual({row['id']: row['projectId'] for row in app.session_state.assignments},
                         {'past': 'chain', 'future': 'chain', 'another-location': 'p'})
        assignments = {row['id']: row for row in app.session_state.assignments}
        self.assertEqual(placement_details.split_notes(assignments['future']['notes'])[1]['address'], 'Βενιζέλου 11')
        self.assertEqual([project['name'] for project in app.session_state.projects], ['GOODYS', 'EVEREST'])

    def test_management_creates_project_once_and_shows_previous_month_visits(self):
        source = """
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
import streamlit as st
import periodic_visits
import gantt_helpers
st.session_state.setdefault('recurring_patterns', [])
st.session_state.setdefault('projects', [])
st.session_state.setdefault('employees', [
    {'id': 'a', 'name': 'Άννα'},
    {'id': 'old', 'name': 'Νίκος', 'status': 'Ανενεργός'},
])
st.session_state.setdefault('assignments', [])
st.checkbox('Αποτυχία εργασίας', key='fail_task')
class Query:
    def __init__(self, table):
        self.table = table
    def insert(self, data):
        self.data = data
        return self
    def execute(self):
        if self.table == 'recurring_patterns' and st.session_state.fail_task:
            raise RuntimeError('offline')
        return SimpleNamespace(data=[self.data])
fake = SimpleNamespace(supabase=SimpleNamespace(table=Query),
    serialize_dates=lambda data: data, mark_data_changed=lambda: None,
    touch_app_sync_state=lambda: None, log_activity=lambda *args: None)
with patch.dict('sys.modules', {'utils': fake}), patch.object(
        gantt_helpers, 'get_local_today', return_value=date(2026, 12, 1)):
    periodic_visits.render_management(True)
"""
        app = AppTest.from_string(source).run()
        app.checkbox(key='fail_task').set_value(True).run()

        def fields():
            next(t for t in app.text_input if t.label.startswith('Όνομα νέου')).set_value('Νέο έργο')
            next(t for t in app.text_input if t.label == 'Όνομα εργασίας').set_value('Υαλοπίνακες')
            next(s for s in app.selectbox if s.label == 'Συχνότητα').set_value(2)
            next(s for s in app.selectbox if s.label == 'Εταιρεία υαλοπινάκων').set_value('manifest')
            next(d for d in app.date_input if d.label == 'Μήνας έναρξης').set_value(date(2026, 11, 1))
            app.time_input[0].set_value(time(8, 15))
            app.time_input[1].set_value(time(12))
            next(t for t in app.time_input if t.label == 'Ώρα προσέλευσης (προαιρετικό)').set_value(time(7, 55))
            next(t for t in app.selectbox if t.label == 'Χρώμα μπάρας (προαιρετικό)').set_value('Μωβ')
            next(t for t in app.checkbox if t.label == 'Γενικός').set_value(True)
            self.assertEqual(app.multiselect[0].options, ['Άννα'])
            app.multiselect[0].set_value(['a'])

        fields()
        next(b for b in app.button if b.label == 'Δημιουργία').click().run()
        self.assertFalse(app.exception)
        self.assertTrue(app.error)
        self.assertEqual(app.session_state['recurring_patterns'], [])
        saved_project, = app.session_state['projects']

        app.checkbox(key='fail_task').set_value(False).run()
        fields()
        next(b for b in app.button if b.label == 'Δημιουργία').click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state['projects'], [saved_project])
        task, = visits.get_targets(app.session_state['recurring_patterns'])
        self.assertEqual(task['project_id'], saved_project['id'])
        self.assertEqual(task['placement_defaults'], {
            'start_time': '08:15', 'end_time': '12:00', 'employee_ids': ['a'], 'company': 'manifest',
            'color': 'Μωβ', 'arrival_time': '07:55', 'is_general': True,
        })
        self.assertEqual(app.session_state['assignments'], [])
        link = visits.make_link(task['id'], saved_project['id'], app.session_state['recurring_patterns'])
        app.session_state['assignments'] = [{
            'id': 'visit', 'projectId': saved_project['id'], 'employeeId': 'a', 'date': date(2026, 11, 23),
            'startTime': '08:15', 'endTime': '12:00', 'notes': visits.combine_notes('', link),
        }]
        app.run()
        self.assertFalse(app.exception)
        self.assertTrue(any('Προηγούμενος μήνας · 11/2026 · 1' in m.value for m in app.markdown))
        self.assertEqual(len([b for b in app.button if b.label == 'Άνοιγμα μπάρας']), 2)

    def test_week_editor_shows_existing_linked_address_and_saves_new_site_when_relinked(self):
        setup = PeriodicVisitTests()
        setup.setUp()
        site_ids = [setup.task_id, str(uuid.uuid4())]
        sites = ('Εγνατία 10', 'Τσιμισκή 20')
        patterns = [
            {**setup.pattern, 'id': pid, 'projectId': 'p1',
             'notes': json.dumps({'name': 'Υαλοπίνακες', 'visit_target': 1, 'address': address})}
            for pid, address in zip(site_ids, sites)
        ]
        rows = [{**setup.row, 'projectId': 'p1', 'date': date(2026, 11, 16), 'employeeId': 'e1',
                 'colorName': 'Πράσινο', 'colorHex': '#15803d',
                 'notes': placement_details.combine_notes(setup.row['notes'], {'address': 'Παλιά διεύθυνση'})}]
        app = AppTest.from_file(str(ROOT / 'tests/fixtures/gantt_forms_app.py'))
        app.session_state['fixture_headless'] = True
        app.session_state['fixture_persist'] = True
        app.session_state['recurring_patterns'] = patterns
        app.session_state['assignments'] = rows
        app.run()
        app.selectbox(key='edit_bar_select_widget').set_value(app.session_state['fixture_group_keys'][0]).run()
        self.assertFalse(app.exception)
        address = next(widget for widget in app.text_input if widget.label == 'Διεύθυνση')
        self.assertEqual(address.value, sites[0])
        self.assertTrue(address.proto.disabled)
        selector = next(widget for widget in app.selectbox if widget.label.startswith('Περιοδική εργασία'))
        self.assertTrue(all(any(site in text for text in selector.options) for site in sites))
        selector.set_value(site_ids[1])
        next(button for button in app.button if button.label == '💾 Αποθήκευση').click().run()
        self.assertFalse(app.exception)
        saved, = app.session_state['assignments']
        self.assertEqual(placement_details.split_notes(saved['notes'])[1]['address'], sites[1])
        self.assertEqual(visits.split_notes(saved['notes'])[1]['task_id'], site_ids[1])

    def test_link_existing_crew_reload_and_unlink_in_both_forms(self):
        for view in ('desktop', 'mobile'):
            with self.subTest(view=view):
                setup = PeriodicVisitTests()
                setup.setUp()
                pattern = {**setup.pattern, 'projectId': 'p1'}
                def app_for(records=None):
                    app = AppTest.from_file(str(ROOT / 'tests/fixtures/gantt_forms_app.py'))
                    app.session_state['fixture_headless'] = True
                    app.session_state['fixture_persist'] = True
                    app.session_state['recurring_patterns'] = [pattern]
                    if records is not None:
                        app.session_state['assignments'] = records
                    app.run()
                    if view == 'mobile':
                        next(s for s in app.selectbox if s.label == 'Έκδοση').set_value(view).run()
                    key = 'edit_bar_select_widget' if view == 'desktop' else 'mobile_edit_select_widget'
                    app.selectbox(key=key).set_value(app.session_state['fixture_group_keys'][0]).run()
                    self.assertFalse(app.exception)
                    return app
                app = app_for()
                selector = lambda: next(s for s in app.selectbox if s.label.startswith('Περιοδική εργασία'))
                selector().set_value(setup.task_id)
                next(b for b in app.button if b.label == '💾 Αποθήκευση').click().run()
                self.assertFalse(app.exception)
                rows = app.session_state['save_calls'][-1]['new']
                links = [visits.split_notes(row['notes'])[1] for row in rows]
                self.assertEqual(links[0], links[1])
                self.assertEqual(links[0]['task_id'], setup.task_id)
                app = app_for(app.session_state['assignments'])
                self.assertEqual(selector().value, setup.task_id)
                selector().set_value('')
                next(b for b in app.button if b.label == '💾 Αποθήκευση').click().run()
                self.assertFalse(app.exception)
                self.assertTrue(all(visits.split_notes(r['notes'])[1] is None
                                    for r in app.session_state['save_calls'][-1]['new']))
