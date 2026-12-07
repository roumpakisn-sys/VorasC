from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import gantt_bar_delete as deletion
from assignment_store import AssignmentSaveError


class State(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


class BarDeleteTests(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 7)
        self.row = dict(id="one", projectId="p", date=self.day, startTime="08:00", endTime="12:00",
                        updated_at="2026-12-07T08:00:00+00:00")
        self.group = dict(Project="Έργο", Date=self.day, StartTime="08:00", EndTime="12:00",
                          AssignmentIds=["one"])
        self.state = State(authenticated=True, current_user="NAK", assignments=[self.row])
        self.cancel = Mock()
        self.confirm = Mock()
        self.cancel.button.return_value = False
        self.confirm.button.return_value = False
        self.ui = SimpleNamespace(session_state=self.state, dialog=lambda _: lambda function: function,
                                  text=Mock(), warning=Mock(), success=Mock(), rerun=Mock(),
                                  columns=lambda _: (self.cancel, self.confirm))
        self.utils = SimpleNamespace(supabase=Mock())
        self.event = deletion.EVENT_PREFIX + "bar:click"

    def select(self):
        return deletion.handle_click(self.event, {"bar": "key"}, {"key": self.group}, view="gantt", enabled=True)

    def test_select_and_cancel_do_not_delete_and_replay_does_not_reopen(self):
        with (patch.dict("sys.modules", {"streamlit": self.ui, "utils": self.utils}),
              patch.object(deletion, "delete_confirmed_rows") as delete):
            self.assertTrue(self.select())
            deletion.show_pending("gantt", Mock(), enabled=True)
            delete.assert_not_called()
            self.assertTrue(self.select())
            self.assertNotIn("gantt_pending_bar_delete", self.state)

            self.event = deletion.EVENT_PREFIX + "bar:next-click"
            self.assertTrue(self.select())
            self.cancel.button.return_value = True
            deletion.show_pending("gantt", Mock(), enabled=True)
        delete.assert_not_called()

    def test_confirm_deletes_only_the_captured_rows(self):
        self.confirm.button.return_value = True
        clear = Mock()
        with (patch.dict("sys.modules", {"streamlit": self.ui, "utils": self.utils}),
              patch.object(deletion, "delete_confirmed_rows", return_value=[self.row]) as delete,
              patch.object(deletion, "_record_deletion") as record):
            self.assertTrue(self.select())
            self.state.assignments = [self.row, {**self.row, "id": "other"}]
            deletion.show_pending("gantt", clear, enabled=True)
        delete.assert_called_once_with(self.utils.supabase, [self.row])
        record.assert_called_once_with(self.state, self.utils, [self.row])
        clear.assert_called_once()

    def test_read_only_user_cannot_queue_or_confirm(self):
        self.confirm.button.return_value = True
        with (patch.dict("sys.modules", {"streamlit": self.ui, "utils": self.utils}),
              patch.object(deletion, "delete_confirmed_rows") as delete):
            self.assertTrue(self.select())
            self.state.current_user = "TAN"
            deletion.show_pending("gantt", Mock(), enabled=True)
            self.event = deletion.EVENT_PREFIX + "bar:read-only-click"
            self.assertTrue(self.select())
        delete.assert_not_called()
        self.assertNotIn("gantt_pending_bar_delete", self.state)

    def test_stale_bar_never_issues_delete(self):
        client = Mock()
        table = client.table.return_value
        table.select.return_value.in_.return_value.execute.return_value.data = [dict(self.row, startTime="09:00")]
        with self.assertRaisesRegex(AssignmentSaveError, "Η μπάρα έχει αλλάξει"):
            deletion.delete_confirmed_rows(client, [self.row])
        table.delete.assert_not_called()

    def test_delete_uses_confirmed_ids_and_versions_in_one_request(self):
        client = Mock()
        table = client.table.return_value
        rows = [self.row, dict(self.row, id="two", updated_at=None)]
        table.select.return_value.in_.return_value.execute.return_value.data = rows
        request = table.delete.return_value.in_.return_value
        request.or_.return_value.execute.return_value.data = rows

        self.assertEqual(deletion.delete_confirmed_rows(client, rows), rows)

        table.delete.assert_called_once_with()
        table.delete.return_value.in_.assert_called_once_with("id", ["one", "two"])
        request.or_.assert_called_once_with(
            'and(id.eq."one",updated_at.eq."2026-12-07T08:00:00+00:00"),and(id.eq."two",updated_at.is.null)'
        )
