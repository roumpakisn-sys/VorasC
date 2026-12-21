import ast
from copy import deepcopy
from contextlib import nullcontext, redirect_stdout
from datetime import date, timedelta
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
    def load(self, responses, *, deleted_at=None, page_size=500, delete_between_pages=False):
        state = State(last_sync_time=PREVIOUS, assignments=[{"id": "removed"}], employees=[])
        barrier = Barrier(7, timeout=3)
        self.queries = {}

        def table(name):
            query = self.queries.setdefault(name, Mock())

            def page(start, end, cursor=None):
                if cursor is None:
                    barrier.wait()
                if name == "deleted_records":
                    value = [{
                        "id": 1, "table_name": "assignments", "record_id": "removed", "deleted_at": deleted_at,
                    }]
                else:
                    value = responses.get(name, [])
                if isinstance(value, Exception):
                    raise value
                result = [dict(row) for row in value if cursor is None or row["id"] > cursor][start:end + 1]
                if delete_between_pages and name == "assignments" and cursor is None:
                    value.pop(0)
                return SimpleNamespace(execute=lambda: SimpleNamespace(data=result))

            ordered = query.select.return_value.gte.return_value.order.return_value
            ordered.range.side_effect = page
            def after_id(field, cursor):
                self.assertEqual(field, "id")
                return SimpleNamespace(range=lambda start, end: page(start, end, cursor))
            ordered.gt.side_effect = after_id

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
        module.actual_clock = module.get_db_current_time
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

    def test_deletion_before_next_delta_page_does_not_skip_surviving_shift(self):
        rows = [{"id": f"a{i}", "date": "2026-11-20"} for i in range(3)]
        module, state, _ = self.load({"assignments": rows}, page_size=2, delete_between_pages=True)
        self.assertTrue(module.sync_data_incremental(silent=True))
        self.assertIn("a2", [row["id"] for row in state.assignments])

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


    def test_failed_time_rpc_does_not_read_or_advance_and_next_attempt_recovers(self):
        module, state, changed = self.load({
            "assignments": [{"id": "added", "date": "2026-11-20"}],
        })
        module.get_db_current_time = module.actual_clock
        rpc = Mock()
        module.supabase.rpc = rpc
        rpc.return_value.execute.side_effect = [
            ConnectionResetError("synthetic transport failure"),
            SimpleNamespace(data="2026-11-20T11:00:30"),  # Untrusted naive time.
            SimpleNamespace(data="2026-11-20T13:00:30+02:00"),
        ]
        for _ in range(2):
            with redirect_stdout(io.StringIO()):
                self.assertFalse(module.sync_data_incremental(silent=True))
            self.assertEqual(state.last_sync_time, PREVIOUS)
            self.assertEqual(state.assignments, [{"id": "removed"}])
            self.assertEqual(self.queries, {})
            changed.assert_not_called()
        self.assertTrue(module.sync_data_incremental(silent=True))
        self.assertEqual(state.last_sync_time, NEXT)
        self.assertEqual(state.assignments, [{"id": "added", "date": date(2026, 11, 20)}])

    def test_manual_lookback_uses_database_clock_and_does_not_skip_older_pending_changes(self):
        for previous, expected in ((PREVIOUS, "2026-11-19T11:00:30+00:00"),
                                   ("2026-11-17T11:00:00+00:00", "2026-11-17T10:59:00+00:00")):
            with self.subTest(previous=previous):
                module, state, _ = self.load({"evaluations": RuntimeError("network down")})
                state.last_sync_time = previous
                with redirect_stdout(io.StringIO()):
                    self.assertFalse(module.sync_data_incremental(silent=True, lookback=timedelta(days=1)))
                self.assertEqual(state.last_sync_time, previous)
                self.queries["assignments"].select.return_value.gte.assert_called_once_with("updated_at", expected)


class FullSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.state = State(last_sync_time=PREVIOUS, employees=[{"id": "old-employee"}],
                           assignments=[{"id": "old-assignment"}], projects=[{"id": "old-project"}],
                           leaves=[], recurring_patterns=[], evaluations=[])
        self.fail_page = True
        self.delete_between_pages = False
        self.ranges = []
        self.orders = []
        self.fixtures = {
            "employees": [{"id": "new-employee"}],
            "projects": [{"id": "new-project"}],
            "assignments": [{"id": f"a{i:04}", "date": "2026-11-20"} for i in range(1001)],
            "leaves": [], "recurring_patterns": [], "evaluations": [],
        }

        def table(name):
            query = Mock()
            query.select.return_value = query

            def ordered(field):
                self.orders.append((name, field))
                return query

            def page(start, end, cursor=None):
                self.ranges.append((name, start, end, cursor))
                if self.fail_page and name == "assignments" and cursor is not None:
                    raise ConnectionResetError("synthetic failure after first page")
                fixtures = self.fixtures[name]
                rows = deepcopy([row for row in fixtures if cursor is None or row["id"] > cursor][start:end + 1])
                if self.delete_between_pages and name == "assignments" and cursor is None:
                    fixtures.pop(0)
                return SimpleNamespace(execute=lambda: SimpleNamespace(data=rows))

            query.order.side_effect = ordered
            query.range.side_effect = page
            query.gt.side_effect = lambda field, cursor: SimpleNamespace(
                range=lambda start, end: page(start, end, cursor))

            return query

        self.client = SimpleNamespace(table=table, rpc=Mock(return_value=SimpleNamespace(
            execute=lambda: SimpleNamespace(data=NEXT),
        )))
        root = Path(__file__).resolve().parents[1]
        tree = ast.parse((root / "utils.py").read_text())
        fetch = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name == "fetch_paginated")
        env = {"supabase": self.client}
        exec(compile(ast.Module(body=[fetch], type_ignores=[]), "<fetch>", "exec"), env)
        self.changed = Mock()
        helpers = SimpleNamespace(supabase=self.client, fetch_paginated=env["fetch_paginated"],
                                  safe_date_parse=date.fromisoformat, mark_data_changed=self.changed)
        spec = importlib.util.spec_from_file_location("db_full_test", root / "database.py")
        self.module = importlib.util.module_from_spec(spec)
        st = SimpleNamespace(session_state=self.state, spinner=lambda *_: nullcontext())
        with patch.dict(sys.modules, {"streamlit": st, "utils": helpers}):
            spec.loader.exec_module(self.module)
        self.addCleanup(self.module._sync_reads.shutdown)

    def test_tables_load_concurrently_and_publish_only_after_completion(self):
        self.fail_page = False
        tables = self.module.TABLES_TO_SYNC
        gate = Barrier(len(tables), timeout=5)
        original = self.module.utils.fetch_paginated
        before = deepcopy(self.state)

        def load(table, *, strict):
            gate.wait()
            self.assertEqual(self.state, before)
            return original(table, strict=strict)

        self.module.utils.fetch_paginated = load
        self.assertTrue(self.module.sync_data_incremental(silent=True, force_full=True))
        self.assertEqual(len(self.state.assignments), 1001)
        self.changed.assert_called_once()

    def test_failed_second_page_preserves_all_tables_and_cursor_then_retries_successfully(self):
        before = deepcopy(self.state)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(self.module.sync_data_incremental(silent=True, force_full=True))
        self.assertEqual(dict(self.state), dict(before))
        self.changed.assert_not_called()
        self.assertIn(("assignments", 0, 999, "a0999"), self.ranges)
        self.fail_page = False
        self.assertTrue(self.module.sync_data_incremental(silent=True, force_full=True))
        self.assertEqual(self.state.last_sync_time, NEXT)
        self.assertEqual(len(self.state.assignments), 1001)
        self.assertEqual(len({r["id"] for r in self.state.assignments}), 1001)
        self.assertEqual(self.state.assignments[-1]["date"], date(2026, 11, 20))
        self.assertEqual(self.state.employees, self.fixtures["employees"])
        self.assertEqual(set(self.orders), {(table, "id") for table in self.fixtures})
        self.changed.assert_called_once()

    def test_deletion_during_full_load_does_not_skip_an_unchanged_shift(self):
        self.fail_page = False
        self.delete_between_pages = True
        self.assertTrue(self.module.sync_data_incremental(silent=True, force_full=True))
        self.assertIn("a1000", [row["id"] for row in self.state.assignments])
        self.assertEqual(len({r["id"] for r in self.state.assignments}), 1001)
        # A concurrent deletion from the first page is reconciled by the next delta.

    def test_initial_failure_does_not_publish_partial_data(self):
        self.state.last_sync_time = None
        before = deepcopy(self.state)
        with redirect_stdout(io.StringIO()):
            self.assertFalse(self.module.sync_data_incremental(silent=True))
        self.assertEqual(dict(self.state), dict(before))
        self.changed.assert_not_called()

    def test_invalid_or_future_cursor_rebuilds_instead_of_skipping_records(self):
        self.fail_page = False
        for cursor in ("2026-11-20T11:02:00+00:00", "2026-11-20T11:00:00", "invalid"):
            with self.subTest(cursor=cursor):
                self.state.last_sync_time = cursor
                self.assertTrue(self.module.sync_data_incremental(silent=True))
                self.assertEqual(len(self.state.assignments), 1001)
                self.assertEqual(self.state.last_sync_time, NEXT)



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
        self.cleanup_duplicates.assert_not_called()
        self.cleanup_projects.assert_not_called()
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
        self.cleanup_duplicates.assert_not_called()

    def test_navigation_never_runs_legacy_project_merge_or_shift_cleanup(self):
        self.state.projects = [{"id": "p1", "name": "Έργο"}, {"id": "p2", "name": "Έργο"}]
        original_projects = self.state.projects
        self.cleanup_projects.side_effect = lambda: self.state.update(projects=[{"id": "kept"}])
        self.visit_page()
        self.visit_page()
        self.visit_page()
        self.cleanup_projects.assert_not_called()
        self.cleanup_duplicates.assert_not_called()
        self.assertIs(self.state.projects, original_projects)
        self.assertEqual(set(self.state.proj_map), {"p1", "p2"})
        self.assertFalse(self.state.data_dirty)


    def test_failed_initial_read_blocks_page_and_defers_writes_until_verified_snapshot(self):
        class PageStopped(Exception):
            pass
        self.env["supabase"] = object()
        self.state.current_user = "test-user"
        self.state.full_sync_done_for_user = "test-user"  # Legacy flag must not bypass strict read.
        self.state.skip_remote_sync_once = True
        self.state.last_auto_extend_check = -10000
        st = self.env["st"]
        st.error = Mock()
        st.button = Mock(return_value=False)
        st.stop = Mock(side_effect=PageStopped)
        self.database.sync_data_incremental.return_value = False
        with self.assertRaises(PageStopped):
            self.visit_page()
        self.database.sync_data_incremental.assert_called_once_with(force_full=True)
        self.assertNotIn("verified_sync_snapshot_for_user", self.state)
        self.cleanup_duplicates.assert_not_called()
        self.cleanup_projects.assert_not_called()
        self.auto_extend.assert_not_called()
        self.database.sync_data_incremental.return_value = True
        self.visit_page()
        self.assertEqual(self.state.verified_sync_snapshot_for_user, "test-user")
        self.cleanup_duplicates.assert_not_called()
        self.cleanup_projects.assert_not_called()
        self.auto_extend.assert_called_once()
        self.visit_page()
        self.database.sync_data_incremental.assert_called_with()

    def test_failed_established_session_defers_automatic_writes(self):
        self.env["supabase"] = object()
        self.state.current_user = "test-user"
        self.state.verified_sync_snapshot_for_user = "test-user"
        self.state.data_dirty = True
        self.state.last_auto_extend_check = -10000
        self.env["st"].warning = Mock()
        self.database.sync_data_incremental.return_value = False
        self.visit_page()
        self.env["st"].warning.assert_called_once()
        self.cleanup_duplicates.assert_not_called()
        self.cleanup_projects.assert_not_called()
        self.auto_extend.assert_not_called()
        self.assertTrue(self.state.data_dirty)
        self.database.sync_data_incremental.return_value = True
        self.visit_page()
        self.cleanup_duplicates.assert_not_called()
        self.cleanup_projects.assert_not_called()
        self.auto_extend.assert_called_once()
