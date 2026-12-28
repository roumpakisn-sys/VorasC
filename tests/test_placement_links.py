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

    def test_transfer_preserves_already_cancelled_source_and_periodic_occurrence(self):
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
            "<button type='button' data-gantt-linked='transfer'>Μεταφορά εργασίας</button>",
            active_menu,
        )
        self.assertIn("data-gantt-linked='transfer'", cancelled_menu)
        html = gantt_linked_visits.LINK + active_menu + cancelled_menu
        self.assertEqual(gantt_linked_visits.without_menu(html), "")

    def test_transfer_cancels_the_original_in_place_and_links_the_new_crew_rows(self):
        source = {**self.original, "is_cancelled": False, "cancel_reason": "", "arrivalTime": "08:45"}
        other = {**source, "id": "second", "employeeId": "worker-2", "notes": "Άλλες οδηγίες"}
        group = {**self.bar(source), "AssignmentIds": ["source", "second"]}
        before = placement_links.rows_for_group(group, [source, other])
        after, new_id = placement_links.plan(
            before, group, "transfer", NEXT_DAY, "13:00", "15:00", "12:45",
            ["worker", "worker-2"], "Νέο ωράριο", "office", cancel_reason="Αίτημα πελάτη",
        )
        old_first, old_second, new_first, new_second = after
        old_link = old_first["visit_link"]
        new_link = new_first["visit_link"]
        self.assertEqual([old_first, old_second], [
            dict(row, is_cancelled=True, cancel_reason="Αίτημα πελάτη", visit_link=old_link) for row in before
        ])
        self.assertEqual(before, [dict(source, visit_link=None), dict(other, visit_link=None)])
        self.assertEqual(new_id, new_first["id"])
        self.assertEqual(len({row["id"] for row in after}), 4)
        self.assertEqual([row["employeeId"] for row in (new_first, new_second)], ["worker", "worker-2"])
        for row in (new_first, new_second):
            self.assertEqual((row["date"], row["startTime"], row["endTime"]), (NEXT_DAY, "13:00", "15:00"))
            self.assertFalse(row["is_cancelled"])
            self.assertEqual(row["visit_link"], new_link)
        self.assertEqual(new_link["parent"], old_link["id"])
        self.assertEqual(old_link["transfer_to"], new_link["id"])
        self.assertEqual(new_link["origin"]["cancel_reason"], "Αίτημα πελάτη")
        for row in (old_first, new_first):
            self.assertIn("Συνδεδεμένες εργασίες", gantt_linked_visits.menu_options(self.bar(row)))
            self.assertEqual(placement_links.related_visits(after, row["visit_link"]["chain"]),
                             [old_first, new_first])
        self.assertNotIn("data-gantt-linked='transfer'", gantt_linked_visits.menu_options(self.bar(old_first)))

    def test_transfer_dialog_saves_both_bars_once_on_confirmation(self):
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
    event = gantt_linked_visits.EVENT_PREFIX + "bar_1:transfer:1"
    gantt_linked_visits.handle_click(event, {"bar_1": "group"},
                                   {"group": st.session_state.group}, enabled=True)
gantt_linked_visits.show_pending(save)
""")
        for key, value in {
            "authenticated": True, "current_user": "test", "assignments": [source],
            "save_calls": [], "group": self.bar(source),
            "employees": [{"id": "worker", "name": "Δοκιμή"}],
        }.items():
            app.session_state[key] = value
        app.run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state.save_calls, [])
        self.assertEqual(app.date_input[0].value, DAY)
        self.assertIn("Η αρχική μπάρα μένει στο ίδιο σημείο ως ακυρωμένη", app.info[0].value)
        # Replay the pending selection for AppTest's full-script run of the dialog widgets.
        app.session_state[gantt_linked_visits.PENDING] = ("test", "transfer", self.bar(source))
        app.date_input[0].set_value(NEXT_DAY)
        app.button[0].click().run()
        self.assertFalse(app.exception)
        (before, after), = app.session_state.save_calls
        old, new = after
        self.assertEqual(old, dict(before[0], is_cancelled=True, cancel_reason="Μεταφορά εργασίας",
                                   visit_link=old["visit_link"]))
        self.assertEqual(new["date"], NEXT_DAY)
        self.assertEqual(new["employeeId"], old["employeeId"])
        self.assertEqual(new["visit_link"]["parent"], old["visit_link"]["id"])
        self.assertNotEqual(new["id"], old["id"])
        self.assertEqual(app.session_state[gantt_linked_visits.TARGET], (NEXT_DAY, new["id"]))
        self.assertIn("συνδέθηκε με την αρχική ακυρωμένη", app.success[0].value)
