from datetime import date
import unittest

from assignment_policy import validate_changes
from gantt_bar_identity import bar_fields
import gantt_linked_visits
import periodic_visits
import placement_links


DAY = date(2026, 12, 16)
NEXT_DAY = date(2026, 12, 19)
PROJECT = {"name": "Καθαρισμός", "color": "#eeeeee"}


class LinkedVisitsTests(unittest.TestCase):
    def setUp(self):
        periodic = {"task_id": "task", "visit_id": "occurrence", "name": "Υαλοπίνακες"}
        self.original = {
            "id": "source", "employeeId": "worker", "projectId": "site", "date": DAY,
            "startTime": "09:00", "endTime": "11:00", "arrivalTime": "",
            "notes": periodic_visits.combine_notes("Έργο", periodic),
            "is_cancelled": True, "cancel_reason": "Κλειστό κατάστημα", "recurring_id": "series",
        }
        self.group = self.bar(self.original)

    def bar(self, row):
        return {**bar_fields(row, row["date"], PROJECT), "AssignmentIds": [row["id"]]}

    def plan(self, rows, group, kind, day):
        return placement_links.plan(rows, group, kind, day, "09:00", "11:00", "",
                                    ["worker"], "Εξωτερικά", "office")

    def test_move_preserves_original_and_periodic_occurrence(self):
        before = placement_links.rows_for_group(self.group, [self.original])
        (source, child), selected_id = self.plan(before, self.group, "transfer", NEXT_DAY)

        self.assertEqual({k: source[k] for k in self.original}, self.original)
        self.assertEqual(child["id"], selected_id)
        self.assertEqual(child["date"], NEXT_DAY)
        self.assertFalse(child["is_cancelled"])
        self.assertIsNone(child["recurring_id"])
        self.assertEqual(child["visit_link"]["parent"], source["visit_link"]["id"])
        self.assertEqual(child["visit_link"]["origin"]["cancel_reason"], self.original["cancel_reason"])
        self.assertEqual(periodic_visits.split_notes(child["notes"])[1],
                         periodic_visits.split_notes(source["notes"])[1])
        self.assertFalse(placement_links.source_available(self.bar(source), "transfer"))
        with self.assertRaisesRegex(ValueError, "άλλαξε|αλλάξει"):
            placement_links.rows_for_group(self.group, [source])

    def test_second_move_and_follow_ups_remain_in_one_history(self):
        (source, child), _ = self.plan([self.original], self.group, "transfer", NEXT_DAY)
        cancelled = {**child, "is_cancelled": True, "cancel_reason": "Βροχή"}
        (replacement, later), _ = self.plan(
            [cancelled], self.bar(cancelled), "transfer", date(2026, 12, 23),
        )
        (current, supplement), _ = self.plan([later], self.bar(later), "supplement", later["date"])
        rows = [source, replacement, current, supplement]

        self.assertEqual(len(placement_links.related_visits(rows, source["visit_link"]["chain"])), 4)
        self.assertEqual(replacement["cancel_reason"], "Βροχή")
        self.assertEqual(supplement["visit_link"]["parent"], current["visit_link"]["id"])
        self.assertNotEqual(self.bar(current)["Key"], self.bar(supplement)["Key"])
        self.assertIsNone(periodic_visits.split_notes(supplement["notes"])[1])

    def test_same_time_move_rejected_and_destination_has_shared_conflict_check(self):
        with self.assertRaisesRegex(ValueError, "νέα ημερομηνία"):
            self.plan([self.original], self.group, "transfer", DAY)
        after, _ = self.plan([self.original], self.group, "transfer", NEXT_DAY)
        conflicting = {**after[1], "id": "other", "projectId": "other site"}
        ctx = {"assignments": [conflicting], "leaves": [], "rules": [], "employees": [
            {"id": "worker", "name": "Εργαζόμενος"},
        ]}
        self.assertTrue(any("Επικάλυψη" in problem for problem in validate_changes([self.original], after, ctx)))

    def test_actions_are_contextual_and_absent_from_static_export(self):
        active = self.bar({**self.original, "is_cancelled": False, "cancel_reason": ""})
        active_menu = gantt_linked_visits.menu_options(active)
        cancelled_menu = gantt_linked_visits.menu_options(self.group)
        self.assertIn("data-gantt-linked='repeat'", active_menu)
        self.assertIn(
            "Συμπληρωματική εργασία</button>"
            "<button type='button' data-gantt-linked='move'>Μεταφορά εργασίας</button>",
            active_menu,
        )
        self.assertNotIn("data-gantt-linked='transfer'", active_menu)
        self.assertIn("data-gantt-linked='transfer'", cancelled_menu)
        self.assertNotIn("data-gantt-linked='move'", cancelled_menu)
        html = gantt_linked_visits.LINK + active_menu + cancelled_menu
        self.assertEqual(gantt_linked_visits.without_menu(html), "")

    def test_move_keeps_the_same_crew_rows_and_preserves_metadata(self):
        source = {**self.original, "is_cancelled": False, "cancel_reason": "", "arrivalTime": "08:45"}
        other = {**source, "id": "second", "employeeId": "worker-2", "notes": "Άλλες οδηγίες"}
        group = {**self.bar(source), "AssignmentIds": ["source", "second"]}
        before = placement_links.rows_for_group(group, [source, other])
        after = placement_links.plan_move(before, group, NEXT_DAY, "13:00", "15:00", "12:45")

        self.assertEqual(after, [
            dict(row, date=NEXT_DAY, startTime="13:00", endTime="15:00", arrivalTime="12:45")
            for row in before
        ])
        self.assertEqual(before, [dict(source, visit_link=None), dict(other, visit_link=None)])
        with self.assertRaisesRegex(ValueError, "νέα ημερομηνία"):
            placement_links.plan_move(before, group, DAY, "09:00", "11:00", "08:45")
        with self.assertRaisesRegex(ValueError, "λήξης"):
            placement_links.plan_move(before, group, NEXT_DAY, "15:00", "13:00", "")
        with self.assertRaisesRegex(ValueError, "ενεργή"):
            placement_links.plan_move([self.original], self.group, NEXT_DAY, "09:00", "11:00", "")

    def test_move_dialog_saves_once_on_confirmation_and_targets_new_day(self):
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("Streamlit is required for the dialog test")
        source = {**self.original, "is_cancelled": False, "cancel_reason": ""}
        app = AppTest.from_string("""
import streamlit as st
import gantt_linked_visits

def save(before, after):
    st.session_state.save_calls.append((before, after))
    return after

if not st.session_state.save_calls:
    event = gantt_linked_visits.EVENT_PREFIX + "bar_1:move:1"
    gantt_linked_visits.handle_click(event, {"bar_1": "group"},
                                   {"group": st.session_state.group}, enabled=True)
gantt_linked_visits.show_pending(save)
""")
        for key, value in {
            "authenticated": True, "current_user": "test", "assignments": [source],
            "save_calls": [], "group": self.bar(source),
        }.items():
            app.session_state[key] = value
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.save_calls, [])
        self.assertEqual(app.date_input[0].value, DAY)
        # Replay the pending selection for AppTest's full-script run of the dialog widgets.
        app.session_state[gantt_linked_visits.PENDING] = ("test", "move", self.bar(source))
        app.date_input[0].set_value(NEXT_DAY)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        (before, after), = app.session_state.save_calls
        self.assertEqual(after, [dict(before[0], date=NEXT_DAY, arrivalTime="")])
        self.assertEqual(app.session_state[gantt_linked_visits.TARGET], (NEXT_DAY, "source"))
        self.assertEqual(app.success[0].value, "Η εργασία μεταφέρθηκε.")
