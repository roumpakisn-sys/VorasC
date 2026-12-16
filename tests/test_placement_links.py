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
        self.assertIn("data-gantt-linked='repeat'", gantt_linked_visits.menu_options(active))
        self.assertNotIn("data-gantt-linked='transfer'", gantt_linked_visits.menu_options(active))
        self.assertIn("data-gantt-linked='transfer'", gantt_linked_visits.menu_options(self.group))
        html = gantt_linked_visits.LINK + gantt_linked_visits.menu_options(self.group)
        self.assertEqual(gantt_linked_visits.without_menu(html), "")
