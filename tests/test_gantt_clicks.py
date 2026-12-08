import ast
from datetime import date, time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import gantt_grid_shift


ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "pages" / "1_Gantt_Dashboard.py"
HTML = ROOT / "gantt_html.py"


class State(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


class DesktopGanttClicks(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(PAGE.read_text(encoding="utf-8"))
        names = {"clear_bar_selection", "select_bar_for_edit", "handle_chart_click"}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        html_tree = ast.parse(HTML.read_text(encoding="utf-8"))
        prefix = next(
            ast.literal_eval(node.value)
            for node in html_tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "BAR_CLICK_PREFIX" for target in node.targets)
        )
        self.state = State(detector_version=0, edit_form_prefill={"notes": "Old draft"})
        self.rerun = Mock()
        self.pick = Mock()
        self.groups = {"group-1": {}, "group-2": {}}
        self.mapping = {"bar_1": "group-1", "bar_2": "group-2"}
        self.env = {
            "st": SimpleNamespace(session_state=self.state, rerun=self.rerun),
            "gantt_html": SimpleNamespace(BAR_CLICK_PREFIX=prefix),
            "gantt_grid_shift": gantt_grid_shift,
            "gantt_staff_transfer": SimpleNamespace(DROP_PREFIX="gantt_staff_drop:", pick_bar=self.pick),
            "gantt_time_drag": SimpleNamespace(DROP_PREFIX="gantt_time_drop:"),
            "transfer_mode": False,
            "time_mode": False,
            "is_full_admin": True,
            "presentation_mode": False,
            "start_of_week": date(2026, 11, 16),
            "wk_groups": self.groups,
        }
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(PAGE), "exec"), self.env)
        self.prefix = prefix

    def click(self, safe_id, nonce):
        self.env["handle_chart_click"](f"{self.prefix}{safe_id}:{nonce}", self.mapping)

    def test_first_click_after_reset_keeps_the_selected_bar_open(self):
        self.env["clear_bar_selection"]()
        self.assertTrue(self.state.reset_edit_bar_select_next_run)
        self.click("bar_1", "first")
        self.assertFalse(self.state.reset_edit_bar_select_next_run)
        self.assertEqual(self.state.clicked_key, "group-1")
        self.assertEqual(self.state.edit_bar_select_widget, "group-1")
        self.assertTrue(self.state.trigger_scroll)
        self.assertTrue(self.state.skip_remote_sync_once)
        self.assertNotIn("edit_form_prefill", self.state)
        self.rerun.assert_called_once()

    def test_new_click_on_the_same_bar_is_distinct_from_a_replayed_value(self):
        self.click("bar_1", "first")
        self.state.trigger_scroll = False
        self.click("bar_1", "first")
        self.rerun.assert_called_once()
        self.assertFalse(self.state.trigger_scroll)

        self.click("bar_1", "second")
        self.assertEqual(self.rerun.call_count, 2)
        self.assertTrue(self.state.trigger_scroll)

    def test_transfer_mode_still_selects_the_bar_for_staff_transfer(self):
        self.env["transfer_mode"] = True
        self.click("bar_2", "first")
        self.pick.assert_called_once_with(self.state, "group-2", self.groups)
        self.assertNotIn("edit_bar_select_widget", self.state)

    def test_click_for_a_bar_outside_the_snapshot_is_ignored(self):
        self.click("bar_removed", "first")
        self.rerun.assert_not_called()
        self.assertNotIn("clicked_key", self.state)

    def test_grid_click_prefills_the_visible_day_and_ignores_replay(self):
        event = gantt_grid_shift.EVENT_PREFIX + "2026-11-19:720:a"
        self.env["handle_chart_click"](event, self.mapping)
        self.assertEqual(self.state[gantt_grid_shift.PREFILL_KEY], (date(2026, 11, 19), time(12)))
        self.assertTrue(self.state.skip_remote_sync_once)
        self.assertIsNone(self.state.clicked_key)
        self.env["handle_chart_click"](event, self.mapping)
        self.rerun.assert_called_once()

    def test_grid_click_rejects_out_of_week_dates_and_other_modes(self):
        handle = self.env["handle_chart_click"]
        for value in ("2026-11-24:720:a", "2026-11-19:722:b", "2026-11-19:1440:c", "invalid"):
            handle(gantt_grid_shift.EVENT_PREFIX + value, self.mapping)
        for flag, value in (("transfer_mode", True), ("time_mode", True), ("presentation_mode", True),
                            ("is_full_admin", False)):
            before = self.env[flag]
            self.env[flag] = value
            handle(gantt_grid_shift.EVENT_PREFIX + "2026-11-19:720:a", self.mapping)
            self.env[flag] = before
        self.assertNotIn(gantt_grid_shift.PREFILL_KEY, self.state)
        self.rerun.assert_not_called()
