from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import placement_hours as hours
from assignment_audit import format_assignment_changes
from test_placement_details import chart
from test_regression_smoke import get_source_functions


ROOT = Path(__file__).resolve().parents[1]


class ActualHoursTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(id='a', employeeId='e', projectId='p', date='2026-11-16',
                        startTime='09:00', endTime='17:00', notes='Κλειδιά [Επόπτης: Νίκος]')

    def test_override_zero_clear_and_overnight_fallback(self):
        for value, expected in ((None, 8), (6.5, 6.5), (0, 0)):
            saved = {**self.row, 'notes': hours.combine_notes(self.row['notes'], value)}
            self.assertEqual(hours.counted_hours(saved), expected)
            self.assertEqual(hours.combine_notes(saved['notes'], None), self.row['notes'])
        self.assertEqual(hours.counted_hours({**self.row, 'startTime': '22:00', 'endTime': '02:00'}), 4)
        self.assertEqual(hours.counted_hours({**saved, 'is_cancelled': True}), 0)
        self.assertEqual(hours.normalize('6,5'), 6.5)
        for invalid in (-1, 25, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                hours.normalize(invalid)

    def test_different_actual_hours_are_not_merged_or_exposed_as_notes(self):
        first = {**self.row, 'notes': hours.combine_notes('', 6.5)}
        second = {**first, 'id': 'b', 'employeeId': 'e2', 'notes': hours.combine_notes('', 0)}
        _, groups, _ = chart([first, second])
        self.assertEqual(len(groups), 2)
        self.assertEqual({g['ActualHours'] for g in groups.values()}, {0, 6.5})
        self.assertTrue(all('Πραγματικές ώρες' not in g['Notes'] for g in groups.values()))
        log = format_assignment_changes([self.row], [first])
        self.assertIn('Πραγματικές ώρες: (κενό) → 6.5', log)

    def test_stadium_actual_hours_share_a_bar_and_only_no_shows_are_hidden(self):
        import stadium_tracking as tracking

        day = date(2026, 11, 16)
        first = dict(self.row, colorHex="#f1c232",
                     notes=hours.combine_notes("", 5))
        second = dict(first, id="b", employeeId="e2", notes=hours.combine_notes("", 0))
        records = [first, second]
        _, groups, _ = chart(records, project_name="ΑΡΗΣ ΓΗΠΕΔΟ")
        [intact] = groups.values()
        self.assertIsNone(intact["ActualHours"])
        self.assertEqual(intact["EmployeeIds"], ["e", "e2"])
        absent = tracking.assignment_attendance_key(dict(second, date=day))
        _, groups, exported = chart(records, project_name="ΑΡΗΣ ΓΗΠΕΔΟ", stadium_absences={absent})
        [visible] = groups.values()
        self.assertEqual(visible["Key"], intact["Key"])
        self.assertEqual(visible["EmployeeIds"], ["e"])
        self.assertEqual(visible["ScheduledEmployeeIds"], ["e", "e2"])
        self.assertEqual(visible["AssignmentIds"], ["a", "b"])
        self.assertNotIn("Ελένη", exported[0]["Προσωπικό"])
        self.assertEqual(tracking.stadium_bars(groups, day), [visible])
        _, empty_groups, _ = chart([second], project_name="ΑΡΗΣ ΓΗΠΕΔΟ", stadium_absences={absent})
        [empty] = empty_groups.values()
        self.assertFalse(empty["HasAssignedEmployee"])
        self.assertEqual(empty["Employees"], ["ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ"])
        self.assertEqual([hours.counted_hours(r) for r in records], [5, 0])

    def test_employee_and_excel_reports_count_actual_and_zero_hours(self):
        rows = [{**self.row, 'notes': hours.combine_notes('', 6.5)},
                {**self.row, 'id': 'b', 'notes': hours.combine_notes('', 0)},
                {**self.row, 'id': 'c'}]
        env = get_source_functions(ROOT / 'pages/6_Employee_Hours.py', ('_get_employee_assignments',), {
            'st': SimpleNamespace(session_state={'assignments': rows}),
            '_safe_date': date.fromisoformat, '_project_name': lambda _: 'Έργο',
        })
        result = env['_get_employee_assignments']('e')
        self.assertEqual([r['hours'] for r in result], [6.5, 0, 8])
        self.assertEqual([r['actual_hours'] for r in result], [6.5, 0, None])
        excel = get_source_functions(ROOT / 'gantt_excel_export.py',
            ('_employee_day_minutes', 'build_employee_day_schedule_rows'), {'datetime': datetime})
        fake_utils = SimpleNamespace(safe_date_parse=date.fromisoformat)
        with patch.dict('sys.modules', {'utils': fake_utils}):
            summary, details = excel['build_employee_day_schedule_rows'](
                rows, [{'id': 'e', 'name': 'Άννα'}], [{'id': 'p', 'name': 'Έργο'}], date(2026, 11, 16))
        self.assertEqual(len(details), 3)
        self.assertEqual(summary[0]['minutes'], 14.5 * 60)

    def test_employee_report_combines_the_same_slot_and_preserves_notes(self):
        first = dict(self.row, startTime='08:00', endTime='10:00', notes='Παρατήρηση Α')
        rows = [
            first,
            dict(first, id='b', startTime='08:00:00', notes='Παρατήρηση Β'),
            dict(first, id='c', projectId='q', startTime='10:00', endTime='12:00', notes=''),
            dict(first, id='d', projectId='q', startTime='10:00', endTime='12:00', notes=''),
            dict(first, id='e', projectId='r', notes=hours.combine_notes('', 0)),
            dict(first, id='f', is_cancelled=True),
        ]
        env = get_source_functions(ROOT / 'pages/6_Employee_Hours.py',
            ('_get_employee_assignments',), {
                'st': SimpleNamespace(session_state={'assignments': rows}),
                '_safe_date': date.fromisoformat, '_project_name': lambda pid: pid,
            })
        result = hours.combine_duplicate_shifts(env['_get_employee_assignments']('e'))
        self.assertEqual((len(result), sum(row['hours'] for row in result)), (3, 4))
        self.assertEqual(result[0]['notes'], 'Παρατήρηση Α | Παρατήρηση Β')
        self.assertEqual(result[1]['actual_hours'], 0)
        self.assertEqual(rows[1]['notes'], 'Παρατήρηση Β')

    def test_employee_project_summary_groups_series_after_the_existing_hours_calculation(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("Pandas is required for the employee hours report")

        morning = dict(self.row, recurring_id="m", projectId="p1", startTime="06:00", endTime="09:00",
                       notes=hours.combine_notes("Ίδιες οδηγίες", 2.5))
        evening = dict(self.row, id="late", recurring_id="v", projectId="p2", startTime="21:00", endTime="01:00")
        series = [
            dict(id="m", common_project_link=dict(name="ALTER LIFE ΤΣΙΜΙΣΚΗ", shift="Πρωινή", source_project_id="p1")),
            dict(id="v", common_project_link=dict(name="Alter Life Τσιμισκή", shift="Βραδινή", source_project_id="p2")),
        ]
        projects = {"p1": "Αρχικό πρωινό", "p2": "Αρχικό βραδινό"}
        env = get_source_functions(ROOT / 'pages/6_Employee_Hours.py',
            ('_get_employee_assignments', '_project_summary', '_format_hours'), {
                'st': SimpleNamespace(session_state=dict(
                    assignments=[morning, dict(morning, id="legacy-duplicate"), evening], recurring_patterns=series,
                )),
                '_safe_date': date.fromisoformat, '_project_name': projects.__getitem__, 'pd': pd,
            })
        shifts = hours.combine_duplicate_shifts(env['_get_employee_assignments']('e'))
        self.assertEqual([row["project"] for row in shifts], ["Αρχικό πρωινό", "Αρχικό βραδινό"])
        self.assertEqual([row["hours"] for row in shifts], [2.5, 4])
        self.assertEqual(env['_project_summary'](shifts).to_dict("records"), [
            {"Έργο": "ALTER LIFE ΤΣΙΜΙΣΚΗ", "Σύνολο Ωρών": "6.50", "Αριθμός Βαρδιών": 2},
        ])

    def test_employee_report_does_not_choose_between_conflicting_actual_hours(self):
        scheduled = dict(date=date(2026, 11, 16), project_id='p', start='08:00', end='10:00',
                         hours=2, actual_hours=None, notes='', arrival='')
        explicit_zero = dict(scheduled, hours=0, actual_hours=0)
        count_once = hours.combine_duplicate_shifts
        self.assertEqual(count_once([scheduled, explicit_zero])[0]['hours'], 0)
        conflict = count_once([explicit_zero, dict(scheduled, actual_hours=2)])[0]
        self.assertIsNone(conflict['hours'])
        self.assertEqual(conflict['conflicting_hours'], [0, 2])

    def test_monthly_management_uses_the_same_shift_totals_per_employee(self):
        first = dict(self.row, date=date(2026, 11, 9), startTime='08:00', endTime='10:00')
        second = dict(first, id='b', projectId='q', startTime='10:00', endTime='12:00')
        stadium = dict(first, id='stadium', projectId='r', endTime='15:00', notes=hours.combine_notes('', 0))
        colleague = dict(first, id='other', employeeId='e2')
        conflict = dict(colleague, id='actual-one', date=date(2026, 11, 10), notes=hours.combine_notes('', 1))
        assignments = [
            first, dict(first, id='duplicate-a', date='2026-11-09', notes='Σχόλιο'),
            second, dict(second, id='duplicate-b', endTime='12:00:00'),
            stadium, dict(stadium, id='old-stadium', notes=''),
            dict(first, id='cancelled', endTime='11:00', is_cancelled=True),
            dict(first, id='following-month', date='2026-12-09'),
            colleague, conflict, dict(conflict, id='actual-two', notes=hours.combine_notes('', 2)),
        ]
        totals, needs_review = hours.monthly_employee_hours(assignments, ('e', 'e2', 'e3'), 2026, 11)
        self.assertEqual(totals, {'e': 4.0, 'e2': 2.0, 'e3': 0.0})
        self.assertEqual(needs_review, {'e2'})


try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


@unittest.skipIf(AppTest is None, 'Install Streamlit UI test dependencies')
class ActualHoursFormTests(unittest.TestCase):
    def test_edit_save_reload_and_clear_desktop_and_mobile(self):
        for view in ('desktop', 'mobile'):
            with self.subTest(view=view):
                app = AppTest.from_file(str(ROOT / 'tests/fixtures/gantt_forms_app.py'))
                app.session_state['fixture_headless'] = True
                app.session_state['fixture_persist'] = True
                app.run()
                if view == 'mobile':
                    next(s for s in app.selectbox if s.label == 'Έκδοση').set_value(view).run()
                selector = 'edit_bar_select_widget' if view == 'desktop' else 'mobile_edit_select_widget'
                app.selectbox(key=selector).set_value(app.session_state['fixture_group_keys'][0]).run()
                field = lambda: next(n for n in app.number_input if n.label.startswith('Πραγματικές ώρες'))
                save = lambda: next(b for b in app.button if b.label == '💾 Αποθήκευση').click().run()
                field().set_value(6.5)
                save()
                self.assertFalse(app.exception)
                call = app.session_state['save_calls'][-1]
                self.assertEqual([hours.counted_hours(r) for r in call['new']], [6.5, 6.5])
                # Reload confirmed records in a fresh session, as on page refresh.
                # AppTest retains stale widgets after the save clears the form.
                records = app.session_state['assignments']
                app = AppTest.from_file(str(ROOT / 'tests/fixtures/gantt_forms_app.py'))
                app.session_state['fixture_headless'] = True
                app.session_state['fixture_persist'] = True
                app.session_state['assignments'] = records
                app.run()
                if view == 'mobile':
                    next(s for s in app.selectbox if s.label == 'Έκδοση').set_value(view).run()
                app.selectbox(key=selector).set_value(app.session_state['fixture_group_keys'][0]).run()
                self.assertEqual(field().value, 6.5)
                field().set_value(None)
                save()
                self.assertFalse(app.exception)
                call = app.session_state['save_calls'][-1]
                self.assertEqual([hours.counted_hours(r) for r in call['new']], [3, 3])
