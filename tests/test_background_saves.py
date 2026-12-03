import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock
import uuid

import background_saves


class BackgroundSaveTests(unittest.TestCase):
    def make_writer(self, responses):
        root = Path(__file__).resolve().parents[1]
        node = next(
            n for n in ast.parse((root / "utils.py").read_text()).body
            if isinstance(n, ast.FunctionDef) and n.name == "db_insert_bulk_background"
        )
        self.state = {"current_user": "Admin"}
        self.client = Mock()
        self.assignment_insert = Mock()
        self.assignment_insert.return_value.execute.side_effect = responses
        self.audit_insert = Mock()
        self.client.table.side_effect = {
            "assignments": SimpleNamespace(insert=self.assignment_insert),
            "activity_logs": SimpleNamespace(insert=self.audit_insert),
        }.__getitem__
        self.sync = Mock()

        def run_worker(target, daemon):
            return SimpleNamespace(start=target)

        env = {
            "st": SimpleNamespace(session_state=self.state),
            "supabase": self.client,
            "serialize_dates": lambda rows: rows,
            "threading": SimpleNamespace(Thread=run_worker),
            "touch_app_sync_state": self.sync,
            "datetime": datetime,
            "uuid": uuid,
            "print": Mock(),
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), "utils.py", "exec"), env)
        return env["db_insert_bulk_background"]

    def test_partial_save_tracks_the_failed_rows_and_logs_only_confirmed_writes(self):
        writer = self.make_writer([None, RuntimeError("write rejected")])
        rows = [{"id": str(i)} for i in range(501)]
        writer("assignments", rows, title="ISOMAT", recurring_id="series")
        job = next(iter(self.state[background_saves.JOBS_KEY].values()))
        status = job.snapshot()
        self.assertEqual(status.saved, 500)
        self.assertEqual(status.unconfirmed, ({"id": "500"},))
        self.assertIsNotNone(status.finished_at)
        self.sync.assert_called_once()
        self.assertEqual(self.audit_insert.call_args.args[0]["details"], "Αποθηκεύτηκαν 500 από 501 βάρδιες.")

    def test_failed_write_stays_visible_and_opens_its_exact_series(self):
        writer = self.make_writer([RuntimeError("write rejected")])
        writer("assignments", [{"id": "failed"}], title="<ISOMAT>", recurring_id="series")
        jobs = self.state[background_saves.JOBS_KEY]
        job = next(iter(jobs.values()))
        status = job.snapshot()
        self.assertEqual(background_saves.visible_jobs(jobs, now=status.finished_at + 100), [(job, status)])
        self.assertIn("&lt;ISOMAT&gt;", background_saves.progress_html(job, status))
        self.assertIn('max="1" value="0"', background_saves.progress_html(job, status))
        self.sync.assert_not_called()
        self.audit_insert.assert_not_called()

        st = SimpleNamespace(
            session_state=self.state, html=Mock(), container=MagicMock(),
            button=Mock(return_value=True), switch_page=Mock(), fragment=Mock(),
        )
        background_saves.render_progress(st)
        st.fragment.assert_not_called()
        st.switch_page.assert_called_once_with("pages/2_Management.py")
        self.state[background_saves.DETAIL_KEY] = self.state.pop(background_saves.TARGET_KEY)
        self.assertEqual(background_saves.selected_failure(self.state).recurring_id, "series")

    def test_completed_success_expires_and_an_active_job_keeps_polling(self):
        job = background_saves.BackgroundSave("Έργο", "series", 2)
        jobs = {job.id: job}
        self.assertNotIn('value="0"', background_saves.progress_html(job, job.snapshot()))
        st = SimpleNamespace(
            session_state={background_saves.JOBS_KEY: jobs}, html=Mock(), container=MagicMock(),
            button=Mock(), fragment=Mock(side_effect=lambda render, **_: render),
        )
        background_saves.render_progress(st)
        self.assertEqual(st.fragment.call_args.kwargs, {"run_every": 1})
        st.button.assert_not_called()
        job.record(saved=2)
        job.finish()
        status = job.snapshot()
        self.assertIn('max="2" value="2"', background_saves.progress_html(job, status))
        self.assertEqual(background_saves.visible_jobs(jobs, now=status.finished_at + 9), [])
