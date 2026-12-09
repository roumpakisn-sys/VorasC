from copy import deepcopy
from datetime import date
import unittest
from unittest.mock import Mock
from uuid import UUID

from assignment_audit import activity_summary, bar_activity_lines, fetch_bar_activity, format_assignment_changes, format_bar_activity
from audit_display import grouped_bar_activity, readable_assignment_activity
from gantt_history import _entries_html
from placement_details import combine_notes as with_details
from placement_roles import combine_notes as with_roles


class AssignmentAuditTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(id='a', employeeId='e', projectId='p', date='2026-11-17',
                        startTime='09:00', endTime='12:00', notes='παλιά σημείωση')
        self.employees = [{'id': 'e', 'name': 'Μαρία'}, {'id': 'e2', 'name': 'Ελένη'}]
        self.projects = [{'id': 'p', 'name': 'Γυμναστήριο'}]

    def render(self, before, after):
        return format_assignment_changes(before, after, self.employees, self.projects)

    def test_worker_time_and_note_changes_have_old_and_new_values(self):
        old = deepcopy(self.row)
        result = self.render([self.row], [{**self.row, 'employeeId': 'e2',
                            'endTime': '13:00', 'notes': 'νέα σημείωση'}])
        for expected in ('Γυμναστήριο', '17/11/2026', 'Εργαζόμενος: Μαρία → Ελένη',
                         'Λήξη: 12:00 → 13:00', 'Παρατηρήσεις: παλιά σημείωση → νέα σημείωση'):
            self.assertIn(expected, result)
        self.assertEqual(self.row, old)

    def test_contacts_and_details_are_individual_fields_including_clearing(self):
        notes = with_details(with_roles('παλιά σημείωση', {'supervisor': 'Νίκος'}),
                             {'address': 'Εγνατία 10', 'contact_phone': '02310'})
        result = self.render([{**self.row, 'notes': notes}], [self.row])
        for expected in ('Επόπτης: Νίκος → (κενό)', 'Διεύθυνση: Εγνατία 10 → (κενό)',
                         'Τηλ. υπευθύνου: 02310 → (κενό)'):
            self.assertIn(expected, result)
        self.assertNotIn('Παρατηρήσεις:', result)

    def test_added_and_removed_assignments_are_explicit(self):
        result = self.render([self.row], [{**self.row, 'id': 'b', 'employeeId': ''}])
        self.assertIn('Προσθήκη: Γυμναστήριο — Χωρίς προσωπικό', result)
        self.assertIn('Αφαίρεση: Γυμναστήριο — Μαρία', result)

    def test_database_normalization_and_timestamps_are_not_edits(self):
        result = self.render([self.row], [{**self.row, 'date': date(2026, 11, 17),
                            'startTime': '09:00:00', 'updated_at': '2026-11-17T10:00:00Z'}])
        self.assertEqual(result, 'Χωρίς αλλαγές στα στοιχεία των βαρδιών')

    def test_large_batch_does_not_omit_last_employee(self):
        workers = [{'id': str(i), 'name': f'Εργαζόμενος {i}'} for i in range(80)]
        rows = [{**self.row, 'id': str(i), 'employeeId': str(i)} for i in range(80)]
        result = format_assignment_changes([], rows, workers, self.projects)
        self.assertGreater(len(result), 2000)
        self.assertIn('Εργαζόμενος 79', result)
        self.assertEqual(result.count('Προσθήκη:'), 80)


    def test_bar_history_includes_removed_worker_and_excludes_another_bar_in_same_save(self):
        coworker = {**self.row, "id": "removed", "employeeId": "e2"}
        separate = {**self.row, "id": "other", "notes": with_details("", {"address": "Άλλος χώρος"})}
        before = [self.row, coworker, separate]
        after = [{**self.row, "endTime": "13:00"}, {**separate, "startTime": "09:30"}]
        activity = format_bar_activity(before, after, self.employees, self.projects)
        selected = "\n".join(bar_activity_lines(activity, ["a"]))
        self.assertIn("Λήξη: 12:00 → 13:00", selected)
        self.assertIn("Αφαίρεση: Γυμναστήριο — Ελένη", selected)
        self.assertNotIn("09:30", selected)
        other, = bar_activity_lines(activity, ["other"])
        self.assertIn("Έναρξη: 09:00 → 09:30", other)
        self.assertEqual(activity_summary(activity), self.render(before, after))

    def test_load_matches_uuid_references_and_keeps_older_unlinked_logs_out(self):
        key = str(UUID(int=1))
        row = {**self.row, "id": key}
        client = Mock()
        query = client.table.return_value.select.return_value.eq.return_value.eq.return_value
        query.or_.return_value.order.return_value.limit.return_value.execute.return_value.data = [
            {"id": "old", "timestamp": "2026-11-18", "details": "Παλιότερο κείμενο"},
            {"id": "new", "timestamp": "2026-11-19", "details": format_bar_activity([], [row])},
        ]
        entry, = fetch_bar_activity(client, [key, "bad value"])
        self.assertEqual(entry["id"], "new")
        self.assertTrue(entry["changes"][0].startswith("Προσθήκη:"))
        query.or_.assert_called_once_with(f"details.like.*|{key}|*")


