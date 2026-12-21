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
    def test_reads_own_notes_and_shared_reminders_from_the_requested_week(self):
        start = date(2026, 12, 28)
        client = Mock()
        query = client.table.return_value.select.return_value
        week = query.in_.return_value.gte.return_value
        week.lt.return_value.execute.return_value.data = [
            {"id": "p2", "updated_at": "2026-12-01T10:00:00+00:00",
             "username": "Admin", "preference_key": "gantt_note:2027-01-02:2",
             "preference_value": {"kind": "appointment", "time": "10:00", "text": "Ραντεβού"}},
            {"id": "p1", "updated_at": "2026-12-01T10:00:00+00:00",
             "username": notes.SHARED_OWNER, "preference_key": "gantt_note:2026-12-28:1",
             "preference_value": {"kind": "reminder", "time": None, "text": "Υπενθύμιση", "created_by": "EXOU"}},
            {"username": "NAK", "preference_key": "gantt_note:2026-12-29:3",
             "preference_value": {"kind": "reminder", "time": None, "text": "Ιδιωτική"}},
        ]
        self.assertEqual(
            [(day, note["shared"], note["owner"]) for day, note in notes.load_week(client, "Admin", start)],
            [(start, True, "EXOU"), (date(2027, 1, 2), False, "Admin")],
        )
        query.in_.assert_called_once_with("username", ["Admin", notes.SHARED_OWNER])
        query.in_.return_value.gte.assert_called_once_with("preference_key", "gantt_note:2026-12-28:")
        week.lt.assert_called_once_with("preference_key", "gantt_note:2027-01-04:")

    def test_shared_visibility_is_applied_only_to_reminders(self):
        client = Mock()
        day = date(2026, 12, 7)
        with patch("utils.touch_app_sync_state") as publish:
            notes.save_note(client, "Admin", day, "reminder", None, "Μήνυμα", "1", shared=True)
            notes.save_note(client, "Admin", day, "reminder", None, "Ιδιωτική", "2")
            notes.save_note(client, "Admin", day, "appointment", time(10), "Ραντεβού", "3",
                            employee=("emp1", "Εργαζόμενος Α"), shared=True)
        publish.assert_called_once()
        payloads = [call.args[0] for call in client.table.return_value.upsert.call_args_list]
        self.assertEqual([row["username"] for row in payloads], [notes.SHARED_OWNER, "Admin", "Admin"])
        self.assertEqual(payloads[0]["preference_value"]["created_by"], "Admin")
        self.assertEqual(payloads[2]["preference_value"]["employee_id"], "emp1")

    def test_edit_moves_one_owned_row_and_checks_its_revision(self):
        client = Mock()
        table = client.table.return_value
        entered = {
            "kind": "reminder", "shared": True, "owner": "Admin",
            "record_id": "p1", "record_key": "gantt_note:2026-12-07:1",
            "revision": "2026-12-01T10:00:00+00:00",
        }
        with self.assertRaisesRegex(ValueError, "Μόνο ο δημιουργός"):
            notes.update_note(client, "EXOU", entered, date(2026, 12, 14), None, "Περιεχόμενο")
        table.update.assert_not_called()

        query = table.update.return_value
        query.eq.return_value = query
        query.execute.return_value.data = [{"id": "p1"}]
        with patch("utils.touch_app_sync_state") as publish:
            notes.update_note(client, "Admin", entered, date(2026, 12, 14), time(9, 15), "Νέο κείμενο")
        publish.assert_called_once()
        payload = table.update.call_args.args[0]
        self.assertEqual(
            {name: payload[name] for name in ("username", "preference_key", "preference_value")},
            {"username": "Admin", "preference_key": "gantt_note:2026-12-14:1",
             "preference_value": {"kind": "reminder", "time": "09:15", "text": "Νέο κείμενο"}},
        )
        self.assertEqual([call.args for call in query.eq.call_args_list], [
            ("id", "p1"), ("username", notes.SHARED_OWNER), ("preference_key", entered["record_key"]),
            ("updated_at", entered["revision"]), ("preference_value->>created_by", "Admin"),
        ])
        table.upsert.assert_not_called()
        query.execute.return_value.data = []
        with self.assertRaises(notes.NoteChanged):
            notes.update_note(client, "Admin", entered, date(2026, 12, 14), None, "Περιεχόμενο")

    def test_saved_note_opens_prefilled_and_can_be_moved_to_another_week(self):
        def app():
            from datetime import date
            from unittest.mock import Mock

            import streamlit as st
            import gantt_notes

            st.session_state["current_user"] = "Admin"
            st.session_state["authenticated"] = True
            day = date(2026, 12, 7)
            gantt_notes.render(Mock(), day, day, "gantt", editable=True)

        monday = date(2026, 12, 7)
        original = {
            "kind": "reminder", "time": "10:15", "text": "Παλιά σημείωση", "shared": True, "owner": "Admin",
            "record_id": "p1", "record_key": "gantt_note:2026-12-07:1", "revision": "2026-12-01T10:00:00+00:00",
        }
        other = dict(original, owner="EXOU", record_id="p2", text="Υπενθύμιση άλλου χρήστη")
        with patch.object(notes, "load_week", side_effect=[[(monday, original), (monday, other)], [(monday, other)]]), \
                patch.object(notes, "update_note") as update:
            page = AppTest.from_function(app).run()
            self.assertEqual(page.selectbox[0].options, ["07/12 · Υπενθύμιση · 10:15 — Παλιά σημείωση"])
            page.selectbox[0].set_value("p1").run()
            self.assertEqual(page.date_input[-1].value, monday)
            self.assertEqual(page.radio[-1].value, "shared")
            self.assertEqual(page.time_input[-1].value, time(10, 15))
            self.assertEqual(page.text_area[-1].value, "Παλιά σημείωση")

            new_day = date(2026, 12, 14)
            page.date_input[-1].set_value(new_day)
            page.text_area[-1].set_value("Νέα σημείωση")
            page.radio[-1].set_value("private")
            page.button[-1].click().run()
            self.assertFalse(page.exception)
            self.assertEqual(update.call_args.args[1:], ("Admin", original, new_day, time(10, 15), "Νέα σημείωση"))
            self.assertFalse(update.call_args.kwargs["shared"])
            self.assertIn("Οι αλλαγές αποθηκεύτηκαν για τις 14/12/2026.", [item.value for item in page.success])
            self.assertFalse(page.selectbox)

    def test_form_validates_appointment_and_renders_html(self):
        def app():
            from datetime import date
            from unittest.mock import Mock

            import streamlit as st
            import gantt_notes

            st.session_state["current_user"] = "Admin"
            st.session_state["authenticated"] = True
            st.session_state["employees"] = [{"id": "emp1", "name": "Εργαζόμενος Α"},
                                             {"id": "emp2", "name": "Εργαζόμενος Β", "status": "Ανενεργός"}]
            day = date(2026, 12, 7)
            client = Mock()
            gantt_notes.render(client, day, day, "gantt", editable=True)
            if chart_html := gantt_notes.chart_notes(client, day).get(day):
                st.html(chart_html)

        scheduled = [(date(2026, 12, 7), {"kind": "appointment", "time": "10:15", "text": "Επίσκεψη <Α>",
                                       "employee_id": "emp1", "employee_name": "Εργαζόμενος Α"})]
        with patch.object(notes, "load_week", side_effect=[[], scheduled, scheduled]) as load, \
                patch.object(notes, "save_note", wraps=notes.save_note) as save:
            page = AppTest.from_function(app).run()
            self.assertEqual(page.radio[1].value, "private")
            page.radio[0].set_value("appointment").run()
            self.assertEqual(len(page.radio), 1)
            self.assertEqual(page.selectbox[0].options, ["Εργαζόμενος Α"])
            page.text_area[0].set_value("Επίσκεψη <Α>")
            page.button[0].click().run()
            self.assertFalse(page.exception)
            self.assertIn("Διάλεξε ώρα για το ραντεβού.", [item.value for item in page.error])
            save.call_args.args[0].table.assert_not_called()

            page.time_input[0].set_value(time(10, 15))
            page.button[0].click().run()
            self.assertIn("Διάλεξε άτομο για το ραντεβού.", [item.value for item in page.error])
            save.call_args.args[0].table.assert_not_called()

            page.selectbox[0].set_value("emp1")
            page.button[0].click().run()
            self.assertFalse(page.exception)
            self.assertEqual(page.text_area[0].value, "")
            cards = next(item.proto.body for item in page.get("html") if "gantt-note-card gantt-note-appointment" in item.proto.body)
            self.assertIn("10:15", cards)
            self.assertIn("Με Εργαζόμενος Α", cards)
            self.assertIn("Επίσκεψη &lt;Α&gt;", cards)
            day_notes = next(item.proto.body for item in page.get("html") if item.proto.body.startswith("<aside"))
            self.assertIn("<time datetime='2026-12-07T10:15'>10:15</time>", day_notes)
            self.assertIn("Με Εργαζόμενος Α", day_notes)
            self.assertIn("Επίσκεψη &lt;Α&gt;", day_notes)
            self.assertEqual(load.call_count, 2)
            args = save.call_args.args
            args[0].table.return_value.upsert.assert_called_once_with(
                {"username": "Admin", "preference_key": f"gantt_note:2026-12-07:{args[-1]}",
                 "preference_value": {"kind": "appointment", "time": "10:15", "text": "Επίσκεψη <Α>",
                                      "employee_id": "emp1", "employee_name": "Εργαζόμενος Α"}},
                on_conflict="username,preference_key",
            )

            other_week = date(2027, 2, 11)
            page.date_input[0].set_value(other_week)
            page.selectbox[0].set_value("emp1")
            page.text_area[0].set_value("Επόμενο ραντεβού")
            page.button[0].click().run()
            self.assertFalse(page.exception)
            self.assertEqual(save.call_args.args[2], other_week)
            self.assertIn("Η σημείωση αποθηκεύτηκε για τις 11/02/2027.", [item.value for item in page.success])
            self.assertEqual(load.call_args.args[2], date(2026, 12, 7))

            from gantt_export import render_gantt_html_export

            with patch("gantt_export.st.download_button") as download:
                render_gantt_html_export(f"<div>{day_notes}<p>Βάρδια Δευτέρας</p></div>", date(2026, 12, 7))
            generate = download.call_args.kwargs["data"]
            self.assertTrue(callable(generate))
            exported = generate().decode("utf-8")
            self.assertNotIn("Επίσκεψη", exported)
            self.assertIn("Βάρδια Δευτέρας", exported)
