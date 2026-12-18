from datetime import date
import unittest
from unittest.mock import Mock, patch
import uuid

from assignment_store import AssignmentSaveError
import periodic_month_delete as removal
import periodic_visits as visits
from test_ui_storage import State


class PeriodicMonthDeletionTests(unittest.TestCase):
    month = date(2027, 1, 1)

    def setUp(self):
        self.task = {'id': str(uuid.uuid4()), 'project_id': 'p', 'name': 'Υαλοπίνακες', 'active': False}
        self.link = {'task_id': self.task['id'], 'visit_id': str(uuid.uuid4()), 'name': self.task['name']}
        self.row = {'id': 'a', 'projectId': 'p', 'date': '2027-01-05',
                    'notes': visits.combine_notes('', self.link), 'updated_at': '2026-12-10T07:00:00+00:00'}

    def test_preview_counts_visits_once_and_keeps_scope(self):
        client = Mock()
        query = client.table.return_value.select.return_value.gte.return_value.lt.return_value.like.return_value
        query.order.return_value.range.return_value.execute.return_value.data = [
            self.row, {**self.row, 'id': 'crew'},
            {**self.row, 'id': 'other-project', 'projectId': 'q'},
            {**self.row, 'id': 'broken-tag', 'notes': '[Περιοδική επίσκεψη: invalid]'},
        ]
        approval = removal.preview(client, [self.task], self.month)
        self.assertEqual(approval.visits_by_task, {self.task['id']: 1})
        self.assertEqual([row['id'] for row in approval.rows], ['a', 'crew'])
        self.assertEqual(len(approval.snapshot), 4)
        client.table.return_value.select.return_value.gte.assert_called_once_with('date', '2027-01-01')
        client.table.return_value.select.return_value.gte.return_value.lt.assert_called_once_with('date', '2027-02-01')

    def test_timeout_checks_receipt_without_resending_deletion(self):
        approval = removal.MonthDeletion(self.month, str(uuid.uuid4()), [self.row], [self.row], {self.task['id']: 1})
        client, write, receipt = Mock(), Mock(), Mock()
        client.rpc.side_effect = [write, receipt]
        write.execute.side_effect = TimeoutError
        receipt.execute.return_value.data = {'request_id': approval.request_id, 'deleted_ids': ['a']}
        self.assertEqual(removal.delete(client, approval), [self.row])
        self.assertEqual([call.args[0] for call in client.rpc.call_args_list],
                         ['delete_periodic_month', 'assignment_write_result'])
        self.assertEqual(client.rpc.call_args_list[0].args[1]['p_month'], '2027-01-01')

    def test_missing_receipt_is_not_success(self):
        client = Mock()
        client.rpc.return_value.execute.return_value.data = None
        approval = removal.MonthDeletion(self.month, str(uuid.uuid4()), [self.row], [self.row], {self.task['id']: 1})
        with self.assertRaises(AssignmentSaveError):
            removal.delete(client, approval)

    def test_session_removes_confirmed_rows_and_adds_one_undo(self):
        state = State(assignments=[self.row, {**self.row, 'id': 'ordinary'}])
        utils = Mock()
        removal.record_deletion(state, utils, [self.row], self.month, 1)
        self.assertEqual([r['id'] for r in state.assignments], ['ordinary'])
        utils.touch_app_sync_state.assert_called_once()
        utils.add_transaction.assert_called_once()
        self.assertNotIn('updated_at', utils.add_transaction.call_args.args[0][0]['records'][0])
        self.assertTrue(state.skip_remote_sync_once)

    def test_management_requires_confirmation_before_deleting(self):
        try:
            import pandas
            import pyarrow
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest('Streamlit AppTest is unavailable')

        import streamlit as st

        month = date(2027, 1, 1)
        row = {'id': 'a', 'date': '2027-01-05'}
        review = removal.MonthDeletion(month, 'request', [row], [row], {'t': 1})

        def delete(client, approval):
            assert approval == review
            st.session_state.deleted_count += 1
            return approval.rows

        # Newer AppTest versions rerun only the fragment on a button click.
        # Keep mocks alive across every run, not just during the initial script.
        with patch.dict('sys.modules', {'utils': Mock()}), patch.object(
            removal, 'preview', return_value=review
        ), patch.object(removal, 'delete', side_effect=delete):
            app = AppTest.from_string("""
from datetime import date
import streamlit as st
import periodic_visits as visits
st.session_state.setdefault('authenticated', True)
st.session_state.setdefault('current_user', 'Admin')
st.session_state.setdefault('deleted_count', 0)
task = {'id': 't', 'name': 'Υαλοπίνακες', 'project_id': 'p'}
visits.render_month_delete([task], date(2027, 1, 1), date(2026, 12, 10), {'p': 'ISOMAT'})
""").run()
            self.assertFalse(app.exception)
            app.button(key='periodic_review_delete').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['deleted_count'], 0)
            self.assertIn('01/2027', app.warning[0].value)
            app.button(key='periodic_confirm_delete').click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state['deleted_count'], 1)
