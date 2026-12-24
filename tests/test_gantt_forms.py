"""Inline Gantt editing stays functional after removing the optional drawer."""
from datetime import date, time
from pathlib import Path
import unittest

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class InlineFormTests(unittest.TestCase):
    def app(self, view="desktop"):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
        app.session_state["fixture_headless"] = True
        # Stale session preferences from the removed feature must not revive it.
        app.session_state["gantt_side_editor_enabled"] = True
        app.run()
        if view == "mobile":
            next(s for s in app.selectbox if s.label == "Έκδοση").set_value(view).run()
        key = "edit_bar_select_widget" if view == "desktop" else "mobile_edit_select_widget"
        app.selectbox(key=key).set_value("bar-a").run()
        self.assertFalse(app.exception)
        return app, key

    def button(self, app, label):
        return next(b for b in app.button if b.label == label)

    def test_manual_placement_requires_a_date_and_opens_the_saved_bar(self):
        for view in ("desktop", "mobile"):
            with self.subTest(view=view):
                app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
                app.session_state["fixture_headless"] = True
                app.session_state["fixture_show_add"] = True
                app.run()
                if view == "mobile":
                    next(s for s in app.selectbox if s.label == "Έκδοση").set_value(view).run()

                date_key = "qa_date_0" if view == "desktop" else "mqa_date_0"
                submit = "✅ Καταχώρηση" if view == "desktop" else "Καταχώρηση"
                self.assertIsNone(app.date_input(key=date_key).value)
                self.button(app, submit).click().run()
                self.assertFalse(app.exception)
                self.assertIn("Επίλεξε την πρώτη ημερομηνία", app.error[0].value)
                self.assertEqual(app.session_state.save_calls, [])
                self.assertFalse(any(b.label == "Άνοιγμα μπάρας" for b in app.button))

                day = date(2026, 12, 4)
                app.date_input(key=date_key).set_value(day)
                self.button(app, submit).click().run()
                self.assertFalse(app.exception)
                saved, = app.session_state.save_calls[0]["new"]
                self.assertEqual(saved["date"], day)
                self.assertIn(
                    "Το Δοκιμαστικό έργο καταχωρήθηκε την Παρασκευή 04/12/2026.",
                    [item.value for item in app.success],
                )
                self.button(app, "Άνοιγμα μπάρας").click().run()
                self.assertFalse(app.exception)
                target = "gantt_search_target" if view == "desktop" else "mobile_search_target"
                self.assertEqual(app.session_state[target], (day, saved["id"]))

    def test_manual_placement_has_no_text_entry_and_preserves_existing_drafts(self):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
        app.session_state["fixture_headless"] = True
        app.session_state["fixture_show_add"] = True
        app.run()
        self.assertFalse(any(e.label == "Συμπλήρωση από κείμενο" for e in app.expander))
        self.assertFalse(any(b.label == "Συμπλήρωση πεδίων" for b in app.button))
        self.assertFalse(any((a.key or "").startswith("qa_text_") for a in app.text_area))
        self.button(app, "📥 Επικόλληση όλων των στοιχείων")
        app.session_state["qa_rc"] = 1
        app.session_state["qa_form_prefill"] = dict(from_text=True, warnings=["Επίλεξε το έργο στη φόρμα."])
        app.run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.selectbox(key="qa_proj_1").value)
        self.assertIsNone(app.time_input(key="qa_start_1").value)
        self.button(app, "✅ Καταχώρηση").click().run()
        self.assertTrue(app.error)
        self.assertEqual(app.session_state.save_calls, [])

        app.session_state["qa_rc"] = 2
        app.session_state["qa_form_prefill"] = dict(
            from_text=True, warnings=[], first_date=date(2026, 11, 20), employee_ids=["e1"],
            project_id="p1", start_time="07:10", end_time="11:00", use_arrival=True, arrival_time="06:50",
            project_details={"address": "Τσιμισκή 12"},
            support_roles={"supervisor": "Ελένη", "transfer_driver": "Κώστας"},
        )
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.save_calls, [])
        self.assertEqual(app.date_input(key="qa_date_2").value, date(2026, 11, 20))
        self.assertEqual(app.multiselect(key="qa_emps_2").value, ["e1"])
        self.assertEqual(app.time_input(key="qa_start_2").value, time(7, 10))
        self.assertEqual(app.text_input(key="qa_details_2_address").value, "Τσιμισκή 12")
        self.assertEqual(app.selectbox(key="qa_roles_2_supervisor").value, "Ελένη")
        self.assertEqual(app.selectbox(key="qa_roles_2_transfer_driver").value, "Κώστας")
        self.assertTrue(app.checkbox(key="chk_arr_2").value)
        self.assertEqual(app.time_input(key="qa_arrival_2").value, time(6, 50))
        app.time_input(key="qa_end_2").set_value(time(12))
        self.button(app, "✅ Καταχώρηση").click().run()
        self.assertFalse(app.exception)
        call, = app.session_state.save_calls
        saved, = call["new"]
        self.assertEqual(saved["employeeId"], "e1")
        self.assertEqual(saved["arrivalTime"], "06:50")
        self.assertEqual(saved["endTime"], "12:00")

    def test_project_defaults_follow_project_and_only_select_available_crew(self):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
        app.session_state["fixture_headless"] = True
        app.session_state["fixture_show_add"] = True
        app.session_state["projects"] = [
            {"id": "p1", "name": "Δοκιμαστικό έργο"},
            {"id": "p2", "name": "Έργο με προεπιλογές", "placement_defaults": {
                "address": "Οδός Δοκιμής 12", "contact": "Ελένη", "contact_phone": "6900000000",
                "access": "Πίσω είσοδος", "employee_ids": ["e1", "e2", "e3"],
                "start_time": "08:00", "end_time": "11:00", "color": "Πράσινο",
            }},
        ]
        app.run()
        app.selectbox(key="qa_proj_0").set_value("p2").run()
        self.assertFalse(app.exception)
        suffix = "0_project_1"
        self.assertEqual(app.text_input(key=f"qa_details_{suffix}_address").value, "Οδός Δοκιμής 12")
        self.assertEqual(app.text_input(key=f"qa_details_{suffix}_contact_phone").value, "6900000000")
        self.assertIn("Ελένη", app.text_input(key=f"qa_notes_{suffix}").value)
        self.assertIn("Πίσω είσοδος", app.text_input(key=f"qa_notes_{suffix}").value)
        self.assertEqual(app.selectbox(key=f"qa_color_{suffix}").value, "Πράσινο")
        self.assertEqual(app.time_input(key=f"qa_start_{suffix}").value, time(8))
        self.assertEqual(app.time_input(key=f"qa_end_{suffix}").value, time(11))
        self.assertEqual(app.multiselect(key=f"qa_emps_{suffix}").value, [])
        app.date_input(key="qa_date_0").set_value(date(2026, 11, 16)).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.multiselect(key=f"qa_emps_{suffix}").value, ["e3"])
        self.assertEqual(app.session_state.save_calls, [])
        app.time_input(key=f"qa_start_{suffix}").set_value(time(12))
        app.time_input(key=f"qa_end_{suffix}").set_value(time(13)).run()
        self.assertEqual(app.multiselect(key=f"qa_emps_{suffix}").value, ["e1", "e2", "e3"])
        app.multiselect(key=f"qa_emps_{suffix}").set_value(["e2"]).run()
        app.time_input(key=f"qa_end_{suffix}").set_value(time(13, 30)).run()
        self.assertEqual(app.multiselect(key=f"qa_emps_{suffix}").value, ["e2"])
        app.selectbox(key="qa_proj_0").set_value("p1").run()
        self.assertEqual(app.text_input(key="qa_details_0_project_2_address").value, "")
        self.assertEqual(app.date_input(key="qa_date_0").value, date(2026, 11, 16))
        self.assertEqual(app.session_state.save_calls, [])

    def test_inline_save_keeps_both_workers_and_optional_contacts(self):
        for view in ("desktop", "mobile"):
            with self.subTest(view=view):
                app, _ = self.app(view)
                self.assertEqual(len(app.toggle), 0)
                self.assertFalse(any("Κλείσιμο" in b.label or "Προεπισκόπηση" in b.label for b in app.button))
                self.assertTrue(any(t.label == "Οδηγός μεταφοράς" for t in app.selectbox))
                self.assertTrue(any(t.label == "Επόπτης" for t in app.selectbox))
                app.time_input[-1].set_value(time(13))
                self.button(app, "💾 Αποθήκευση").click().run()
                self.assertFalse(app.exception)
                call, = app.session_state.save_calls
                self.assertTrue(call["keep_worker_ids"])
                self.assertEqual({r["employeeId"] for r in call["new"]}, {"e1", "e2"})
                self.assertTrue(all(r["endTime"] == "13:00" for r in call["new"]))

    def test_time_only_preserves_distinct_worker_notes_links_and_fields(self):
        app, _ = self.app()
        rows = [dict(a, notes="Στοιχεία " + a["id"], recurring_id="series-" + a["id"],
                     visit_link={"task_id": "t-" + a["id"]}, arrivalTime="08:30")
                for a in app.session_state["assignments"]]
        app.session_state["assignments"] = rows
        app.time_input[-1].set_value(time(13, 30))
        self.button(app, "💾 Αποθήκευση").click().run()
        self.assertFalse(app.exception)
        call, = app.session_state.save_calls
        self.assertEqual(call["new"], [dict(a, endTime="13:30") for a in call["old"]])
        self.assertTrue(app.session_state["gantt_search_pending"])
        self.assertEqual(app.session_state["gantt_search_target"], (rows[0]["date"], rows[0]["id"]))

    def test_invalid_time_and_failed_save_keep_originals(self):
        for view in ("desktop", "mobile"):
            with self.subTest(view=view):
                app, _ = self.app(view)
                app.time_input[-1].set_value(time(8))
                self.button(app, "💾 Αποθήκευση").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state.save_calls, [])
                self.assertTrue(app.error)
                app.checkbox(key="fail_save").set_value(True).run()
                app.time_input[-1].set_value(time(13))
                self.button(app, "💾 Αποθήκευση").click().run()
                self.assertFalse(app.exception)
                self.assertEqual(app.time_input[-1].value, time(13))
                self.assertTrue(app.error)
                self.assertEqual(len(app.session_state.assignments), 4)

    def test_dropdown_can_change_and_clear_the_selected_bar(self):
        for view in ("desktop", "mobile"):
            with self.subTest(view=view):
                app, key = self.app(view)
                app.selectbox(key=key).set_value("bar-b").run()
                self.assertFalse(app.exception)
                self.assertEqual(app.time_input[-2].value, time(14))
                self.assertEqual(app.time_input[-1].value, time(16))
                app.selectbox(key=key).set_value("").run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state.save_calls, [])
                self.assertFalse(any(b.label == "💾 Αποθήκευση" for b in app.button))
