from datetime import date
from io import BytesIO
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from periodic_email_export import email_rows, render_download, workbook_bytes
from periodic_visits import combine_notes
import placement_details


class PeriodicEmailExportTests(unittest.TestCase):
    def setUp(self):
        self.month = date(2026, 12, 1)
        self.task = {'id': str(uuid4()), 'project_id': 'project', 'name': 'Καθαρισμός υαλοπινάκων'}
        self.link = {'task_id': self.task['id'], 'visit_id': str(uuid4()), 'name': self.task['name']}
        self.staff = [
            {'id': 'e1', 'name': 'Μαρία Δοκιμή', 'id_number': 'Α 00123456'},
            {'id': 'e2', 'name': 'Άννα Δοκιμή', 'id_number': ''},
        ]
        self.assignment = {
            'projectId': 'project', 'employeeId': 'e1', 'date': '2026-12-18',
            'startTime': '14:30:00', 'arrivalTime': '14:00:00',
            'notes': combine_notes('', self.link),
        }

    def drafts(self, rows):
        return email_rows([self.task], rows, self.month, {'project': 'Δοκιμαστικό έργο'}, self.staff)

    def test_one_draft_per_visit_with_the_first_work_start_and_unique_crew(self):
        first = dict(self.assignment, startTime='16:00:00')
        second = dict(self.assignment, employeeId='e2')
        (subject, body), = self.drafts([first, second, first])
        self.assertEqual(subject, 'Προγραμματισμός καθαριότητας υαλοπινάκων // Δοκιμαστικό έργο 18/12/2026')
        self.assertEqual(
            body, 'Θα θέλαμε να σας ενημερώσουμε ότι την Παρασκευή 18/12 έχει προγραμματιστεί '
            'καθαρισμός υαλοπινάκων στην εγκατάσταση με ώρα έναρξης 14:30.\n\n'
            'Ομάδα Εργαζομένων:\n- Μαρία Δοκιμή με Α.Δ.Τ.: Α 00123456\n- Άννα Δοκιμή',
        )

    def test_accentless_task_names_and_general_shift_flag_select_subject_and_body(self):
        for task_name, general_flag, subject_work, body_work in (
            ('ΥΑΛΟΠΙΝΑΚΕΣ', False, 'καθαριότητας υαλοπινάκων', 'καθαρισμός υαλοπινάκων'),
            ('Υαλοπίνακες', True, 'καθαριότητας υαλοπινάκων', 'καθαρισμός υαλοπινάκων'),
            ('ΓΕΝΙΚΟΣ', False, 'γενικού', 'γενικός'),
            ('Γενικός καθαρισμός', False, 'γενικού', 'γενικός'),
            ('Καθαρισμός εγκατάστασης', True, 'γενικού', 'γενικός'),
        ):
            with self.subTest(task=task_name, general_flag=general_flag):
                self.task['name'] = task_name
                subject, body = self.drafts([dict(self.assignment, is_general=general_flag)])[0]
                self.assertEqual(subject, f'Προγραμματισμός {subject_work} // Δοκιμαστικό έργο 18/12/2026')
                self.assertIn(f'έχει προγραμματιστεί {body_work} στην εγκατάσταση με ώρα έναρξης 14:30.', body)

    def test_only_confirmed_links_for_the_selected_calendar_month_are_exported(self):
        other_visit = dict(self.link, visit_id=str(uuid4()))
        rows = [
            self.assignment,
            dict(self.assignment, date='2026-12-01', notes=combine_notes('', other_visit)),
            dict(self.assignment, date='2026-11-30'),
            dict(self.assignment, date='2027-01-01'),
            dict(self.assignment, date='2026-12-20', is_cancelled=True),
            dict(self.assignment, date='2026-12-21', projectId='other-project'),
            dict(self.assignment, date='2026-12-22', notes='Χωρίς σύνδεση'),
        ]
        self.assertEqual([subject.rsplit(' ', 1)[1] for subject, _ in self.drafts(rows)],
                         ['1/12/2026', '18/12/2026'])

    def test_same_day_chain_visits_have_their_own_address_in_both_columns(self):
        first_task = {**self.task, 'address': 'Παλιά διεύθυνση 99'}
        second_task = {**self.task, 'id': str(uuid4()), 'name': 'ΓΕΝΙΚΟΣ', 'address': 'Τσιμισκή 20'}
        first = {**self.assignment, 'notes': placement_details.combine_notes(
            self.assignment['notes'], {'address': 'Εγνατία 10'},
        )}
        second = {**self.assignment, 'employeeId': 'e2', 'notes': combine_notes('', {
            **self.link, 'task_id': second_task['id'], 'visit_id': str(uuid4()),
        })}
        rows = email_rows([first_task, second_task], [first, second], self.month, {'project': 'EVEREST'}, self.staff)
        self.assertEqual(len(rows), 2)
        by_address = {address: next((s, b) for s, b in rows if address in s)
                      for address in ('Εγνατία 10', 'Τσιμισκή 20')}
        for address, work in (('Εγνατία 10', 'καθαριότητας υαλοπινάκων'), ('Τσιμισκή 20', 'γενικού')):
            subject, body = by_address[address]
            self.assertEqual(subject, f'Προγραμματισμός {work} // EVEREST ({address}) 18/12/2026')
            self.assertIn(f'Διεύθυνση καταστήματος: {address}', body)
            self.assertNotIn('Παλιά διεύθυνση 99', body)
        self.assertIn('καθαρισμός υαλοπινάκων στην εγκατάσταση', by_address['Εγνατία 10'][1])
        self.assertIn('γενικός στην εγκατάσταση', by_address['Τσιμισκή 20'][1])
        subject, body = self.drafts([self.assignment])[0]
        self.assertNotIn('Διεύθυνση καταστήματος', body)
        self.assertNotIn('(', subject)

    def test_other_types_of_work_and_unassigned_visits_keep_their_own_wording(self):
        self.task['name'] = 'Καθαρισμός και έλεγχος φίλτρων'
        row = dict(self.assignment, startTime=None, employeeId='')
        subject, body = self.drafts([row])[0]
        self.assertIn('Προγραμματισμός εργασίας «Καθαρισμός και έλεγχος φίλτρων»', subject)
        self.assertIn('έχει προγραμματιστεί η εργασία «Καθαρισμός και έλεγχος φίλτρων»', body)
        self.assertIn('Η ώρα έναρξης θα επιβεβαιωθεί.', body)
        self.assertTrue(body.endswith('Ομάδα Εργαζομένων:\nΗ ομάδα θα επιβεβαιωθεί.'))

    def test_workbook_has_two_text_columns_and_multiline_bodies(self):
        try:
            from openpyxl import load_workbook
        except ImportError:
            self.skipTest('openpyxl is unavailable')

        rows = self.drafts([self.assignment])
        book = load_workbook(BytesIO(workbook_bytes(rows)))
        self.addCleanup(book.close)
        sheet = book.active
        self.assertEqual(list(sheet.values), [('Θέμα mail', 'Σώμα mail'), *rows])
        self.assertEqual(sheet['B2'].data_type, 's')
        self.assertTrue(sheet['B2'].alignment.wrap_text)

    def test_download_contains_the_workbook_and_filename_in_the_page(self):
        st = SimpleNamespace(html=Mock(), markdown=Mock(), button=Mock())
        with patch.dict(sys.modules, streamlit=st), patch('periodic_email_export.workbook_bytes', return_value=b'PK'):
            render_download([self.task], [self.assignment], self.month, {}, self.staff)
        anchor = st.markdown.call_args.args[0]
        self.assertIn('href="data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,UEs="', anchor)
        self.assertIn('download="Περιοδικές_Εργασίες_Email_2026-12.xlsx"', anchor)
        st.button.assert_not_called()

    def test_empty_month_shows_a_disabled_control_without_a_file(self):
        st = SimpleNamespace(markdown=Mock(), button=Mock())
        with patch.dict(sys.modules, streamlit=st):
            render_download([self.task], [], self.month, {}, self.staff)
        st.button.assert_called_once_with('Εξαγωγή email σε Excel · 12/2026', key='periodic_email_export', disabled=True)
        st.markdown.assert_not_called()
