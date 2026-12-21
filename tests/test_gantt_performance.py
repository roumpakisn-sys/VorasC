from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import gantt_search
import maintenance
from test_ui_storage import State

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


DAY = date(2026, 12, 21)


def shift(ident, **overrides):
    return {**dict(id=ident, employeeId="e", projectId="p", date=DAY,
                   startTime="08:00", endTime="12:00"), **overrides}


class SnapshotTests(unittest.TestCase):
    def test_search_combines_terms_and_invalidates_on_change_of_version_user_or_period(self):
        state = State(current_user="one", local_gantt_version=1,
                      proj_map={"p": {"name": "Άρης"}}, emp_map={"e": {"name": "Μαρία"}},
                      assignments_by_date={DAY: [shift("a", is_cancelled=True)]})
        query = "ΜΑΡΙΑ αρης"
        expected = gantt_search.find_placements(state.assignments_by_date, state.proj_map, state.emp_map, query)
        self.assertEqual(expected, [(DAY, "a", "21/12/2026 · 08:00–12:00 · Άρης · Μαρία · Ακυρωμένη")])
        first = gantt_search._session_matches(state, query, None)
        self.assertEqual(list(gantt_search._labelled(first)), expected)
        self.assertIs(gantt_search._session_matches(state, query, None), first)
        state.current_user = "two"
        self.assertIsNot(gantt_search._session_matches(state, query, None), first)
        state.local_gantt_version += 1
        state.assignments_by_date[DAY] = [shift("b")]
        self.assertEqual(gantt_search._session_matches(state, query, None)[0][1], "b")
        self.assertFalse(gantt_search._session_matches(state, query, DAY + timedelta(days=1)))
        self.assertFalse(gantt_search._session_matches(state, "άλλο", None))

    def test_read_only_review_reused_until_schedule_or_user_changes(self):
        state = State(current_user="one", local_gantt_version=10,
                      assignments=[shift("a"), shift("b")])
        first = maintenance.session_review(state)
        self.assertTrue(first["shift_rows"])
        self.assertIs(maintenance.session_review(state), first)
        state.current_user = "two"
        self.assertIsNot(maintenance.session_review(state), first)
        state.assignments = [shift("a")]
        state.local_gantt_version += 1
        self.assertFalse(maintenance.session_review(state)["shift_rows"])


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class GanttPerformanceTests(unittest.TestCase):
    def test_week_filter_never_scans_history_and_keeps_vacancies_and_search_target(self):
        import gantt_live_view
        import gantt_filters
        hidden, vacant = shift("a"), shift("b", employeeId="")
        history = DAY - timedelta(days=1)
        sunday = DAY + timedelta(days=6)
        rows = {history: Mock(), DAY: [hidden, vacant], sunday: [shift("c", projectId="other")],
                sunday + timedelta(days=1): Mock()}
        state = {gantt_filters._known_projects_key(): ["p"]}
        with patch.object(gantt_filters, "st", SimpleNamespace(session_state=state)):
            filtered = gantt_live_view._visible_week(rows, DAY, [], (history, "old"))
            self.assertEqual(filtered, {DAY: [vacant], sunday: rows[sunday]})
            selected = gantt_live_view._visible_week(rows, DAY, [], (DAY, "a"))
            self.assertEqual(selected[DAY], [hidden, vacant])
        self.assertEqual(rows[DAY], [hidden, vacant])

    @staticmethod
    def filter_app():
        import streamlit as st
        from gantt_filters import render_recurring_project_visibility_filter
        st.session_state.setdefault("current_user", "one")
        render_recurring_project_visibility_filter(
            [{"id": "p", "name": "Α"}, {"id": "q", "name": "Β"}],
            [{"projectId": "p"}, {"projectId": "q"}],
        )

    def test_filter_saves_once_per_change_never_on_load_or_unrelated_rerun(self):
        with patch("gantt_filters._load_hidden_projects_from_db", return_value=["p"]) as load, \
                patch("gantt_filters._save_hidden_projects_to_db", return_value=True) as save:
            page = AppTest.from_function(self.filter_app).run()
            self.assertFalse(page.exception)
            page.run()
            load.assert_called_once()
            save.assert_not_called()
            self.assertFalse(page.checkbox[0].value)
            page.checkbox[0].check().run()
            save.assert_called_once_with([])
            page.button(key="show_all_recurring_projects").click().run()
            save.assert_called_once()
            page.button(key="hide_all_recurring_projects").click().run()
            self.assertFalse(page.exception)
            self.assertEqual(save.call_count, 2)
            save.assert_called_with(["p", "q"])
            page.run()
            self.assertEqual(save.call_count, 2)

    def test_failed_load_never_overwrites_preferences_and_failed_edit_retries(self):
        with patch("gantt_filters._load_hidden_projects_from_db", return_value=None), \
                patch("gantt_filters._save_hidden_projects_to_db", side_effect=[False, True]) as save:
            page = AppTest.from_function(self.filter_app).run()
            save.assert_not_called()
            page.checkbox[0].uncheck().run()
            save.assert_called_once_with(["p"])
            page.run().run()
            self.assertFalse(page.exception)
            self.assertEqual(save.call_count, 2)
            save.assert_called_with(["p"])

    def test_search_pages_and_result_navigation(self):
        def app():
            import streamlit as st
            from datetime import date
            from gantt_search import render_schedule_search
            state = st.session_state
            today = date(2026, 12, 21)
            state.proj_map = {"p": {"name": "Έργο"}}
            state.emp_map = {}
            state.local_gantt_version = 1
            state.assignments_by_date = {today: [dict(id=str(n), projectId="p") for n in range(13)]}
            def open_result(day, ident):
                state.selected = (day, ident)
            render_schedule_search(state, today, open_result, key="demo")

        page = AppTest.from_function(app).run()
        page.text_input[0].set_value("εργο").run()
        self.assertEqual(len(page.button), 12)
        page.number_input[0].set_value(2).run()
        self.assertEqual(len(page.button), 1)
        page.button[0].click().run()
        self.assertFalse(page.exception)
        self.assertEqual(page.session_state["selected"], (DAY, "9"))
