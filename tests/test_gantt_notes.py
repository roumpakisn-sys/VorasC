from datetime import date, time
import unittest
from unittest.mock import Mock, patch

try:
    import gantt_notes as notes
    from streamlit.testing.v1 import AppTest
except ModuleNotFoundError as exc:
    if exc.name != "streamlit":
        raise
    AppTest = None


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class GanttNotesTests(unittest.TestCase):
    def test_reads_only_the_requested_owner_and_week(self):
        start = date(2026, 12, 28)
        client = Mock()
        query = client.table.return_value.select.return_value
        week = query.eq.return_value.gte.return_value
        week.lt.return_value.execute.return_value.data = [
            {"preference_key": "gantt_note:2027-01-02:2",
             "preference_value": {"kind": "appointment", "time": "10:00", "text": "Ραντεβού"}},
            {"preference_key": "gantt_note:2026-12-28:1",
             "preference_value": {"kind": "reminder", "time": None, "text": "Υπενθύμιση"}},
        ]
        self.assertEqual([day for day, _ in notes.load_week(client, "Admin", start)],
                         [start, date(2027, 1, 2)])
        query.eq.assert_called_once_with("username", "Admin")
        query.eq.return_value.gte.assert_called_once_with("preference_key", "gantt_note:2026-12-28:")
        week.lt.assert_called_once_with("preference_key", "gantt_note:2027-01-04:")

    def test_form_validates_then_saves_and_refreshes_notes(self):
        def app():
            from datetime import date
            from unittest.mock import Mock

            import streamlit as st
            import gantt_notes

            st.session_state["current_user"] = "Admin"
            st.session_state["authenticated"] = True
            day = date(2026, 12, 7)
            gantt_notes.render(Mock(), day, day, "gantt")

        with patch.object(notes, "load_week", side_effect=[
            [], [(date(2026, 12, 7), {"kind": "appointment", "time": "10:15", "text": "Επίσκεψη"})],
        ]) as load, patch.object(notes, "save_note", wraps=notes.save_note) as save:
            page = AppTest.from_function(app).run()
            page.radio[0].set_value("appointment")
            page.text_area[0].set_value("Επίσκεψη")
            page.button[0].click().run()
            self.assertFalse(page.exception)
            self.assertIn("Διάλεξε ώρα για το ραντεβού.", [item.value for item in page.error])
            save.call_args.args[0].table.assert_not_called()

            page.time_input[0].set_value(time(10, 15))
            page.button[0].click().run()
            self.assertFalse(page.exception)
            self.assertEqual(page.text_area[0].value, "")
            self.assertIn("07/12 · Ραντεβού · 10:15 — Επίσκεψη", [item.value for item in page.text])
            self.assertEqual(load.call_count, 2)
            args = save.call_args.args
            args[0].table.return_value.upsert.assert_called_once_with(
                {"username": "Admin", "preference_key": f"gantt_note:2026-12-07:{args[-1]}",
                 "preference_value": {"kind": "appointment", "time": "10:15", "text": "Επίσκεψη"}},
                on_conflict="username,preference_key",
            )
