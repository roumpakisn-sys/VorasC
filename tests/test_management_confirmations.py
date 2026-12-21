from copy import deepcopy
from datetime import date
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from leave_management import leave_totals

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
