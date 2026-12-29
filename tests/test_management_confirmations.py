from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from leave_management import leave_totals
import placement_details

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


def leave(start, end, worker="a", kind="regular"):
    return dict(employeeId=worker, startDate=date.fromisoformat(start),
                endDate=date.fromisoformat(end), leaveType=kind)


class LeaveTotalsTests(unittest.TestCase):
    def test_overlap_across_boundaries_preserves_history_and_categories(self):
        rows = [
            leave("2023-12-29", "2024-01-03"),
            leave("2024-02-27", "2024-02-29"),
            leave("2024-02-27", "2024-02-29"),
            leave("2024-02-28", "2024-03-01"),
            leave("2024-02-29", "2024-03-02", kind="sick"),
            leave("2024-02-29", "2024-02-29", kind="sick"),
            leave("2024-02-29", "2024-03-02", worker="b"),
            leave("2024-12-31", "2025-01-02"),
        ]
        original = deepcopy(rows)
        regular, sick, annual = leave_totals(rows, date(2024, 2, 1), date(2024, 2, 29))
        self.assertEqual(regular, {"a": 3, "b": 1})
        self.assertEqual(sick, {"a": 1})
        self.assertEqual(annual, {"a": 8, "b": 3})
        self.assertEqual(rows, original)


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class ManagementPageTests(unittest.TestCase):
    def setUp(self):
        import utils
        self.client = Mock()
        self.projects = Mock()
        self.client.table.return_value = self.projects
        self.menu = "Διαχείριση Έργων"
        mocks = patch.multiple(
            utils, supabase=self.client, init_data_and_sync=utils.init_undo_stack,
            setup_shared_ui=lambda **kwargs: self.menu, log_activity=Mock(),
            track_deletion=Mock(), touch_app_sync_state=Mock(),
        )
        mocks.start()
        self.addCleanup(mocks.stop)
        self.app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "pages/2_Management.py"),
                                     default_timeout=15)
        for key, value in dict(authenticated=True, current_user="test", employees=[dict(id="a", name="A")],
                               projects=[], assignments=[], recurring_patterns=[], leaves=[]).items():
            self.app.session_state[key] = value

    def submit(self):
        next(b for b in self.app.button if b.label == "Δημιουργία").click().run()
        self.assertFalse(self.app.exception)

    def test_duplicate_leave_and_annual_balance_survive_month_selection(self):
        self.menu = "Σύνολο Αδειών"
        self.app.session_state["leaves"] = [
            leave("2026-01-10", "2026-01-12"),
            leave("2026-12-28", "2026-12-31"),
            leave("2026-12-28", "2026-12-31"),
        ]
        self.app.run()
        self.app.selectbox(key="leave_summary_year").set_value(2026).run()
        self.assertEqual(self.app.dataframe[0].value.iloc[0, [3, 5]].tolist(), [7, 13])
        self.app.selectbox(key="leave_summary_month").set_value("Δεκέμβριος").run()
        self.assertEqual(self.app.dataframe[0].value.iloc[0, [3, 5]].tolist(), [4, 13])
        self.assertEqual(len(self.app.session_state["leaves"]), 3)

    def test_failed_insert_retains_input_and_retry_commits_once(self):
        self.projects.insert.return_value.execute.side_effect = TimeoutError()
        self.app.run()
        self.app.text_input[0].set_value("Test project")
        self.submit()
        self.assertEqual(self.app.session_state["projects"], [])
        self.assertEqual(self.app.session_state["undo_stack"], [])
        self.assertTrue(self.app.error)
        self.assertEqual(self.app.text_input[0].value, "Test project")
        self.projects.insert.side_effect = lambda row: Mock(execute=lambda: SimpleNamespace(data=[row]))
        self.submit()
        self.assertEqual(len(self.app.session_state["projects"]), 1)
        self.assertEqual(len(self.app.session_state["undo_stack"]), 1)
        self.assertEqual(self.app.text_input[0].value, "")

    def test_missing_or_mismatched_response_is_not_a_save(self):
        self.projects.insert.return_value.execute.return_value.data = [{"id": "unrelated"}]
        self.app.run()
        self.app.text_input[0].set_value("Test project")
        self.submit()
        self.assertTrue(self.app.error)
        self.assertFalse(self.app.session_state["projects"])
        self.assertFalse(self.app.session_state["undo_stack"])
        with patch("utils.supabase", None):
            self.submit()
        self.assertTrue(self.app.error)
        self.assertFalse(self.app.session_state["projects"])
        self.projects.insert.assert_called_once()

    def test_delete_requires_return_of_the_requested_project(self):
        project = dict(id="p", name="Test project")
        self.app.session_state["projects"] = [project]
        response = self.projects.delete.return_value.eq.return_value.execute
        response.return_value.data = []
        self.app.run()
        self.app.button(key="del_proj_p").click().run()
        self.assertTrue(self.app.error)
        self.assertEqual(self.app.session_state["projects"], [project])
        self.assertFalse(self.app.session_state["undo_stack"])
        response.return_value.data = [project]
        self.app.button(key="del_proj_p").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.session_state["projects"], [])
        self.assertEqual(len(self.app.session_state["undo_stack"]), 1)

    def test_unconfirmed_recurring_pattern_never_starts_background_writes(self):
        self.menu = "Επαναλαμβανόμενες Εργασίες"
        self.app.session_state["projects"] = [dict(id="p", name="Test project")]
        self.projects.insert.return_value.execute.return_value.data = []
        with patch("utils.db_insert_bulk_background") as background:
            self.app.run()
            self.app.button(key="btn_new_r").click().run()
            self.assertFalse(self.app.exception)
            self.assertTrue(self.app.error)
            self.client.table.assert_called_once_with("recurring_patterns")
            background.assert_not_called()
        self.assertFalse(self.app.session_state["recurring_patterns"])
        self.assertFalse(self.app.session_state["assignments"])
        self.assertFalse(self.app.session_state["undo_stack"])

    def test_recurring_common_project_saves_and_clears_only_the_link(self):
        from recurring_project_links import FIELD

        self.menu = "Επαναλαμβανόμενες Εργασίες"
        state = self.app.session_state
        pattern = dict(id="s", projectId="old", type="Εβδομαδιαία", startDate=date.today(),
                       startTime="08:00", endTime="10:00", notes="Ίδιες οδηγίες",
                       updated_at="2026-12-01T10:00:00+00:00")
        existing = dict(id="existing", recurring_id="s", projectId="old", employeeId="a",
                        date=date.today(), notes="Χειροκίνητη σημείωση")
        state["recurring_patterns"] = [dict(pattern)]
        state["projects"] = [dict(id="old", name="Παλιά ονομασία"), dict(id="p", name="ALTER LIFE ΤΣΙΜΙΣΚΗ")]
        state["assignments"] = [existing]
        link = dict(name="ALTER LIFE ΤΣΙΜΙΣΚΗ", shift="Πρωινή", source_project_id="old")
        query = self.projects.update.return_value
        query.eq.return_value = query
        query.execute.side_effect = [
            SimpleNamespace(data=[dict(pattern, **{FIELD: link})]),
            SimpleNamespace(data=[dict(pattern, **{FIELD: None})]),
        ]
        with patch("utils.db_insert_bulk_background") as background:
            self.app.run()
            next(w for w in self.app.selectbox if w.label == "Κοινό έργο").set_value("ALTER LIFE ΤΣΙΜΙΣΚΗ")
            next(w for w in self.app.selectbox if w.label == "Βάρδια").set_value("Πρωινή")
            next(w for w in self.app.button if w.label == "Αποθήκευση σύνδεσης").click().run()
            self.assertFalse(self.app.exception)
            self.projects.update.assert_called_once_with({FIELD: link})
            query.eq.assert_any_call("updated_at", pattern["updated_at"])
            self.assertEqual(state["recurring_patterns"], [dict(pattern, **{FIELD: link})])
            self.assertEqual(state["assignments"], [existing])
            next(w for w in self.app.button if w.label == "Αφαίρεση σύνδεσης").click().run()
            self.assertFalse(self.app.exception)
            self.assertEqual(state["recurring_patterns"], [dict(pattern, **{FIELD: None})])
            self.assertEqual(state["assignments"], [existing])
            background.assert_not_called()
        self.assertEqual([call.args for call in self.client.table.call_args_list],
                         [("recurring_patterns",), ("recurring_patterns",)])

    def test_recurring_address_round_trip_and_clear_keep_manual_edits(self):
        self.menu = "Επαναλαμβανόμενες Εργασίες"
        state = self.app.session_state
        site = "Εγνατία 12 [Α]"
        self.projects.insert.side_effect = lambda row: Mock(execute=lambda: SimpleNamespace(data=[row]))
        with patch("utils.db_insert_bulk_background") as background:
            self.app.run()
            self.app.text_input(key="new_r_custom_proj_0").set_value("Κατάστημα")
            self.app.text_input(key="new_r_address_0").set_value("  " + site + "  ")
            self.app.text_input(key="new_r_notes_0").set_value("Κλειδιά")
            self.app.button(key="btn_new_r").click().run()
            self.assertFalse(self.app.exception)
            background.assert_called_once()
            pattern, = state["recurring_patterns"]
            ident = pattern["id"]
            self.assertTrue(state["assignments"])
            self.assertTrue(all(r["notes"] == pattern["notes"] for r in state["assignments"]))
            self.assertIn(site, self.app.selectbox(key="edit_pat_sel_1").options[0])
            self.assertEqual(self.app.text_input(key="new_r_address_1").value, "")
            self.assertEqual(self.app.text_input(key=f"er_address_{ident}_1").value, site)
            self.assertEqual(self.app.text_input(key=f"er_notes_{ident}_1").value, "Κλειδιά")

        shift = state["assignments"][-1]
        shift.update(startTime="09:30", notes=placement_details.combine_notes(
            "Άλλη σημείωση", {"contact_phone": "123", "address": site}))
        before = deepcopy(shift)
        with patch("assignment_store.save_changes", side_effect=lambda client, old, new, **kw: {"rows": new}), \
                patch("utils.db_update", return_value=True) as update, \
                patch("utils.db_delete_in") as delete, patch("utils.db_insert_bulk_background") as insert:
            for counter, address in [(1, "Νέα οδός 7"), (2, "")]:
                self.app.text_input(key=f"er_address_{ident}_{counter}").set_value(address)
                self.app.button(key=f"btn_save_rec_{ident}_{counter}").click().run()
                self.assertFalse(self.app.exception)
                self.assertFalse(self.app.error)
                self.assertEqual(self.app.text_input(key=f"er_address_{ident}_{counter+1}").value, address)
                self.assertEqual(self.app.text_input(key=f"er_notes_{ident}_{counter+1}").value, "Κλειδιά")
                updated = next(r for r in state["assignments"] if r["id"] == before["id"])
                self.assertEqual({**updated, "notes": before["notes"]}, before)
                self.assertEqual(placement_details.split_notes(updated["notes"]),
                                 ("Άλλη σημείωση", {"contact_phone": "123", "address": address}))
                self.assertEqual(update.call_args.args[2], {"notes": state["recurring_patterns"][0]["notes"]})
                self.assertEqual([action["table"] for action in state["undo_stack"][-1]],
                                 ["assignments", "recurring_patterns"])
            self.assertEqual(update.call_count, 2)
            delete.assert_not_called()
            insert.assert_not_called()

    def test_edit_schedule_and_address_together_uses_new_address_for_every_shift(self):
        self.menu = "Επαναλαμβανόμενες Εργασίες"
        state = self.app.session_state
        state["projects"] = [dict(id="p", name="Έργο")]
        state["recurring_patterns"] = [dict(id="s", projectId="p", type="Μηνιαία", startDate=date.today(),
                                            startTime="08:00", endTime="10:00", notes="Αρχικό")]
        with patch("utils.db_update", return_value=True), patch("utils.db_insert_bulk_background") as insert:
            self.app.run()
            self.app.text_input(key="er_address_s_0").set_value("Τσιμισκή 12")
            self.app.text_input(key="er_notes_s_0").set_value("Νέα οδηγία")
            self.app.button(key="btn_save_rec_s_0").click().run()
            self.assertFalse(self.app.exception)
            insert.assert_called_once()
            notes = state["recurring_patterns"][0]["notes"]
            self.assertEqual(placement_details.split_notes(notes),
                             ("Νέα οδηγία", {"address": "Τσιμισκή 12", "contact_phone": ""}))
            self.assertTrue(state["assignments"])
            self.assertTrue(all(row["notes"] == notes for row in state["assignments"]))

    def test_recurring_address_batch_failure_keeps_series_and_input(self):
        self.menu = "Επαναλαμβανόμενες Εργασίες"
        state = self.app.session_state
        state["projects"] = [dict(id="p", name="Έργο")]
        state["recurring_patterns"] = [dict(id="s", projectId="p", type="Επιλεγμένες Μέρες Εβδομάδας",
                                            weekdays=[0, 3], arrivalTime="07:00:00",
                                            startDate=date.today(), startTime="08:00", endTime="10:00",
                                            notes="Υπάρχουσες παρατηρήσεις")]
        state["assignments"] = [dict(id=str(n), projectId="p", recurring_id="s", date=date(2099, 1, 1))
                                for n in range(81)]
        with patch("utils.save_assignment_batch", side_effect=[[], None]) as save, \
                patch("utils.db_update") as update, patch("utils.db_delete_in") as delete:
            self.app.run()
            self.app.text_input(key="er_address_s_0").set_value("Τσιμισκή 12")
            self.app.button(key="btn_save_rec_s_0").click().run()
            self.assertFalse(self.app.exception)
            self.assertEqual([len(c.args[0]) for c in save.call_args_list], [80, 1])
            self.assertIn("80 από 81", self.app.warning[-1].value)
            self.assertEqual(state["recurring_patterns"][0]["notes"], "Υπάρχουσες παρατηρήσεις")
            self.assertEqual(self.app.text_input(key="er_address_s_0").value, "Τσιμισκή 12")
            update.assert_not_called()
            delete.assert_not_called()

    def test_history_moves_only_when_database_confirms(self):
        import utils
        project = dict(id="p", name="Test project")
        entry = [{"table": "projects", "type": "insert", "records": [project]}]
        undo, redo = [entry], []
        with patch.object(utils, "db_delete_in", return_value=False):
            self.assertFalse(utils._replay_history(undo, redo, undo=True))
            self.assertEqual((undo, redo), ([entry], []))
        with patch.object(utils, "db_delete_in", return_value=True):
            self.assertTrue(utils._replay_history(undo, redo, undo=True))
            self.assertEqual((undo, redo), ([], [entry]))
        with patch.object(utils, "db_insert", return_value=False):
            self.assertFalse(utils._replay_history(redo, undo, undo=False))
            self.assertEqual((undo, redo), ([], [entry]))