class AuditDisplayTests(unittest.TestCase):
    def test_bar_history_groups_shared_fields_and_keeps_distinct_edits(self):
        prefix = "Αλλαγή: Έργο — "
        when = " (26/11/2026, 10:30–14:00); "
        lines = [
            f"{prefix}Άννα{when}Λήξη: 14:00 → 15:00; Παρατηρήσεις: παλιά → νέα",
            f"{prefix}Μαρία{when}Λήξη: 14:00 → 15:00",
            f"{prefix}Ελένη{when}Λήξη: 14:00 → 16:00",
            f"{prefix}Νίκος (26/11/2026, 08:00–14:00); Λήξη: 14:00 → 15:00",
        ]
        self.assertEqual(list(grouped_bar_activity(lines)), [
            ("Έργο · 26/11/2026 · 10:30–14:00", [
                ("Λήξη από «14:00» σε «15:00».", ["Άννα", "Μαρία"]),
                ("Παρατηρήσεις από «παλιά» σε «νέα».", ["Άννα"]),
                ("Λήξη από «14:00» σε «16:00».", ["Ελένη"]),
            ]),
            ("Έργο · 26/11/2026 · 08:00–14:00", [
                ("Λήξη από «14:00» σε «15:00».", ["Νίκος"]),
            ]),
        ])

    def test_bar_history_lists_added_and_removed_staff_with_their_details(self):
        when = " (26/11/2026, 10:30–14:00)"
        lines = [
            f"Προσθήκη: Έργο — Άννα{when}; Παρατηρήσεις: ίδια",
            f"Προσθήκη: Έργο — Μαρία{when}; Παρατηρήσεις: ίδια",
            f"Αφαίρεση: Έργο — Ελένη{when}",
            f"Αλλαγή: Έργο — Νίκος{when}; Εργαζόμενος: Νίκος → Κώστας",
        ]
        self.assertEqual(list(grouped_bar_activity(lines)), [
            ("Έργο · 26/11/2026 · 10:30–14:00 · Προσθήκη", [
                ("Προσωπικό", ["Άννα", "Μαρία"]),
                ("Παρατηρήσεις · «ίδια».", ["Άννα", "Μαρία"]),
            ]),
            ("Έργο · 26/11/2026 · 10:30–14:00 · Αφαίρεση", [
                ("Προσωπικό", ["Ελένη"]),
            ]),
            ("Έργο · 26/11/2026 · 10:30–14:00", [
                ("Αντικατάσταση «Νίκος» με «Κώστας».", []),
            ]),
        ])

    def test_bar_history_html_keeps_saves_separate_and_escapes_text(self):
        entry = {
            "timestamp": "2026-11-26T08:30:00+00:00",
            "username": "<Admin>",
            "changes": [
                "Αλλαγή: A & B — <Άννα> (26/11/2026, 10:30–14:00); Παρατηρήσεις: παλιά → <νέα>",
                "Ειδική καταχώριση: <κείμενο>",
            ],
        }
        rendered = _entries_html([entry, entry])
        self.assertEqual(rendered.count("<details><summary>"), 2)
        self.assertEqual(rendered.count("Παρατηρήσεις από"), 2)
        for expected in ("&lt;Admin&gt;", "A &amp; B", "&lt;Άννα&gt;", "&lt;νέα&gt;", "&lt;κείμενο&gt;"):
            self.assertIn(expected, rendered)
        self.assertNotIn("<Admin>", rendered)

    def test_existing_reactivation_is_readable_as_status_then_staff_then_old_reason(self):
        old = (
            "Αλλαγή: CITY GATE ΥΑΛΟΠΙΝΑΚΕΣ — Χωρίς προσωπικό (26/11/2026, 10:30–14:00); "
            "Εργαζόμενος: Χωρίς προσωπικό → GOLEMI SABRIJE; Ακύρωση: Ναι → Όχι; "
            "Αιτία ακύρωσης: ακυρωση απο πελατη / θα μας ειδοποιησει εκ νεου → (κενό)"
        )
        heading = "CITY GATE ΥΑΛΟΠΙΝΑΚΕΣ · 26/11/2026 · 10:30–14:00"
        changes = [
            "Η βάρδια ενεργοποιήθηκε ξανά.",
            "Ανάθεση σε GOLEMI SABRIJE.",
            "Προηγούμενη αιτία ακύρωσης «ακυρωση απο πελατη / θα μας ειδοποιησει εκ νεου».",
        ]
        self.assertEqual(readable_assignment_activity(old, multiline=True), "\n".join(
            [heading, *(f"• {change}" for change in changes)]
        ))
        self.assertEqual(readable_assignment_activity(old), f"{heading} — {' '.join(changes)}")

    def test_readable_summary_preserves_content_of_separate_bars_in_stored_history(self):
        row = dict(id="a", projectId="p", employeeId="e", date="2026-11-26", startTime="10:30",
                   endTime="14:00", notes="πρώτα τζάμια; μετά πάτωμα | Αλλαγή: σε οδηγίες")
        old = [row, {**row, "id": "other", "startTime": "08:00", "endTime": "09:00"}]
        new = [{**old[0], "notes": "νέα οδηγία"}, {**old[1], "endTime": "09:30"}]
        stored = format_bar_activity(old, new, [{"id": "e", "name": "Άννα"}], [{"id": "p", "name": "Έργο"}])
        summary = readable_assignment_activity(stored)
        self.assertEqual(readable_assignment_activity(activity_summary(stored)), summary)
        self.assertIn("Παρατηρήσεις από «πρώτα τζάμια; μετά πάτωμα | Αλλαγή: σε οδηγίες» σε «νέα οδηγία».", summary)
        self.assertIn("Λήξη από «09:00» σε «09:30».", summary)
        selected, = bar_activity_lines(stored, ["a"])
        self.assertNotIn("09:30", readable_assignment_activity(selected, multiline=True))

    def test_older_unstructured_logs_are_shown_as_recorded(self):
        raw = "Δημιουργήθηκαν 12 βάρδιες"
        self.assertEqual(readable_assignment_activity(raw), raw)
