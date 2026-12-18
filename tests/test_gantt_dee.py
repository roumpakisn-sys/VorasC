from datetime import date
import json
import re
import unittest
from uuid import uuid4

import gantt_dee
import periodic_visits


class GlobeFormTests(unittest.TestCase):
    def setUp(self):
        self.bar = {
            "Project": "ΜΑΣΟΥΤΗΣ (259)",
            "ProjectDetails": {"address": "Αγίου Δημητρίου 13"},
            "Date": date(2026, 12, 14),
            "EmployeeIds": ["e1", "", "e1", "unknown", "e2"],
            "StartTime": "07:00",
            "EndTime": "09:30",
            "ArrivalTime": "06:45",
            "ActualHours": 2.5,
            "SupportRoles": {"supervisor": "Δοκιμή Επόπτη"},
            "IsGeneral": True,
        }
        self.people = {"e1": {"name": "Δοκιμή Α"}, "e2": {"name": "Δοκιμή Β"}}

    def test_prefill_leaves_safety_fields_for_confirmation(self):
        data = gantt_dee.prefill(self.bar, self.people)
        self.assertEqual(data["fields"]["shop-code"], "259")
        self.assertEqual(data["fields"]["shop-name"], "ΜΑΣΟΥΤΗΣ")
        self.assertEqual(data["fields"]["shop-address"], "Αγίου Δημητρίου 13")
        self.assertEqual(data["fields"]["description"], "Γενικός καθαρισμός")
        self.assertEqual(data["supervisor"], "Δοκιμή Επόπτη")
        self.assertEqual(data["workers"], [
            ["Δοκιμή Α", "14/12/2026", "07:00", "", "2,5"],
            ["Δοκιμή Β", "14/12/2026", "07:00", "", "2,5"],
        ])
        self.assertFalse(data["cancelled"])
        self.assertNotIn("sos", data["fields"])

    def test_existing_linked_bar_uses_current_periodic_details_in_each_template(self):
        pattern = {
            "id": str(uuid4()), "projectId": "p1", "type": periodic_visits.TARGET_TYPE,
            "notes": json.dumps({"name": "Παλιά ονομασία", "visit_target": 1}),
        }
        link = periodic_visits.make_link(pattern["id"], "p1", [pattern])
        bar = {**self.bar, "ProjectId": "p1", "Notes_Raw": periodic_visits.combine_notes("", link)}
        live_details = {"name": "Νέα ονομασία", "visit_target": 1,
                        "address": "Τσιμισκή 20", "description": "Εσωτερικά τζάμια\nΚαθαρισμός πλαισίων"}
        pattern["notes"] = json.dumps(live_details)
        for variant in gantt_dee.TITLES:
            with self.subTest(variant=variant):
                page = gantt_dee.editor_html(bar, self.people, variant, periodic_patterns=[pattern])
                payload = re.search(r'<script type="application/json" id="dee-prefill">(.*?)</script>', page, re.S)
                data = json.loads(payload[1])
                self.assertIn('data-bind="description"', page)
                self.assertIn('data-bind="shop-address"', page)
                self.assertEqual(data["fields"]["description"], live_details["description"])
                self.assertEqual(data["fields"]["shop-address"], live_details["address"])
                self.assertTrue(all(worker[2:4] == ["07:00", ""] for worker in data["workers"]))

        pattern["notes"] = json.dumps({"name": "Νέα ονομασία", "visit_target": 1})
        values = gantt_dee.prefill({**bar, "IsGeneral": False}, self.people, periodic_patterns=[pattern])
        self.assertEqual(values["fields"]["description"], "Νέα ονομασία")
        self.assertEqual(values["fields"]["shop-address"], self.bar["ProjectDetails"]["address"])

    def test_cancelled_bar_carries_no_worked_time(self):
        data = gantt_dee.prefill({**self.bar, "is_cancelled": True}, self.people)
        self.assertTrue(data["cancelled"])
        self.assertTrue(all(worker[2:] == ["", "", ""] for worker in data["workers"]))

    def test_editor_escapes_text_that_could_end_the_json_script(self):
        project = "Έργο </script><script>void(0)</script>"
        page = gantt_dee.editor_html({**self.bar, "Project": project}, self.people)
        payload = re.search(r'<script type="application/json" id="dee-prefill">(.*?)</script>', page, re.S)
        self.assertEqual(json.loads(payload[1])["fields"]["customer"], project)
        self.assertNotIn(project, page)

    def test_dee_menu_groups_every_template_and_is_removed_from_the_export(self):
        menu = gantt_dee.MENU
        self.assertTrue(menu.startswith("<div class='gantt-dee-options'>"))
        self.assertIn("aria-expanded='false' aria-controls='gantt-dee-templates'>ΔΕΕ</button>", menu)
        self.assertIn("id='gantt-dee-templates' class='gantt-dee-templates' role='group' aria-label='Πρότυπα ΔΕΕ' hidden", menu)
        options = dict(re.findall(r"data-gantt-dee='([^']+)'>([^<]+)</button>", menu))
        self.assertEqual(options, gantt_dee.TITLES)
        self.assertEqual(gantt_dee.without_dee_menu(menu + gantt_dee.LINK + "chart"), "chart")

    def test_general_has_its_own_two_sheets_and_preserves_the_full_project_name(self):
        project = "JTI (101)"
        page = gantt_dee.editor_html({**self.bar, "Project": project}, self.people, gantt_dee.GENERAL)
        self.assertIn("<h1>ΔΕΕ GLOBE</h1>", page)
        self.assertIn('class="dee-orange"', page)
        self.assertIn("Κατάστημα/Κτίριο:", page)
        self.assertNotIn('id="sheet-3"', page)
        self.assertEqual(page.count('<section class="sheet '), 2)
        data = gantt_dee.prefill({**self.bar, "Project": project}, self.people, gantt_dee.GENERAL)
        self.assertEqual(data["fields"]["shop-name"], project)
        self.assertEqual(data["fields"]["shop-code"], "")
        self.assertTrue(all(worker[3] == "" for worker in data["workers"]))

    def test_manifest_has_a_landscape_register_and_preserves_the_full_crew(self):
        project = "FRONERI"
        people = {str(i): {"name": f"Δοκιμαστικός Εργαζόμενος {i}"} for i in range(8)}
        group = {**self.bar, "Project": project, "EmployeeIds": list(people)}
        page = gantt_dee.editor_html(group, people, gantt_dee.MANIFEST)
        self.assertIn("<h1>ΔΕΕ MANIFEST</h1>", page)
        self.assertIn('class="dee-green"', page)
        self.assertIn("@page { size: A4 landscape;", page)
        self.assertEqual(page.count('<section class="sheet '), 1)
        self.assertIn("Ονοματεπώνυμο εργαζομένου, γραμμή 3", page)
        self.assertIn("Ονοματεπώνυμο εργαζομένου, γραμμή 10", page)
        row_two = re.search(r"<tr><td>2</td>(.*?)</tr>", page, re.S)
        self.assertEqual(row_two[1], "<td></td>" * 5)
        data = gantt_dee.prefill(group, people, gantt_dee.MANIFEST)
        self.assertEqual(data["fields"]["customer"], project)
        self.assertEqual(data["fields"]["manifest-time"], "07:00")
        self.assertEqual(data["fields"]["manifest-supervisor"], "Δοκιμή Επόπτη")
        self.assertEqual([row[0] for row in data["workers"]], [person["name"] for person in people.values()])

    def test_truework_prefills_start_time_except_for_cancelled_work(self):
        for cancelled, expected in ((False, "07:00"), (True, "")):
            with self.subTest(cancelled=cancelled):
                group = {**self.bar, "is_cancelled": cancelled}
                data = gantt_dee.prefill(group, self.people, gantt_dee.TRUEWORK)
                self.assertEqual(data["fields"]["truework-time"], expected)

    def test_truework_prefills_distinct_bar_workers_on_separate_lines(self):
        data = gantt_dee.prefill(self.bar, self.people, gantt_dee.TRUEWORK)
        self.assertEqual(data["fields"]["truework-supervisor"], "Δοκιμή Α\nΔοκιμή Β")
        self.assertEqual(data["supervisor"], "Δοκιμή Επόπτη")
        # A different bar takes its own crew, even for the same project.
        group = {**self.bar, "EmployeeIds": ["e2"]}
        self.assertEqual(gantt_dee.prefill(group, self.people, gantt_dee.TRUEWORK)
                         ["fields"]["truework-supervisor"], "Δοκιμή Β")
        page = gantt_dee.editor_html(self.bar, self.people, gantt_dee.TRUEWORK)
        payload = re.search(r'<script type="application/json" id="dee-prefill">(.*?)</script>', page, re.S)
        self.assertEqual(json.loads(payload[1])["fields"]["truework-supervisor"], "Δοκιμή Α\nΔοκιμή Β")
        self.assertIn('<textarea rows="4" data-bind="truework-supervisor" data-worker-name data-staff-lines', page)

    def test_truework_without_workers_retains_the_supervisor_default(self):
        names = "Άννα Σταυρίδου, Μαρία Παπαδοπούλου; Νίκος Γεωργίου"
        group = {**self.bar, "EmployeeIds": ["", "unknown"], "SupportRoles": {"supervisor": names}}
        data = gantt_dee.prefill(group, self.people, gantt_dee.TRUEWORK)
        self.assertEqual(data["fields"]["truework-supervisor"],
                         "Άννα Σταυρίδου\nΜαρία Παπαδοπούλου\nΝίκος Γεωργίου")
        page = gantt_dee.editor_html(group, self.people, gantt_dee.TRUEWORK)
        self.assertIn('<textarea rows="4" data-bind="truework-supervisor" data-worker-name data-staff-lines', page)
        empty = {**group, "SupportRoles": {}}
        self.assertEqual(gantt_dee.prefill(empty, self.people, gantt_dee.TRUEWORK)
                         ["fields"]["truework-supervisor"], "")

    def test_truework_has_a_fillable_pdf_download_alongside_printing(self):
        for variant in gantt_dee.TITLES:
            with self.subTest(variant=variant):
                page = gantt_dee.editor_html(self.bar, self.people, variant)
                self.assertIn('<button id="print-button"', page)
                if variant == gantt_dee.TRUEWORK:
                    self.assertIn('<button id="fillable-pdf-button"', page)
                    self.assertIn('form.createTextField(', page)
                else:
                    self.assertNotIn('<button id="fillable-pdf-button"', page)

    def test_nextstep_has_a_distinct_portrait_work_confirmation(self):
        group = {**self.bar, "Project": "Δοκιμαστικό έργο"}
        page = gantt_dee.editor_html(group, self.people, gantt_dee.NEXT_STEP)
        self.assertEqual(page.count('<section class="sheet '), 1)
        self.assertIn("<h1>ΔΕΕ NEXT STEP</h1>", page)
        self.assertIn("@page { size: A4 portrait;", page)
        self.assertIn('src="data:image/webp;base64,', page)
        self.assertIn("filter: grayscale(1)", page)
        self.assertIn("ΕΠΙΒΕΒΑΙΩΣΗ ΕΡΓΑΣΙΩΝ", page)
        self.assertNotIn("{{logo}}", page)
        data = gantt_dee.prefill(group, self.people, gantt_dee.NEXT_STEP)
        self.assertEqual(data["fields"]["customer"], "Δοκιμαστικό έργο")
        self.assertEqual(data["fields"]["nextstep-supervisor"], "Δοκιμή Επόπτη")
        self.assertEqual(data["workers"][0], ["Δοκιμή Α", "14/12/2026", "07:00", "", ""])

    def test_nextstep_hours_are_always_manual_but_other_templates_keep_their_defaults(self):
        for actual in (None, 0, 2.5):
            for cancelled in (False, True):
                with self.subTest(actual=actual, cancelled=cancelled):
                    group = {**self.bar, "StartTime": "22:30", "EndTime": "02:00",
                             "ActualHours": actual, "is_cancelled": cancelled}
                    data = gantt_dee.prefill(group, self.people, gantt_dee.NEXT_STEP)
                    self.assertEqual(data["workers"], [
                        [name, "14/12/2026", "" if cancelled else "22:30", "", ""]
                        for name in ("Δοκιμή Α", "Δοκιμή Β")
                    ])
                    expected = "" if cancelled or actual is None else f"{actual:g}".replace(".", ",")
                    for variant in gantt_dee.TITLES.keys() - {gantt_dee.NEXT_STEP}:
                        other = gantt_dee.prefill(group, self.people, variant)
                        self.assertTrue(all(row[4] == expected for row in other["workers"]))

    def test_globe_templates_share_the_bar_address_across_sheets(self):
        for variant, sheet_count in ((gantt_dee.MASOUTIS, 3), (gantt_dee.GENERAL, 2)):
            with self.subTest(variant=variant):
                page = gantt_dee.editor_html(self.bar, self.people, variant)
                self.assertIn('aria-label="Έργο - Σημείο Πελάτη" data-bind="shop-address"', page)
                self.assertEqual(page.count('data-bind="shop-address"'), sheet_count)
                data = gantt_dee.prefill({**self.bar, "ProjectDetails": {}}, self.people, variant)
                self.assertEqual(data["fields"]["shop-address"], "")

    def test_dee_suggestions_include_only_active_employees(self):
        people = {**self.people, "inactive": {"name": "Παλαιός", "status": "Ανενεργός"},
                  "active": {"name": "Νέος", "status": "Ενεργός"}}
        group = {**self.bar, "EmployeeIds": ["e1", "inactive"]}
        for variant in gantt_dee.TITLES:
            with self.subTest(variant=variant):
                data = gantt_dee.prefill(group, people, variant)
                self.assertEqual(set(data["activeNames"]), {"Δοκιμή Α", "Δοκιμή Β", "Νέος"})
                self.assertEqual([row[0] for row in data["workers"]], ["Δοκιμή Α", "Παλαιός"])
                if variant == gantt_dee.TRUEWORK:
                    self.assertEqual(data["fields"]["truework-supervisor"], "Δοκιμή Α\nΠαλαιός")
