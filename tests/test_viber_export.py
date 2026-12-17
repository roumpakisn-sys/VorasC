"""Export regressions: absent worker's placeholder plus an actual replacement."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from uuid import UUID

import periodic_visits
import placement_roles
import placement_details
import placement_confirmation
import viber_quick_message
from test_regression_smoke import get_source_functions

try:
    from streamlit.testing.v1 import AppTest
except ImportError:
    AppTest = None

ROOT = Path(__file__).resolve().parents[1]


def assignment(ident="empty", employee="", **changes):
    return dict({"id": ident, "employeeId": employee, "projectId": "p1",
                 "date": date(2026, 11, 16), "startTime": "09:00", "endTime": "12:00",
                 "arrivalTime": "", "notes": "", "is_cancelled": False}, **changes)


class ViberGroupingTests(unittest.TestCase):
    def setUp(self):
        self.env = get_source_functions(ROOT / "pages/3_Viber_Export.py",
            ("_project_name", "_employee_name", "_employee_viber_label", "_group_after_project_labels",
             "_format_viber_employees", "_clean_viber_notes", "_format_viber_contacts",
             "_group_viber_assignments"),
            {"re": re, "placement_roles": placement_roles, "placement_details": placement_details,
             "viber_quick_message": viber_quick_message,
             "utils": SimpleNamespace(
                get_project_info=lambda pid: {"name": "Προηγούμενο" if pid == "previous" else "Έργο"},
                get_employee_name=lambda eid: {"e1": "Άννα", "e2": "Ελένη"}.get(eid, "Χωρίς Προσωπικό"))})

    def groups(self, rows, context=None):
        before = deepcopy(rows)
        result = self.env["_group_viber_assignments"](rows, context if context is not None else rows)
        self.assertEqual(rows, before, "Export must not modify stored rows")
        return result

    def test_leave_placeholder_and_replacement_are_one_staffed_entry(self):
        empty = assignment(notes="[Άδεια: Μαρία]")
        replacement = assignment("replacement", "e1", notes="Κλειδιά στη ρεσεψιόν")
        for rows in ([empty, replacement], [replacement, empty]):
            group, = self.groups(rows)
            self.assertEqual(group["employees"], ["Άννα"])
            self.assertEqual(group["notes"], ["Κλειδιά στη ρεσεψιόν"])
            text = self.env["_format_viber_employees"](group["employees"])
            self.assertEqual(text, "*Άννα*")
            self.assertNotIn("Χωρίς Προσωπικό", text)

    def test_pending_shift_is_excluded_from_both_viber_groups_and_overlap_labels(self):
        pending = assignment("pending", "e1", projectId="previous", startTime="08:00", endTime="10:00",
                             notes=placement_confirmation.combine_notes("Εσωτερικά", "2026-11-15"))
        confirmed = assignment("confirmed", "e1")
        group, = self.groups([pending, confirmed])
        self.assertEqual(group["employees"], ["Άννα"])
        self.assertEqual(group["notes"], [])
        self.assertEqual(self.groups([pending]), [])

    def test_periodic_visit_groups_workers_and_keeps_other_visits_separate(self):
        def visit_notes(visit_id):
            return periodic_visits.combine_notes("", {
                "task_id": str(UUID(int=1)),
                "visit_id": str(UUID(int=visit_id)),
                "name": "Περιοδική εργασία",
            })

        groups = self.groups([
            assignment("a", "e1", notes=visit_notes(2)),
            assignment("b", "e2", notes=visit_notes(2)),
            assignment("c", "e1", notes=visit_notes(3)),
            assignment("d", "e2"),
        ])
        self.assertEqual([g["employees"] for g in groups], [["Άννα", "Ελένη"], ["Άννα"], ["Ελένη"]])
        self.assertEqual([g["notes"] for g in groups], [["Περιοδική εργασία"], ["Περιοδική εργασία"], []])

    def test_actual_unstaffed_shift_remains_unstaffed(self):
        group, = self.groups([assignment(notes="[Άδεια: Μαρία]")])
        self.assertEqual(self.env["_format_viber_employees"](group["employees"]), "*Χωρίς Προσωπικό*")
        self.assertEqual(group["notes"], [])

    def test_different_shift_or_project_or_day_does_not_hide_unstaffed_work(self):
        empty = assignment(notes="[Άδεια: Μαρία]")
        variants = [{"startTime": "14:00", "endTime": "17:00"},
                    {"endTime": "11:00"}, {"projectId": "p2"},
                    {"date": date(2026, 11, 17)}, {"arrivalTime": "08:00"},
                    {"is_general": True}]
        for change in variants:
            with self.subTest(change=change):
                groups = self.groups([empty, assignment("replacement", "e1", **change)])
                self.assertEqual(len(groups), 2)
                self.assertEqual(sum(not g["employees"] for g in groups), 1)

    def test_cancelled_replacement_does_not_cover_placeholder(self):
        groups = self.groups([assignment(notes="[Άδεια: Μαρία]"),
                              assignment("replacement", "e1", is_cancelled=True)])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["employees"], [])

    def test_null_arrival_matches_empty_and_seconds_are_normalized(self):
        groups = self.groups([assignment(arrivalTime=None, startTime="09:00:00", endTime="12:00:00"),
                              assignment("replacement", "e1", arrivalTime="")])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["employees"], ["Άννα"])

    def test_all_workers_notes_and_transport_contacts_are_retained(self):
        contacts = "[Οδηγός μεταφοράς: Νίκος] [Οδηγός επιστροφής: Γιώργος] [Επόπτης: Σοφία]"
        group, = self.groups([assignment(notes="[Άδεια: Μαρία]"),
            assignment("a", "e1", notes=contacts), assignment("b", "e2", notes=contacts),
            assignment("c", "e1", notes="Άλλη παρατήρηση")])
        self.assertEqual(group["employees"], ["Άννα", "Ελένη"])
        self.assertEqual(group["notes"], ["Άλλη παρατήρηση"])
        self.assertEqual(group["support_roles"], {
            "transfer_driver": ["Νίκος"], "return_driver": ["Γιώργος"], "supervisor": ["Σοφία"]})
        self.assertEqual(self.env["_format_viber_contacts"](group["support_roles"]), [
            "🚐 *Οδηγός μεταφοράς: Νίκος*", "🚐 *Οδηγός επιστροφής: Γιώργος*", "👤 *Επόπτης: Σοφία*"])

    def test_leave_cleanup_preserves_real_notes_and_other_annotations(self):
        raw = "[Άδεια: Μαρία] | Κλειδιά [Άδεια: Νίκος] στην είσοδο | [Εμπλοκή: Άννα] |"
        self.assertEqual(self.env["_clean_viber_notes"](raw),
                         "Κλειδιά στην είσοδο | [Εμπλοκή: Άννα]")
        self.assertEqual(self.env["_clean_viber_notes"]("[Άδεια: Μαρία] | [Άδεια: Νίκος] |"), "")

    def test_distinct_contact_names_survive_grouping_without_duplicates(self):
        contacts = {"transfer_driver": "Νίκος [εφεδρικός]", "supervisor": "Σοφία"}
        group, = self.groups([
            assignment("a", "e1", notes=placement_roles.combine_notes("", contacts)),
            assignment("b", "e2", notes=placement_roles.combine_notes("", {**contacts, "transfer_driver": "Πέτρος"})),
        ])
        self.assertEqual(self.env["_format_viber_contacts"](group["support_roles"]), [
            "🚐 *Οδηγός μεταφοράς: Νίκος [εφεδρικός], Πέτρος*", "👤 *Επόπτης: Σοφία*"])
        self.assertEqual(group["notes"], [])

    def test_after_project_styling_uses_full_day_even_when_previous_is_filtered(self):
        replacement = assignment("replacement", "e1", startTime="10:00", endTime="13:00")
        previous = assignment("previous", "e1", projectId="previous", startTime="09:00", endTime="11:00")
        group, = self.groups([replacement], [previous, replacement])
        self.assertEqual(self.env["_format_viber_employees"](group["employees"]),
                         "_ΜΕΤΑ ΑΠΟ 'Προηγούμενο' >_ *Άννα*")

    def test_nested_shifts_show_the_time_per_worker_after_the_previous_project(self):
        long_a = assignment("long-a", "e1", startTime="06:30", endTime="14:00")
        long_b = assignment("long-b", "e2", startTime="06:30", endTime="14:00")
        short_a = assignment("short-a", "e1", projectId="previous", startTime="08:00", endTime="10:00")
        short_b = assignment("short-b", "e2", projectId="previous", startTime="08:00", endTime="10:30")
        cancelled = assignment("cancelled", "e1", projectId="previous", startTime="11:00",
                               endTime="12:00", is_cancelled=True)
        rows = [long_a, long_b, short_a, short_b, cancelled]
        group, = self.groups([long_a, long_b], rows)
        self.assertEqual(
            self.env["_format_viber_employees"](group["employees"]),
            "_ΜΕΤΑ ΑΠΟ 'Προηγούμενο' · 10:00 >_ *Άννα,* _ΜΕΤΑ ΑΠΟ 'Προηγούμενο' · 10:30 >_ *Ελένη*",
        )
        self.assertEqual(group["notes"], [])
        earlier, = self.groups([short_a], rows)
        self.assertEqual(self.env["_format_viber_employees"](earlier["employees"]), "*Άννα*")

    def test_blank_leave_placeholder_joins_replacement_with_site_details(self):
        site = {"address": "Εγνατία 10", "contact_phone": "+30 2310 123456"}
        replacement = assignment("replacement", "e1", notes=placement_details.combine_notes("Κλειδιά", site))
        empty = assignment(notes="[Άδεια: Μαρία]")
        for records in ([empty, replacement], [replacement, empty]):
            group, = self.groups(records)
            self.assertEqual(group["project_details"], site)
            self.assertEqual(group["employees"], ["Άννα"])
            self.assertEqual(group["notes"], ["Κλειδιά"])

    def test_distinct_sites_are_not_combined_and_ambiguous_vacancy_is_retained(self):
        rows = [assignment("a", "e1", notes=placement_details.combine_notes("", {"address": "Εγνατία 10"})),
                assignment("b", "e2", notes=placement_details.combine_notes("", {"address": "Εγνατία 20"}))]
        groups = self.groups(rows)
        self.assertEqual(len(groups), 2)
        self.assertEqual({g["project_details"]["address"] for g in groups}, {"Εγνατία 10", "Εγνατία 20"})
        groups = self.groups([assignment(notes="[Άδεια: Μαρία]"), *rows])
        self.assertEqual(len(groups), 3)
        self.assertEqual(sum(not g["employees"] for g in groups), 1)


@unittest.skipIf(AppTest is None, "Install Streamlit UI test dependencies")
class ViberPageTests(unittest.TestCase):
    def app(self, covered=True, contacts=None, notes=None, duplicate=False, site=None, more_projects=False, chain=False):
        app = AppTest.from_file(str(ROOT / "tests/fixtures/viber_export_app.py"))
        app.session_state["fixture_covered"] = covered
        app.session_state["fixture_more_projects"] = more_projects
        app.session_state["fixture_chain"] = chain
        app.session_state["fixture_contacts"] = contacts or {}
        app.session_state["fixture_project_details"] = site or {}
        app.session_state["fixture_duplicate_worker"] = duplicate
        if notes is not None:
            app.session_state["fixture_notes"] = notes
        app.run()
        self.assertFalse(app.exception)
        return app

    def preview(self, app):
        return json.loads(app.get("bidi_component")[0].proto.json)

    def message(self, app):
        preview = self.preview(app)
        blocks = [entry["heading"] + "\n" + entry["details"] for entry in preview["entries"]
                  if entry["branch"] not in preview["excluded"]]
        return "\n\n".join(filter(None, [preview["header"], *(blocks or [preview["empty"]]), preview["footer"]])) + "\n"

    def test_inline_project_selection_applies_to_every_shift_and_publication(self):
        app = self.app(more_projects=True)
        self.assertEqual(self.preview(app)["excluded"], [])
        first, second = [viber_quick_message.branch_key(pid, {}) for pid in ("p1", "p2")]
        self.assertEqual([entry["branch"] for entry in self.preview(app)["entries"]], [first, first, second])
        self.assertEqual(self.message(app).count("🏗️ Έργο"), 2)
        app.session_state[viber_quick_message.KEY] = {"excluded": [first]}
        app.run()
        self.assertNotIn("🏗️ Έργο", self.message(app))
        self.assertIn("🏗️ Δεύτερο έργο", self.message(app))
        self.assertIn("🌴 *Άδειες / Απουσίες*", self.message(app))

        app.button(key="viber_sent_full").click().run()
        publication, = app.session_state.fixture_publications.values()
        snapshot = publication["snapshot"]
        self.assertEqual(snapshot["scope"]["branch_keys"], [second])
        self.assertEqual([shift["label"] for shift in snapshot["shifts"].values()], ["Δεύτερο έργο"])

        today = app.date_input[0].value
        app.date_input[0].set_value(today + timedelta(days=1)).run()
        app.date_input[0].set_value(today).run()
        self.assertFalse(app.exception)
        self.assertEqual(self.preview(app)["excluded"], [])

    def test_message_header_uses_the_greek_weekday_for_the_selected_date(self):
        app = self.app()
        for day, weekday in ((date(2026, 11, 30), "ΔΕΥΤΕΡΑ"), (date(2026, 12, 1), "ΤΡΙΤΗ")):
            with self.subTest(day=day):
                app.date_input[0].set_value(day).run()
                self.assertFalse(app.exception)
                self.assertEqual(
                    self.message(app).splitlines()[0],
                    f"📅 *Πρόγραμμα Εργασιών | {weekday} | {day:%d/%m/%Y}* 📅",
                )

    def test_message_has_one_project_and_replacement_with_leave_footer(self):
        app = self.app()
        message = self.message(app)
        self.assertEqual(message.count("🏗️ Έργο"), 1)
        self.assertEqual(message.count("👥 Προσωπικό:"), 1)
        self.assertIn("👥 Προσωπικό: *Άννα*", message)
        self.assertNotIn("Χωρίς Προσωπικό", message)
        self.assertIn("🌴 *Άδειες / Απουσίες*", message)
        self.assertIn("🔸 Μαρία (Αντικαταστάτης: Άννα)", message)
        self.assertIn("Κλειδιά στη ρεσεψιόν", message)
        self.assertNotIn("Μαρία", message.split("🌴 *Άδειες / Απουσίες*")[0])
        self.assertIn("[Άδεια: Μαρία]", app.session_state.assignments[0]["notes"])
        self.assertEqual(len(app.session_state.assignments), 2)

    def test_project_and_leave_filters_still_control_message(self):
        app = self.app()
        app.session_state[viber_quick_message.KEY] = {"excluded": [viber_quick_message.branch_key("p1", {})]}
        app.run()
        self.assertFalse(app.exception)
        self.assertNotIn("🏗️", self.message(app))
        self.assertIn("🌴 *Άδειες / Απουσίες*", self.message(app))
        app.checkbox(key="chk_include_leaves").set_value(False).run()
        self.assertFalse(app.exception)
        self.assertNotIn("🌴", self.message(app))

    def test_uncovered_work_is_still_shown(self):
        app = self.app(covered=False)
        self.assertEqual(self.message(app).count("🏗️ Έργο"), 1)
        self.assertIn("👥 Προσωπικό: *Χωρίς Προσωπικό*", self.message(app))
        self.assertNotIn("📝 Σημείωση:", self.message(app))

    def test_contacts_are_bold_separate_lines_and_not_notes(self):
        contacts = {"transfer_driver": "Νίκος", "return_driver": "Γιώργος", "supervisor": "Σοφία"}
        app = self.app(contacts=contacts, notes="", duplicate=True)
        message = self.message(app)
        self.assertEqual(message.count("🏗️ Έργο"), 1)
        for line in ["🚐 *Οδηγός μεταφοράς: Νίκος*", "🚐 *Οδηγός επιστροφής: Γιώργος*", "👤 *Επόπτης: Σοφία*"]:
            self.assertEqual(message.count(line), 1)
            self.assertIn(line, message.splitlines())
        self.assertNotIn("📝 Σημείωση:", message)
        self.assertNotIn("[Οδηγός", message)
        self.assertNotIn("[Επόπτης:", message)
        self.assertNotIn("Μαρία", message.split("🌴 *Άδειες / Απουσίες*")[0])
        self.assertIn("Άννα", message)
        self.assertIn("Ελένη", message)

    def test_only_filled_roles_are_shown_and_real_notes_stay_notes(self):
        app = self.app(contacts={"supervisor": "Σοφία"})
        message = self.message(app)
        self.assertIn("👤 *Επόπτης: Σοφία*\n", message)
        self.assertNotIn("Οδηγός", message)
        self.assertIn("📝 Σημείωση: Κλειδιά στη ρεσεψιόν\n", message)
        app.checkbox(key="chk_include_leaves").set_value(False).run()
        self.assertNotIn("Μαρία", self.message(app))

    def test_address_and_phone_appear_beside_project_only_once(self):
        site = {"address": "Εγνατία 10", "contact_phone": "0030 2310 123456"}
        app = self.app(site=site, contacts={"supervisor": "Σοφία"}, notes="Κλειδιά", duplicate=True)
        message = self.message(app)
        header = next(line for line in message.splitlines() if "🏗️" in line)
        self.assertIn("🏗️ Έργο | 📍 Εγνατία 10 | ☎️ Τηλ. υπευθύνου: 0030 2310 123456", header)
        self.assertEqual(message.count("🏗️"), 1)
        self.assertEqual(message.count("Εγνατία 10"), 1)
        self.assertEqual(message.count("0030 2310 123456"), 1)
        self.assertIn("👤 *Επόπτης: Σοφία*", message)
        self.assertIn("📝 Σημείωση: Κλειδιά\n", message)
        self.assertNotIn("Χωρίς Προσωπικό", message)
        self.assertNotIn("Μαρία", message.split("🌴 *Άδειες / Απουσίες*")[0])

    def test_partial_site_details_do_not_emit_empty_labels(self):
        for site in ({"address": "Εγνατία 10"}, {"contact_phone": "02310123456"}, {}):
            with self.subTest(site=site):
                app = self.app(site=site, notes="")
                header = next(line for line in self.message(app).splitlines() if "🏗️" in line)
                self.assertEqual("📍" in header, bool(site.get("address")))
                self.assertEqual("Τηλ. υπευθύνου:" in header, bool(site.get("contact_phone")))
                self.assertNotIn("📝 Σημείωση:", self.message(app))

    def test_change_message_updates_after_a_staff_replacement_and_can_be_acknowledged(self):
        app = self.app()
        app.button(key="viber_sent_full").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.session_state.fixture_publications), 1)
        self.assertEqual(len(app.code), 0)

        rows = app.session_state.assignments
        app.session_state["assignments"] = [rows[0], {**rows[1], "employeeId": "e3"}]
        app.run()
        self.assertFalse(app.exception)
        self.assertIn("Προσωπικό: *Άννα* → *Ελένη*", app.code[0].value)
        self.assertIn("Πρόγραμμα Εργασιών", self.message(app))
        app.button(key="viber_sent_changes").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.code), 0)

    def test_checkbox_filters_do_not_create_false_cancellations_in_daily_or_weekly_view(self):
        app = self.app()
        app.button(key="viber_sent_full").click().run()
        app.session_state[viber_quick_message.KEY] = {"excluded": [viber_quick_message.branch_key("p1", {})]}
        app.run()
        self.assertEqual(len(app.code), 0)
        rows = app.session_state.assignments
        app.session_state["assignments"] = [{**row, "startTime": "10:00"} for row in rows]
        app.checkbox(key="viber_weekly_changes").set_value(True).run()
        self.assertFalse(app.exception)
        self.assertEqual(len(app.code), 0)
        app.session_state[viber_quick_message.KEY] = {"excluded": []}
        app.run()
        self.assertIn("Ωράριο: *09:00 - 12:00* → *10:00 - 12:00*", app.code[0].value)
        self.assertTrue(app.button(key="viber_sent_changes").disabled)

    def test_branch_filters_control_all_shifts_and_save_only_explicit_publications(self):
        app = self.app(chain=True)
        egnatia, tsimiski, no_address = [
            viber_quick_message.branch_key(project, {"address": address})
            for project, address in (("p1", "Εγνατία 10"), ("p1", "Τσιμισκή 20"), ("p2", ""))
        ]
        self.assertEqual([entry["branch"] for entry in self.preview(app)["entries"]],
                         [egnatia, tsimiski, egnatia, no_address])
        for excluded, counts in [([tsimiski], (2, 0)), ([egnatia], (0, 1)), ([], (2, 1))]:
            app.session_state[viber_quick_message.KEY] = {"excluded": [no_address, *excluded]}
            app.run()
            message = self.message(app)
            self.assertEqual((message.count("Εγνατία 10"), message.count("Τσιμισκή 20")), counts)
            self.assertEqual(app.session_state.fixture_publications, {})

        app.session_state[viber_quick_message.KEY] = {"excluded": [tsimiski, no_address]}
        app.run()
        app.button(key="viber_sent_full").click().run()
        first, = app.session_state.fixture_publications.values()
        self.assertEqual(first["snapshot"]["scope"]["branch_keys"], [egnatia])
        rows = app.session_state.assignments
        app.session_state["assignments"] = [{**row, "endTime": "12:30"} if row["endTime"] == "12:00" else row
                                            for row in rows]
        app.session_state[viber_quick_message.KEY] = {"excluded": []}
        app.run()
        self.assertIn("Εγνατία 10", app.code[0].value)
        self.assertNotIn("Τσιμισκή 20", app.code[0].value)
        app.session_state[viber_quick_message.KEY] = {"excluded": [egnatia]}
        app.run()
        self.assertEqual(len(app.code), 0)
        self.assertEqual(next(iter(app.session_state.fixture_publications.values())), first)

    def test_acknowledging_one_branch_preserves_the_other_branches_previous_shifts(self):
        app = self.app(chain=True)
        app.button(key="viber_sent_full").click().run()
        original, = deepcopy(list(app.session_state.fixture_publications.values()))
        rows = app.session_state.assignments
        app.session_state["assignments"] = [{**row, "endTime": "12:30"} if row["endTime"] == "12:00" else row
                                            for row in rows]
        tsimiski = viber_quick_message.branch_key("p1", {"address": "Τσιμισκή 20"})
        app.session_state[viber_quick_message.KEY] = {"excluded": [tsimiski]}
        app.run()
        self.assertIn("Εγνατία 10", app.code[0].value)
        self.assertNotIn("Τσιμισκή 20", app.code[0].value)
        app.button(key="viber_sent_changes").click().run()
        corrected, = app.session_state.fixture_publications.values()
        self.assertEqual(corrected["snapshot"]["scope"], original["snapshot"]["scope"])
        app.session_state[viber_quick_message.KEY] = {"excluded": []}
        app.run()
        self.assertIn("Τσιμισκή 20", app.code[0].value)
        self.assertNotIn("Εγνατία 10", app.code[0].value)

    def test_legacy_project_scope_is_compared_as_a_project_when_all_its_branches_are_selected(self):
        app = self.app(chain=True)
        app.button(key="viber_sent_full").click().run()
        publications = deepcopy(app.session_state.fixture_publications)
        record, = publications.values()
        snapshot = record["snapshot"]
        snapshot["scope"] = {"all_projects": False, "project_ids": ["p1"], "include_leaves": True}
        snapshot["shifts"] = {slot: shift for slot, shift in snapshot["shifts"].items() if shift["project_id"] == "p1"}
        for shift in snapshot["shifts"].values():
            del shift["branch_key"]
        app.session_state.fixture_publications = publications
        rows = app.session_state.assignments
        app.session_state["assignments"] = [{**row, "endTime": "12:30"} if row["endTime"] == "12:00" else row
                                            for row in rows]
        app.run()
        self.assertIn("Εγνατία 10", app.code[0].value)
        self.assertIn("Τσιμισκή 20", app.code[0].value)
        app.session_state[viber_quick_message.KEY] = {
            "excluded": [viber_quick_message.branch_key("p1", {"address": "Εγνατία 10"})],
        }
        app.run()
        self.assertEqual(len(app.code), 0)
        self.assertTrue(any("παλιά κοινοποίηση" in element.value for element in app.caption))
        self.assertEqual(app.session_state.fixture_publications, publications)
