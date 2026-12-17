from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from assignment_store import AssignmentSaveError
import periodic_bar_updates as updates
import periodic_visits as visits
import placement_details
import placement_hours


class PeriodicBarUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.task = {'id': str(uuid.uuid4()), 'project_id': 'p', 'address': 'Τσιμισκή 20',
                     'placement_defaults': {'employee_ids': ['e', 'f'], 'arrival_time': '08:00'}}
        self.link = {'task_id': self.task['id'], 'visit_id': str(uuid.uuid4()), 'name': 'Υαλοπίνακες'}
        notes = visits.combine_notes('Κλειδιά', self.link)
        self.row = {'id': 'a', 'employeeId': 'e', 'projectId': 'p', 'date': '2026-12-18',
                    'startTime': '09:00', 'endTime': '12:00', 'arrivalTime': '08:00', 'notes': notes}
        self.other = {**self.row, 'id': 'other', 'notes': visits.combine_notes('', {
            **self.link, 'task_id': str(uuid.uuid4()),
        })}

    def test_only_linked_active_bars_change_and_preserve_workers_own_hours(self):
        extra = {**self.row, 'id': 'b', 'employeeId': 'f',
                 'notes': placement_hours.combine_notes(self.row['notes'], 2)}
        cancelled = {**self.row, 'id': 'cancelled', 'is_cancelled': True, 'cancel_reason': 'Βροχή'}
        changes = updates.changes_for_bars(self.task, {**self.task, 'address': 'Εγνατία 10',
            'placement_defaults': {'employee_ids': ['f', 'third'], 'color': 'Μωβ', 'is_general': True},
        })
        before, after, count = updates.plan(self.task, [self.row, extra, cancelled, self.other], changes)
        self.assertEqual({row['id'] for row in before}, {'a', 'b'})
        self.assertEqual(count, 2)  # Actual hours can be recorded on a separate bar.
        self.assertTrue(all(row['is_general'] and row['arrivalTime'] == '' and row['colorName'] == 'Μωβ'
                            for row in after))
        for row in after:
            self.assertEqual(placement_details.split_notes(row['notes'])[1]['address'], 'Εγνατία 10')
            self.assertEqual(visits.split_notes(row['notes'])[1], self.link)
        kept = next(row for row in after if row['id'] == 'b')
        self.assertEqual(kept['employeeId'], 'f')
        self.assertEqual(placement_hours.split_notes(kept['notes'])[1], 2)
        self.assertTrue(all(placement_hours.split_notes(row['notes'])[1] is None
                            for row in after if row['employeeId'] == 'third'))

    def test_conflict_prevents_the_entire_write(self):
        changes = updates.changes_for_bars(self.task, {**self.task, 'placement_defaults': {
            **self.task['placement_defaults'], 'start_time': '10:00', 'end_time': '13:00',
        }})
        conflict = {**self.other, 'projectId': 'elsewhere', 'startTime': '11:00', 'endTime': '13:00'}
        context = {'assignments': [conflict], 'rules': [], 'leaves': [], 'employees': [{'id': 'e', 'name': 'Άννα'}]}
        client = SimpleNamespace(rpc=Mock())
        with patch.object(updates, '_read_scope', return_value=[self.row]), patch.object(
            updates, 'load_context', return_value=context,
        ), self.assertRaisesRegex(AssignmentSaveError, 'Επικάλυψη'):
            updates.save(client, self.task, {'notes': '{}'}, changes, date(2026, 12, 17))
        client.rpc.assert_not_called()
