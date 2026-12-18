"""Regression cases for former automatic maintenance data-loss paths."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

import maintenance
import periodic_visits
import placement_details


def shift(row_id, **changes):
    return {
        "id": row_id, "projectId": "p1", "employeeId": "e1", "date": date(2026, 12, 18),
        "startTime": "09:00", "endTime": "12:00", "notes": "",
        "is_cancelled": False, **changes,
    }


class ReadOnlyMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.active = shift("active")
        self.cancelled = shift("cancelled", is_cancelled=True, cancel_reason="Αρχική ακύρωση")
        self.projects = [
            {"id": "p1", "name": "ΥΦΑΝΤΗΣ", "color": "#111111"},
            {"id": "p2", "name": "  υφαντης  ", "color": "#222222"},
        ]

    def test_cancelled_and_active_same_slot_never_flagged_or_removed(self):
        for rows in ([self.cancelled, self.active], [self.active, self.cancelled]):
            with self.subTest(first=rows[0]["id"]):
                state = {"assignments": deepcopy(rows)}
                before = deepcopy(state)
                database = Mock()
                with patch.dict(sys.modules, {"streamlit": SimpleNamespace(session_state=state),
                                              "utils": SimpleNamespace(supabase=database)}):
                    self.assertEqual(maintenance.cleanup_duplicates(), [])
                self.assertEqual(state, before)
                self.assertEqual(len(state["assignments"]), 2)
                database.assert_not_called()
                database.table.assert_not_called()

    def test_multiple_cancelled_records_keep_their_reason_and_id(self):
        rows = [self.cancelled, shift("another", is_cancelled=True, cancel_reason="Δεύτερη ακύρωση")]
        before = deepcopy(rows)
        self.assertEqual(maintenance.duplicate_active_slots(rows), [])
        self.assertEqual(rows, before)

    def test_distinct_active_ids_are_reported_but_not_deleted_even_with_different_notes(self):
        rows = [self.active, shift("second", notes="Άλλη παρατήρηση", arrivalTime="08:30")]
        before = deepcopy(rows)
        db = Mock()
        db.table.side_effect = AssertionError("Maintenance must never query or write the database")
        state = {"assignments": rows}
        with patch.dict(sys.modules, {"streamlit": SimpleNamespace(session_state=state),
                                     "utils": SimpleNamespace(supabase=db)}):
            result = maintenance.cleanup_duplicates()
            self.assertEqual(result, maintenance.cleanup_duplicates())
        self.assertEqual(result[0]["ids"], ("active", "second"))
        self.assertEqual(rows, before)
        self.assertIs(state["assignments"], rows)
        db.table.assert_not_called()

    def test_empty_bars_and_repeated_same_id_are_not_active_duplicate_staff(self):
        rows = [self.active, dict(self.active), shift("empty1", employeeId=""),
                shift("empty2", employeeId=None), shift("empty3", employeeId="  ")]
        self.assertEqual(maintenance.duplicate_active_slots(rows), [])

    def test_distinct_workers_projects_dates_or_times_are_not_duplicate_slots(self):
        rows = [self.active, shift("different-worker", employeeId="e2"),
                shift("different-project", projectId="p2"), shift("different-date", date="2026-12-19"),
                shift("different-time", endTime="13:00"), None, {"id": "invalid"}]
        self.assertEqual(maintenance.duplicate_active_slots(rows), [])

    def test_date_formats_and_time_seconds_match_same_slot_with_addresses_for_review(self):
        first = shift("one", notes=placement_details.combine_notes("", {"address": "Εγνατία 10"}))
        second = shift("two", date="2026-12-18", startTime="09:00:00", endTime="12:00:00",
                       notes=placement_details.combine_notes("", {"address": "Τσιμισκή 20"}))
        report, = maintenance.duplicate_active_slots([first, second])
        self.assertEqual(report["ids"], ("one", "two"))
        self.assertEqual(report["addresses"], ("Εγνατία 10", "Τσιμισκή 20"))

    def test_same_project_name_preserves_both_ids_assignments_patterns_and_colors(self):
        state = {
            "projects": deepcopy(self.projects),
            "assignments": [self.active, shift("other", projectId="p2")],
            "recurring_patterns": [{"id": "periodic", "projectId": "p2"}],
            "undo_stack": [], "data_dirty": False,
        }
        original = deepcopy(state)
        db = Mock()
        db.table.side_effect = RuntimeError("Injected former reassignment failure")
        with patch.dict(sys.modules, {"streamlit": SimpleNamespace(session_state=state),
                                     "utils": SimpleNamespace(supabase=db, track_deletion=Mock())}):
            groups = maintenance.cleanup_projects()
            self.assertEqual(groups, maintenance.cleanup_projects())
        self.assertEqual([p["id"] for p in groups[0]], ["p1", "p2"])
        self.assertEqual(state, original)
        db.table.assert_not_called()

    def test_same_id_blank_names_and_distinct_accents_are_not_homonym_groups(self):
        rows = [{"id": "p1", "name": "Άρης"}, {"id": "p1", "name": "Άρης"},
                {"id": "p2", "name": "Αρης"}, {"id": "p3", "name": ""},
                {"id": "p4", "name": None}, None]
        self.assertEqual(maintenance.homonymous_projects(rows), [])

    def test_review_shows_branch_addresses_and_counts_without_reassigning(self):
        projects = [{"id": "p1", "name": "EVEREST"}, {"id": "p2", "name": "EVEREST"}]
        rows = [shift("active", notes=placement_details.combine_notes("", {"address": "Εγνατία 10"})),
                shift("history", projectId="p2", is_cancelled=True)]
        patterns = [{"id": "weekly", "projectId": "p1", "type": "Εβδομαδιαία"},
                    {"id": "target", "projectId": "p2", "type": periodic_visits.TARGET_TYPE,
                     "notes": json.dumps({"name": "ΓΕΝΙΚΟΣ", "address": "Τσιμισκή 20",
                                          "visit_target": 1})}]
        # Pagination/retries may repeat an ID; show distinct record counts.
        rows.append(dict(rows[0]))
        patterns.append(dict(patterns[0]))
        original = deepcopy((projects, rows, patterns))
        report = maintenance.project_review_rows(maintenance.homonymous_projects(projects), rows, patterns)
        self.assertEqual([(r["ID έργου"], r["Γνωστές διευθύνσεις"], r["Ενεργές εγγραφές"],
                           r["Ακυρωμένες εγγραφές"], r["Περιοδικές / επαναλήψεις"]) for r in report],
                         [("p1", "Εγνατία 10", 1, 0, 1), ("p2", "Τσιμισκή 20", 0, 1, 1)])
        self.assertEqual((projects, rows, patterns), original)

    def test_review_is_invisible_when_no_anomalies(self):
        st = Mock()
        with patch.dict(sys.modules, {"streamlit": st}):
            maintenance.render_review([self.active, self.cancelled], [self.projects[0]], [], [])
        st.expander.assert_not_called()
        st.dataframe.assert_not_called()
        st.button.assert_not_called()

    def test_review_is_conditional_and_only_displays_data(self):
        from contextlib import nullcontext
        ui = Mock()
        ui.expander.side_effect = lambda *a, **k: nullcontext()
        assignments = [self.active, shift("second"), self.cancelled]
        before = deepcopy((assignments, self.projects))
        with patch.dict(sys.modules, {"streamlit": ui}):
            maintenance.render_review(assignments, self.projects, [], [{"id": "e1", "name": "Δοκιμή"}])
        self.assertEqual(ui.expander.call_count, 2)
        self.assertEqual(ui.dataframe.call_count, 2)
        self.assertEqual(ui.dataframe.call_args_list[0].args[0][0]["Ενεργές εγγραφές"], 2)
        self.assertEqual(len(ui.dataframe.call_args_list[1].args[0]), 2)
        ui.button.assert_not_called()
        self.assertEqual((assignments, self.projects), before)


try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class MaintenanceViewTests(unittest.TestCase):
    def test_real_streamlit_review_remains_read_only_and_disappears_on_clean_data(self):
        app = AppTest.from_string("""
import streamlit as st
from maintenance import render_review
clean = st.checkbox("Clean snapshot")
projects = [{"id": "p1", "name": "EVEREST"}]
assignments = [{"id": "one", "projectId": "p1", "employeeId": "e", "date": "2026-12-18",
                "startTime": "09:00", "endTime": "12:00", "notes": ""}]
if not clean:
    projects.append({"id": "p2", "name": "EVEREST"})
    assignments.append({**assignments[0], "id": "two"})
render_review(assignments, projects, [], [{"id": "e", "name": "Δοκιμή"}])
st.caption(f"Rows: {len(assignments)} / {len(projects)}")
""").run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.expander), 2)
        self.assertEqual(len(app.dataframe), 2)
        self.assertEqual(app.dataframe[0].value.iloc[0]["Ενεργές εγγραφές"], 2)
        self.assertEqual(app.caption[-1].value, "Rows: 2 / 2")
        self.assertEqual(len(app.button), 0)
        app.checkbox[0].check().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.expander), 0)
        self.assertEqual(len(app.dataframe), 0)
        self.assertEqual(app.caption[-1].value, "Rows: 1 / 1")


if __name__ == "__main__":
    unittest.main()
