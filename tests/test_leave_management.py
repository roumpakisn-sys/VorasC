from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from leave_management import (
    LEAVE_TYPE_NORMAL, LEAVE_TYPE_SICK, existing_leave_overlap, leave_batch, leave_calendar_html, shift_conflicts,
)

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None


class LeaveBatchTests(unittest.TestCase):
    def test_batch_keeps_distinct_ranges_and_finds_only_affected_shifts(self):
        ranges = [(date(2026, 12, 14), date(2026, 12, 16)), (date(2026, 12, 7), date(2026, 12, 7))]
        records = leave_batch(["e1", "e2"], ranges, "e3", LEAVE_TYPE_NORMAL)
        self.assertEqual(len(records), 4)
        self.assertEqual({row["substituteId"] for row in records}, {"e3"})
        self.assertEqual(len({row["id"] for row in records}), 4)
        assignments = [
            {"id": "inside", "employeeId": "e2", "date": date(2026, 12, 16), "startTime": "08:00"},
            {"id": "gap", "employeeId": "e1", "date": date(2026, 12, 10), "startTime": "08:00"},
            {"id": "other", "employeeId": "e3", "date": date(2026, 12, 14), "startTime": "08:00"},
        ]
        self.assertEqual(shift_conflicts(records, assignments), assignments[:1])

    def test_duplicate_days_and_the_same_substitute_are_rejected(self):
        ranges = [(date(2026, 12, 7), date(2026, 12, 8)), (date(2026, 12, 8), date(2026, 12, 10))]
        with self.assertRaisesRegex(ValueError, "διαφορετικές ημέρες"):
            leave_batch(["e1"], ranges, "", LEAVE_TYPE_NORMAL)
        with self.assertRaisesRegex(ValueError, "αντικαταστάτης"):
            leave_batch(["e1", "e2"], ranges[:1], "e2", LEAVE_TYPE_NORMAL)

    def test_existing_leave_is_checked_per_employee_and_includes_boundary_days(self):
        first, last = date(2026, 12, 7), date(2026, 12, 8)
        saved = leave_batch(["e1"], [(first, last)], "", LEAVE_TYPE_NORMAL)
        touching = leave_batch(["e1"], [(last, date(2026, 12, 10))], "", LEAVE_TYPE_SICK)
        self.assertEqual(existing_leave_overlap(touching, saved), ("e1", last, last))
        disjoint = leave_batch(["e1"], [(date(2026, 12, 9), date(2026, 12, 10))], "", LEAVE_TYPE_NORMAL)
        self.assertIsNone(existing_leave_overlap(disjoint, saved))
        self.assertIsNone(existing_leave_overlap([dict(touching[0], employeeId="e2")], saved))

    def test_edit_excludes_its_own_leave_but_checks_other_leaves(self):
        first, last = date(2026, 12, 7), date(2026, 12, 8)
        saved = leave_batch(["e1"], [(first, last), (date(2026, 12, 10), date(2026, 12, 11))],
                            "", LEAVE_TYPE_NORMAL)
        self.assertIsNone(existing_leave_overlap([dict(saved[0], leaveType=LEAVE_TYPE_SICK)], saved))
        self.assertIsNone(existing_leave_overlap([dict(saved[0], endDate=date(2026, 12, 9))], saved))
        self.assertEqual(existing_leave_overlap([dict(saved[0], endDate=date(2026, 12, 10))], saved),
                         ("e1", date(2026, 12, 10), date(2026, 12, 10)))

    def test_calendar_marks_saved_ranges_and_draft_overlap_for_selected_employees(self):
        month = date(2026, 12, 1)
        regular = leave_batch(["e1"], [(date(2026, 11, 30), date(2026, 12, 2))], "", LEAVE_TYPE_NORMAL)
        sick = leave_batch(["e2"], [(date(2026, 12, 2), date(2026, 12, 3))], "", LEAVE_TYPE_SICK)
        unrelated = leave_batch(["e3"], [(date(2026, 12, 4), date(2026, 12, 4))], "", LEAVE_TYPE_NORMAL)
        names = {"e1": "Άννα <e1>", "e2": "Ελένη"}
        draft = [(date(2026, 12, 2), date(2026, 12, 2))]
        html = leave_calendar_html(month, regular + sick + unrelated, names, draft)
        self.assertIn('class="leave-calendar-day regular" datetime="2026-12-01"', html)
        self.assertIn('class="leave-calendar-day overlap regular sick" datetime="2026-12-02"', html)
        self.assertIn('class="leave-calendar-day sick" datetime="2026-12-03"', html)
        self.assertIn('class="leave-calendar-day " datetime="2026-12-04"', html)
        self.assertIn("Άννα &lt;e1&gt;", html)
        self.assertNotIn('datetime="2026-11-30"', html)
        edit = leave_calendar_html(month, regular, names, draft, exclude_id=regular[0]["id"])
        self.assertNotIn('class="leave-calendar-day overlap regular"', edit)

    @unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
    def test_multiple_periods_save_together_after_shift_approval(self):
        def app():
            from datetime import date

            import streamlit as st
            from leave_management import render

            state = st.session_state
            state.authenticated = True
            state.current_user = "Admin"
            state.setdefault("leaves", [])
            state.setdefault("assignments", [{
                "id": "s1", "employeeId": "e2", "date": date(2026, 12, 14),
                "projectId": "p1", "startTime": "08:00", "endTime": "12:00",
            }])
            state.setdefault("insert_batches", [])

            def insert(table, records):
                state.insert_batches.append(records)
                state[table].extend(records)
                return True

            def update(table, record, changes):
                record.update(changes)
                return True

            render(["e1", "e2"], insert, update, lambda _: st.rerun())

        helpers = SimpleNamespace(get_employee_name=lambda eid: f"Όνομα <{eid}>", get_project_name=lambda _: "Έργο")
        with patch.dict("sys.modules", {"utils": helpers}):
            page = AppTest.from_function(app).run()
            page.multiselect[0].set_value(["e1", "e2"])
            page.date_input[0].set_value(date(2026, 12, 7))
            page.date_input[1].set_value(date(2026, 12, 8))
            next(button for button in page.button if button.label == "Προσθήκη εύρους").click().run()
            self.assertEqual(page.date_input[0].value, date(2026, 12, 7))
            page.date_input[2].set_value(date(2026, 12, 14))
            page.date_input[3].set_value(date(2026, 12, 16))
            next(button for button in page.button if button.label == "Καταχώρηση Άδειας").click().run()
            self.assertFalse(page.exception)
            self.assertEqual(page.session_state.insert_batches, [])
            next(button for button in page.button if button.label == "Έγκριση (Αφαίρεση)").click().run()
            self.assertFalse(page.exception)
            batch, = page.session_state.insert_batches
            self.assertEqual(len(batch), 4)
            self.assertEqual(page.session_state.assignments[0]["employeeId"], "")
            self.assertIn("Όνομα &lt;e1&gt;", "".join(element.proto.body for element in page.get("html")))

            saved_leaves = list(page.session_state.leaves)
            page = AppTest.from_function(app)
            page.session_state["leaves"] = saved_leaves
            page.run()
            page.multiselect[0].set_value(["e2"])
            page.date_input[0].set_value(date(2026, 12, 14))
            page.date_input[1].set_value(date(2026, 12, 15))
            page.run()
            markup = "".join(element.proto.body for element in page.get("html"))
            self.assertIn('class="leave-calendar-day overlap regular" datetime="2026-12-14"', markup)
            page.button(key="leave_calendar_month_add_0_next").click().run()
            markup = "".join(element.proto.body for element in page.get("html"))
            self.assertIn('aria-label="Άδειες · Ιανουάριος 2027"', markup)
            self.assertEqual(page.date_input[0].value, date(2026, 12, 14))
            next(button for button in page.button if button.label == "Καταχώρηση Άδειας").click().run()
            self.assertFalse(page.exception)
            self.assertEqual(page.session_state.insert_batches, [])
            self.assertEqual(page.session_state.assignments[0]["employeeId"], "e2")
            self.assertTrue(any("Υπάρχει ήδη άδεια" in error.value for error in page.error))
            self.assertFalse(any(button.label == "Έγκριση (Αφαίρεση)" for button in page.button))
