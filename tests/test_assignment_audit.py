from copy import deepcopy
from datetime import date
import unittest
from unittest.mock import Mock
from uuid import UUID

from assignment_audit import activity_summary, bar_activity_lines, fetch_bar_activity, format_assignment_changes, format_bar_activity
from placement_details import combine_notes as with_details
from placement_roles import combine_notes as with_roles


class AssignmentAuditTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(id='a', employeeId='e', projectId='p', date='2026-11-17',
                        startTime='09:00', endTime='12:00', notes='παλιά σημείωση')
        self.employees = [{'id': 'e', 'name': 'Μαρία'}, {'id': 'e2', 'name': 'Ελένη'}]
        self.projects = [{'id': 'p', 'name': 'Γυμναστήριο'}]

    def render(self, before, after):
        return format_assignment_changes(before, after, self.employees, self.projects)

    def test_worker_time_and_note_changes_have_old_and_new_values(self):
        old = deepcopy(self.row)
        result = self.render([self.row], [{**self.row, 'employeeId': 'e2',
                            'endTime': '13:00', 'notes': 'νέα σημείωση'}])
        for expected in ('Γυμναστήριο', '17/11/2026', 'Εργαζόμενος: Μαρία → Ελένη',
                         'Λήξη: 12:00 → 13:00', 'Παρατηρήσεις: παλιά σημείωση → νέα σημείωση'):
            self.assertIn(expected, result)
        self.assertEqual(self.row, old)

    def test_contacts_and_details_are_individual_fields_including_clearing(self):
        notes = with_details(with_roles('παλιά σημείωση', {'supervisor': 'Νίκος'}),
                             {'address': 'Εγνατία 10', 'contact_phone': '02310'})
        result = self.render([{**self.row, 'notes': notes}], [self.row])
        for expected in ('Επόπτης: Νίκος → (κενό)', 'Διεύθυνση: Εγνατία 10 → (κενό)',
                         'Τηλ. υπευθύνου: 02310 → (κενό)'):
            self.assertIn(expected, result)
        self.assertNotIn('Παρατηρήσεις:', result)

    def test_added_and_removed_assignments_are_explicit(self):
        result = self.render([self.row], [{**self.row, 'id': 'b', 'employeeId': ''}])
        self.assertIn('Προσθήκη: Γυμναστήριο — Χωρίς προσωπικό', result)
        self.assertIn('Αφαίρεση: Γυμναστήριο — Μαρία', result)

    def test_database_normalization_and_timestamps_are_not_edits(self):
        result = self.render([self.row], [{**self.row, 'date': date(2026, 11, 17),
                            'startTime': '09:00:00', 'updated_at': '2026-11-17T10:00:00Z'}])
        self.assertEqual(result, 'Χωρίς αλλαγές στα στοιχεία των βαρδιών')

    def test_large_batch_does_not_omit_last_employee(self):
        workers = [{'id': str(i), 'name': f'Εργαζόμενος {i}'} for i in range(80)]
        rows = [{**self.row, 'id': str(i), 'employeeId': str(i)} for i in range(80)]
        result = format_assignment_changes([], rows, workers, self.projects)
        self.assertGreater(len(result), 2000)
        self.assertIn('Εργαζόμενος 79', result)
        self.assertEqual(result.count('Προσθήκη:'), 80)


    def test_bar_history_includes_removed_worker_and_excludes_another_bar_in_same_save(self):
        coworker = {**self.row, "id": "removed", "employeeId": "e2"}
        separate = {**self.row, "id": "other", "notes": with_details("", {"address": "Άλλος χώρος"})}
        before = [self.row, coworker, separate]
        after = [{**self.row, "endTime": "13:00"}, {**separate, "startTime": "09:30"}]
        activity = format_bar_activity(before, after, self.employees, self.projects)
        selected = "\n".join(bar_activity_lines(activity, ["a"]))
        self.assertIn("Λήξη: 12:00 → 13:00", selected)
        self.assertIn("Αφαίρεση: Γυμναστήριο — Ελένη", selected)
        self.assertNotIn("09:30", selected)
        other, = bar_activity_lines(activity, ["other"])
        self.assertIn("Έναρξη: 09:00 → 09:30", other)
        self.assertEqual(activity_summary(activity), self.render(before, after))

    def test_load_matches_uuid_references_and_keeps_older_unlinked_logs_out(self):
        key = str(UUID(int=1))
        row = {**self.row, "id": key}
        client = Mock()
        query = client.table.return_value.select.return_value.eq.return_value.eq.return_value
        query.or_.return_value.order.return_value.limit.return_value.execute.return_value.data = [
            {"id": "old", "timestamp": "2026-11-18", "details": "Παλιότερο κείμενο"},
            {"id": "new", "timestamp": "2026-11-19", "details": format_bar_activity([], [row])},
        ]
        entry, = fetch_bar_activity(client, [key, "bad value"])
        self.assertEqual(entry["id"], "new")
        self.assertTrue(entry["changes"][0].startswith("Προσθήκη:"))
        query.or_.assert_called_once_with(f"details.like.*|{key}|*")
