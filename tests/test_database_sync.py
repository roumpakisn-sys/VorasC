import ast
from contextlib import redirect_stdout
from datetime import date
import importlib.util
import io
from pathlib import Path
import sys
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_ui_storage import State


PREVIOUS = "2026-11-20T11:00:00+00:00"
NEXT = "2026-11-20T11:00:30+00:00"


class IncrementalSyncTests(unittest.TestCase):
    def load(self, responses, *, deleted_at=None, page_size=500):
        state = State(last_sync_time=PREVIOUS, assignments=[{"id": "removed"}], employees=[])
        barrier = Barrier(7, timeout=3)
        self.queries = {}

        def table(name):
            query = self.queries.setdefault(name, Mock())

            def page(start, end):
                if not start:
                    barrier.wait()
                if name == "deleted_records":
                    value = [{
                        "table_name": "assignments", "record_id": "removed", "deleted_at": deleted_at,
                    }]
                else:
                    value = responses.get(name, [])
                if isinstance(value, Exception):
                    raise value
                return SimpleNamespace(execute=lambda: SimpleNamespace(
                    data=[dict(row) for row in value[start:end + 1]],
                ))

            query.select.return_value.gte.return_value.order.return_value.order.return_value.range.side_effect = page
            return query

        helpers = SimpleNamespace(
            supabase=SimpleNamespace(table=table), safe_date_parse=date.fromisoformat,
            mark_data_changed=Mock(),
        )
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("db_sync_test", root / "database.py")
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"streamlit": SimpleNamespace(session_state=state), "utils": helpers}):
            spec.loader.exec_module(module)
        self.addCleanup(module._sync_reads.shutdown)
        module.get_db_current_time = lambda: NEXT
        module.SYNC_PAGE_SIZE = page_size
        return module, state, helpers.mark_data_changed

    def test_updates_and_deletions_are_read_in_parallel(self):
        module, state, changed = self.load({"assignments": [{"id": "added", "date": "2026-11-20"}]})
        module.sync_data_incremental(silent=True)
        self.assertEqual(state.assignments, [{"id": "added", "date": date(2026, 11, 20)}])
        self.assertEqual(state.last_sync_time, NEXT)
        changed.assert_called_once()

    def test_reads_late_commits_and_all_pages_without_rebuilding_unchanged_data(self):
        rows = [
            {"id": str(index), "date": "2026-11-20", "updated_at": "2026-11-20T10:59:55+00:00"}
            for index in range(3)
        ]
        module, state, changed = self.load({"assignments": rows}, page_size=2)
        module.sync_data_incremental(silent=True)
        query = self.queries["assignments"].select.return_value
        query.gte.assert_called_with("updated_at", "2026-11-20T10:59:00+00:00")
        self.assertEqual(len(state.assignments), 3)

        changed.reset_mock()
        later = "2026-11-20T11:00:45+00:00"
        module.get_db_current_time = lambda: later
        module.sync_data_incremental(silent=True)
        self.assertEqual(state.last_sync_time, later)
        changed.assert_not_called()

    def test_overlapping_reads_respect_deletion_and_later_reinsertion(self):
        for modified, expected in (("09:00:00", []), ("11:00:00", ["removed"])):
            with self.subTest(modified=modified):
                module, state, _ = self.load({
                    "assignments": [{"id": "removed", "date": "2026-11-20",
                                     "updated_at": f"2026-11-20T{modified}Z"}],
                }, deleted_at="2026-11-20T10:00:00Z")
                module.sync_data_incremental(silent=True)
                self.assertEqual([row["id"] for row in state.assignments], expected)

    def test_failed_read_keeps_existing_snapshot_and_cursor(self):
        module, state, changed = self.load({
            "employees": [{"id": "new"}], "evaluations": RuntimeError("network down"),
        })
        with redirect_stdout(io.StringIO()):
            module.sync_data_incremental(silent=True)
        self.assertEqual(state.employees, [])
        self.assertEqual(state.assignments, [{"id": "removed"}])
        self.assertEqual(state.last_sync_time, PREVIOUS)
        changed.assert_not_called()


class PageInitializationTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "utils.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {"init_data_and_sync", "init_undo_stack", "rebuild_schedule_indexes", "mark_data_changed"}
        helpers = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.state = State(
            employees=[], projects=[], assignments=[], leaves=[], last_auto_extend_check=100,
        )
        self.database = SimpleNamespace(sync_data_incremental=Mock())
        self.cleanup_duplicates = Mock()
        self.cleanup_projects = Mock()
        self.auto_extend = Mock()
        self.env = {
            "st": SimpleNamespace(session_state=self.state), "supabase": None,
            "date": date, "time": SimpleNamespace(time=lambda: 100),
            "safe_date_parse": date.fromisoformat,
            "cleanup_duplicates": self.cleanup_duplicates,
            "cleanup_projects": self.cleanup_projects,
            "auto_extend_recurring_patterns": self.auto_extend,
        }
        exec(compile(ast.Module(body=helpers, type_ignores=[]), str(path), "exec"), self.env)

    def visit_page(self):
        with patch.dict(sys.modules, {"database": self.database}):
            self.env["init_data_and_sync"]()

    def test_navigation_reuses_unchanged_indexes_and_still_checks_the_database(self):
        self.visit_page()
        original_index = self.state.assignments_by_date
        self.visit_page()
        self.assertIs(self.state.assignments_by_date, original_index)
        self.cleanup_duplicates.assert_called_once()
        self.cleanup_projects.assert_called_once()
        self.assertEqual(self.database.sync_data_incremental.call_count, 2)

    def test_incoming_changes_are_normalized_and_reindexed_on_navigation(self):
        self.visit_page()

        def apply_incoming_change():
            self.state.assignments = [{"id": "added", "date": "2026-11-20"}]
            self.env["mark_data_changed"]()

        self.database.sync_data_incremental.side_effect = apply_incoming_change
        self.visit_page()
        self.assertEqual(self.state.assignments_by_date, {
            date(2026, 11, 20): [{"id": "added", "date": date(2026, 11, 20)}],
        })
        self.assertEqual(self.cleanup_duplicates.call_count, 2)

    def test_project_merges_schedule_one_follow_up_cleanup(self):
        self.cleanup_projects.side_effect = lambda: self.state.update(projects=[{"id": "kept"}])
        self.visit_page()
        self.cleanup_projects.side_effect = None
        self.visit_page()
        self.visit_page()
        self.assertEqual(self.cleanup_duplicates.call_count, 2)
        self.assertFalse(self.state.data_dirty)
