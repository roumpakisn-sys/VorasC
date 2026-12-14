from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import gantt_bulk_edit as bulk
from assignment_store import AssignmentSaveError, save_changes
from test_assignment_store import Client
from test_ui_storage import State


class BulkEditTests(unittest.TestCase):
    def setUp(self):
        day = date(2026, 12, 14)
        row = dict(id="a", projectId="p", employeeId="e", date=day, startTime="09:00", endTime="12:00",
                   notes="πρώτο [Επόπτης: Έλλη]", arrivalTime="08:30", recurring_id="series")
        self.rows = [row, dict(row, id="b", employeeId="f", notes="άλλο"),
                     dict(row, id="c", date=day + timedelta(days=1), startTime="11:00", arrivalTime=""),
                     dict(row, id="d", projectId="x", employeeId="g")]
        self.groups = {"one": dict(Date=day, Project="Έργο", AssignmentIds=["a", "b"]),
                       "two": dict(Date=day + timedelta(days=1), Project="Έργο", AssignmentIds=["c"])}
        self.mapping = {v: k for k, v in bulk.bar_ids(self.groups, self.rows, "token").items()}
        self.event = bulk.PREFIX + "token:nonce:" + ",".join(self.mapping)
        self.picked, self.selected = bulk.selection(self.event, "token", self.mapping, self.groups, self.rows)

    def test_preview_escapes_text_and_only_accepts_hex_swatches(self):
        self.selected[0][0]["ProjectDisplay"] = "<img src=x>"
        self.selected[0][1][0]["colorHex"] = "red;background:url(x)"
        note = "<b>Αλλαγή</b>"
        changes = bulk.plan(self.selected, delta=30, color="Μπλε", note=note, cancel_reason="<Αέρας>")
        html = bulk._preview_html(changes, {"e": "Α & <Β>"}, note, False)
        for expected in ("<table>", "2 από 2", "&lt;img src=x&gt;", "Α &amp; &lt;Β&gt;",
                         "&lt;b&gt;Αλλαγή&lt;/b&gt;", "&lt;Αέρας&gt;", "09:00–12:00 → 09:30–12:30",
                         "background-color:#4a86e8"):
            self.assertIn(expected, html)
        for unexpected in ("<img", "url(x)", note):
            self.assertNotIn(unexpected, html)

    def test_preview_distinguishes_selected_changed_and_deleted_bars(self):
        self.assertIn("14/12 – 15/12/2026", bulk._selection_html(self.selected))
        self.assertIn("1 επιλεγμένη μπάρα", bulk._selection_html(self.selected[:1]))
        changes = bulk.plan(self.selected, worker="g", replace="f")
        html = bulk._preview_html(changes, {}, None, False)
        self.assertIn("1 από 2", html)
        self.assertIn("Καμία", html)
        self.assertNotIn("gb-delete", html)
        deleted = [(group, rows, []) for group, rows in self.selected]
        html = bulk._preview_html(deleted, {}, None, True)
        self.assertIn("gb-delete", html)
        self.assertIn("2 από 2", html)
        self.assertEqual(html.count("Οριστική διαγραφή μπάρας"), 2)

    def test_move_uses_each_schedule_preserves_metadata_and_skips_unselected(self):
        original = deepcopy(self.rows)
        first, second = bulk.plan(self.selected, delta=-30, color="Μπλε", note="έλεγχος")
        self.assertEqual(self.rows, original)
        self.assertEqual([r["id"] for r in first[2] + second[2]], ["a", "b", "c"])
        self.assertEqual([r["startTime"] for r in first[2] + second[2]], ["08:30", "08:30", "10:30"])
        self.assertEqual(second[2][0]["arrivalTime"], "")
        for i, row in enumerate(first[2]):
            self.assertEqual(row, dict(original[i], startTime="08:30", endTime="11:30", arrivalTime="08:00",
                                       colorName="Μπλε", colorHex="#4a86e8", notes=original[i]["notes"] + " | έλεγχος"))

    def test_common_end_and_replacement_leave_others_untouched(self):
        first, second = bulk.plan(self.selected, end="14:15", worker="g", replace="f")
        self.assertEqual(first[2][1], dict(self.rows[1], endTime="14:15", employeeId="g"))
        self.assertEqual(second[2][0], dict(self.rows[2], endTime="14:15"))
        with self.assertRaisesRegex(ValueError, "υπάρχει ήδη"):
            bulk.plan(self.selected, worker="e", replace="f")

    def test_new_employee_reuses_empty_slot_and_never_copies_stadium_hours(self):
        self.selected[0][0]["IsStadium"] = True
        self.selected[0][1][0]["notes"] += " [Πραγματικές ώρες: 7]"
        self.selected[1][1][0]["employeeId"] = ""
        first, second = bulk.plan(self.selected, worker="g")
        self.assertEqual(len(first[2]), 3)
        self.assertNotIn("Πραγματικές ώρες", first[2][-1]["notes"])
        self.assertIn("Πραγματικές ώρες", first[2][0]["notes"])
        self.assertEqual(second[2], [dict(self.rows[2], employeeId="g")])

    def test_stale_selection_wrong_scope_missing_row_or_duplicate_is_rejected(self):
        refreshed = [*self.rows[:2], dict(self.rows[2], notes="changed"), self.rows[-1]]
        mapping = {v: k for k, v in bulk.bar_ids(self.groups, refreshed, "token").items()}
        for event, ids, rows in [(self.event, mapping, refreshed), (self.event, self.mapping, refreshed),
                                 (self.event, self.mapping, self.rows[:2]),
                                 (self.event.replace("token", "stale"), self.mapping, self.rows),
                                 (self.event + "," + next(iter(self.mapping)), self.mapping, self.rows)]:
            with self.assertRaises(ValueError):
                bulk.selection(event, "token", ids, self.groups, rows)

    def test_invalid_times_and_too_many_rows_never_split_the_batch(self):
        for options in (dict(delta=-360), dict(end="11:00"), dict(note="[Πραγματικές ώρες: 4]")):
            with self.assertRaises(ValueError):
                bulk.plan(self.selected, **options)
        with self.assertRaisesRegex(ValueError, "80"):
            bulk.plan(self.selected * 27, note="Νέο")

    def test_conflict_blocks_every_bar_in_one_transaction(self):
        client = Client(self.rows)
        client.ctx["employees"].append({"id": "f", "name": "Έλλη"})
        changes = bulk.plan(self.selected, delta=30)
        before = [r for _, old, _ in changes for r in old]
        after = [r for _, _, new in changes for r in new]
        client.ctx["leaves"] = [dict(employeeId="e", startDate="2026-12-15", endDate="2026-12-15")]
        with self.assertRaisesRegex(AssignmentSaveError, "Άδεια"):
            save_changes(client, before, after)
        self.assertIsNone(client.receipt)
        client.ctx["leaves"] = []
        save_changes(client, before, after)
        self.assertEqual(sum(name == "save_assignment_changes" for name, _ in client.calls), 1)
        self.assertEqual([r["id"] for r in client.receipt["rows"]], ["a", "b", "c"])

    def test_permissions_confirmation_and_event_replay(self):
        state = State(current_user="TAN", authenticated=True, gantt_bulk_mode=True,
                      gantt_bulk_visible=self.picked, assignments=self.rows, employees=[])
        cancel, confirm, save, reset = Mock(), Mock(), Mock(), Mock()
        cancel.button.return_value = False
        confirm.button.return_value = True
        ui = SimpleNamespace(session_state=state, dialog=lambda *a, **k: lambda f: f, caption=Mock(),
                             html=Mock(), columns=lambda n: (cancel, confirm), toast=Mock(), rerun=Mock())
        args = ("token", self.mapping, self.groups, save, reset)
        with patch.dict("sys.modules", streamlit=ui), patch.object(bulk, "_inputs", return_value=({"delta": 30}, False)):
            bulk.handle_event(self.event, *args)
            save.assert_not_called()
            state.current_user = "Member"
            confirm.button.return_value = False
            bulk.handle_event(self.event, *args)
            save.assert_not_called()
            confirm.button.return_value = True
            new_event = self.event.replace("nonce", "next")
            bulk.handle_event(new_event, *args)
            bulk.handle_event(new_event, *args)
            save.assert_called_once()
            reset.assert_called_once()

    def test_selective_and_full_staff_removal_keep_bars_and_preserve_remaining_notes(self):
        first, second = bulk.plan(self.selected, remove=["e"])
        self.assertEqual(first[2], [self.rows[1]])
        self.assertEqual(second[2], [dict(self.rows[2], employeeId="")])
        first, second = bulk.plan(self.selected, remove=["e", "f"])
        self.assertEqual(first[2], [dict(self.rows[0], employeeId="")])
        self.assertEqual(second[2], [dict(self.rows[2], employeeId="")])
        self.assertEqual(self.selected[0][1], self.rows[:2])
        self.assertEqual(bulk.plan(self.selected, remove=["g"])[0][2], self.rows[:2])

    def test_cancel_with_reason_and_color_clears_only_pending_customer_status(self):
        self.selected[0][1][0]["notes"] += " [Επιβεβαίωση πελάτη: αναμονή]"
        first, second = bulk.plan(self.selected, cancel_reason=" Βροχή ", color="Κόκκινο")
        changed = first[2] + second[2]
        for old, new in zip(self.rows, changed):
            self.assertEqual(new, dict(old, is_cancelled=True, cancel_reason="Βροχή",
                                       colorName="Κόκκινο", colorHex="#e00000"))
        previous = [(first[0], first[2])]
        self.assertEqual(bulk.plan(previous, cancel_reason="")[0][2], first[2])
        self.assertEqual(bulk.plan(previous, cancel_reason="Άλλος λόγος")[0][2][0]["cancel_reason"], "Άλλος λόγος")

    def test_delete_is_separate_requires_confirmation_and_rechecks_snapshot(self):
        state = State(current_user="Member", authenticated=True, gantt_bulk_mode=True,
                      gantt_bulk_visible=self.picked, assignments=self.rows, employees=[])
        ui = Mock(session_state=state, dialog=lambda *a, **k: lambda f: f)
        cancel, confirm, save, reset = Mock(), Mock(), Mock(return_value=[]), Mock()
        ui.columns.return_value = (cancel, confirm)
        cancel.button.return_value = False
        confirm.button.return_value = True
        args = ("token", self.mapping, self.groups, save, reset)
        with patch.dict("sys.modules", streamlit=ui), patch.object(bulk, "_inputs", return_value=({"delete_bars": True}, False)):
            ui.checkbox.return_value = False
            bulk.handle_event(self.event, *args)
            save.assert_not_called()
            ui.checkbox.return_value = True
            state.gantt_bulk_visible = set()
            bulk.handle_event(self.event.replace("nonce", "stale"), *args)
            save.assert_not_called()
            state.gantt_bulk_visible = self.picked
            bulk.handle_event(self.event.replace("nonce", "confirmed"), *args)
            save.assert_called_once_with(self.rows[:3], [], delete_bars=True)
            reset.assert_called_once()

    def test_deletion_requires_exact_receipt_and_never_retries_mutation(self):
        client = Client(self.rows)
        with self.assertRaises(AssignmentSaveError):
            save_changes(client, self.rows[:3], [])
        with self.assertRaises(AssignmentSaveError):
            save_changes(client, self.rows[:3], self.rows[:2], delete_bars=True)
        client.rpc = Mock()
        def receipt(name, params):
            if name == "delete_gantt_bars":
                self.assertEqual(params["p_expected"], self.rows[:3])
                raise TimeoutError
            self.assertEqual(name, "assignment_write_result")
            data = dict(request_id=params["p_request_id"], rows=[], deleted_ids=deleted)
            return Mock(execute=lambda: SimpleNamespace(data=data))
        client.rpc.side_effect = receipt
        deleted = ["a", "b", "d"]
        with self.assertRaises(AssignmentSaveError):
            save_changes(client, self.rows[:3], [], delete_bars=True)
        deleted = ["c", "a", "b"]
        result = save_changes(client, self.rows[:3], [], delete_bars=True)
        self.assertEqual(result["deleted_ids"], deleted)
        self.assertEqual(client.rpc.call_count, 4)
