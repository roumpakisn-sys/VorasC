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

    def test_text_prefill_requires_normal_save_and_preserves_validated_values(self):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
        app.session_state["fixture_headless"] = True
        app.session_state["fixture_show_add"] = True
        app.run()
        app.text_area(key="qa_text_0").set_value("Εργαζόμενος Α στο άγνωστο έργο την Παρασκευή πρωί")
        self.button(app, "Συμπλήρωση πεδίων").click().run()
        self.assertFalse(app.exception)
        self.assertIsNone(app.selectbox(key="qa_proj_1").value)
        self.assertIsNone(app.time_input(key="qa_start_1").value)
        self.button(app, "✅ Καταχώρηση").click().run()
        self.assertTrue(app.error)
        self.assertEqual(app.session_state.save_calls, [])

        app.text_area(key="qa_text_1").set_value(
            "Εργαζόμενος Α στο Δοκιμαστικό έργο 20/11/2026, 07:10-11:00. "
            "Διεύθυνση: Τσιμισκή 12. Επόπτρια Ελένη. Μεταφορά Κώστας. Ώρα προσέλευσης: 06:50."
        )
        self.button(app, "Συμπλήρωση πεδίων").click().run()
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

    def test_grid_click_prefills_the_regular_form_and_waits_for_save(self):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/gantt_forms_app.py"))
        app.session_state["fixture_headless"] = True
        app.session_state["fixture_show_add"] = True
        app.run()
        app.session_state["fixture_grid_event"] = "gantt_grid_shift:2026-11-19:725:first"
        app.run()
        self.assertFalse(app.exception)
        date_input = app.date_input(key="qa_date_0")
        time_input = app.time_input(key="qa_start_0")
        self.assertEqual(date_input.value, date(2026, 11, 19))
        self.assertEqual(time_input.value, time(12, 5))
        self.assertTrue(date_input.proto.set_value and time_input.proto.set_value)
        self.assertEqual(app.session_state.save_calls, [])
        self.button(app, "✅ Καταχώρηση").click().run()
        self.assertFalse(app.exception)
        saved, = app.session_state.save_calls[0]["new"]
        self.assertEqual((saved["date"], saved["startTime"]), (date(2026, 11, 19), "12:05"))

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
