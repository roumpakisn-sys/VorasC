import base64
from datetime import date, datetime, timedelta
import html
from pathlib import Path
from types import SimpleNamespace
import unittest

import config
import placement_company as company
from test_placement_details import chart
import test_placement_roles as role_tests
from test_regression_smoke import get_source_functions


class GlassCompanyTests(unittest.TestCase):
    def test_company_is_internal_metadata_and_separates_only_blue_bars(self):
        rows = [
            {"id": key, "projectId": "p", "employeeId": employee, "startTime": "09:00", "endTime": "12:00",
             "notes": company.combine_notes("Καθαρισμός", label), "colorHex": color}
            for key, employee, label, color in (
                ("a", "e", "truework", config.BLUE_STACK_HEX),
                ("b", "e2", "manifest", config.BLUE_STACK_HEX),
                ("c", "e", "manifest", config.BASIC_COLORS["Κίτρινο"]),
            )
        ]
        _, groups, _ = chart(rows)
        self.assertEqual({group["Company"] for group in groups.values()}, {"truework", "manifest", ""})
        self.assertTrue(all(group["Notes"] == "Καθαρισμός" for group in groups.values()))
        self.assertEqual(company.combine_notes(rows[0]["notes"], ""), "Καθαρισμός")

    def test_chart_embeds_the_selected_logo_with_an_accessible_name(self):
        day = date(2026, 11, 16)
        _, groups, _ = chart([{
            "id": "a", "projectId": "p", "employeeId": "e", "startTime": "09:00", "endTime": "12:00",
            "notes": company.combine_notes("", "truework"), "colorHex": config.BLUE_STACK_HEX,
        }])
        root = Path(__file__).resolve().parents[1]
        env = get_source_functions(root / "gantt_html.py", ("build_html_gantt", "get_local_today"), {
            "datetime": datetime, "timedelta": timedelta, "html_utils": html, "base64": base64, "config": config,
            "st": SimpleNamespace(session_state=SimpleNamespace(employees=[], leaves=[], assignments_by_date={})),
            "utils": SimpleNamespace(supabase=None, get_employee_name=lambda eid: "Άννα"),
            "fetch_rules": lambda _: ([], None),
        })
        result = env["build_html_gantt"](groups, day, 1, {next(iter(groups)): "bar-a"}, 500)
        self.assertIn("data-company='truework' role='img' aria-label='TRUEWORK'", result)
        self.assertIn(company.logo_url("truework"), result)
        self.assertNotIn("Εταιρεία υαλοπινάκων:", result)

    def test_all_company_assets_can_be_rendered(self):
        for key in company.COMPANIES:
            with self.subTest(company=key):
                self.assertTrue(company.logo_url(key).startswith("data:image/webp;base64,UklGR"))


@unittest.skipIf(role_tests.AppTest is None, "Install Streamlit UI test dependencies")
class GlassCompanyFormTests(unittest.TestCase):
    app = role_tests.ContactFormTests.app
    select = role_tests.ContactFormTests.select
    button = role_tests.ContactFormTests.button

    def test_company_only_edit_reloads_for_every_worker(self):
        records = [
            {"id": e, "employeeId": e, "projectId": "p1", "date": date(2026, 11, 16),
             "startTime": "09:00", "endTime": "12:00", "notes": "Κλειδιά",
             "colorName": "Μπλε", "colorHex": config.BLUE_STACK_HEX}
            for e in ("e1", "e2")
        ]
        for view in ("desktop", "mobile"):
            with self.subTest(view=view):
                app = self.app(view, records=records)
                self.select(app, view)
                next(item for item in app.selectbox if item.label == "Εταιρεία υαλοπινάκων").set_value("next_step")
                self.button(app, "💾 Αποθήκευση").click().run()
                self.assertFalse(app.exception)
                saved = app.session_state.save_calls[-1]["new"]
                self.assertEqual(len(saved), 2)
                self.assertTrue(all(company.split_notes(row["notes"]) == ("Κλειδιά", "next_step") for row in saved))
                app = self.app(view, records=app.session_state.assignments)
                self.select(app, view)
                self.assertEqual(next(item for item in app.selectbox if item.label == "Εταιρεία υαλοπινάκων").value,
                                 "next_step")
