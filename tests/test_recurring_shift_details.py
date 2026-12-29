import base64
from copy import deepcopy
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

from placement_details import combine_notes
from recurring_project_links import common_project_names
from recurring_shift_details import bar_shift_details
from test_placement_details import chart
from test_regression_smoke import get_source_functions


DAY = date(2026, 11, 16)
ROOT = Path(__file__).resolve().parents[1]
NAME = "ALTER LIFE ΤΣΙΜΙΣΚΗ"
ADDRESS = "Τσιμισκή 25"


def pattern(series, project, kind="Πρωινή", name=NAME, *, address=""):
    return dict(id=series, notes=combine_notes("", {"address": address}),
                common_project_link=dict(name=name, source_project_id=project, shift=kind))


def shift(ident, series, project, start, end, *, day=DAY, cancelled=False, worker="e", address=""):
    return dict(id=ident, recurring_id=series, projectId=project, date=day, employeeId=worker,
                startTime=start, endTime=end, is_cancelled=cancelled,
                notes=combine_notes("", {"address": address}))


class RecurringShiftDetailsTests(unittest.TestCase):
    def test_two_morning_series_on_one_bar_and_one_slot_per_series(self):
        rows = [
            shift("a", "m1", "p", "08:00", "12:00"),
            shift("teammate", "m1", "p", "08:00", "12:00", worker="e2"),
            shift("b", "m2", "p", "08:00", "12:00", worker="e3"),
        ]
        before = deepcopy(rows)
        groups = {"bar": {"Date": DAY, "AssignmentIds": ["a", "teammate", "b"]}}
        info = bar_shift_details(
            groups, {DAY: rows}, DAY, [pattern("m1", "p"), pattern("m2", "p")],
            {"p": {"name": NAME}},
        )["bar"]
        details = dict(info.preview)
        self.assertEqual(details["Κοινό έργο"], NAME)
        self.assertEqual(details["Βάρδια"], "Πρωινή 1 · Πρωινή 2")
        self.assertEqual([badge.number for badge in info.own], [1, 2])
        self.assertTrue(info.same_inside)
        self.assertEqual(info.same, [])
        self.assertEqual(rows, before)

    def test_exact_and_partial_matches_are_distinct_and_can_include_filtered_bars(self):
        rows = [
            shift("a", "m1", "a", "08:00", "11:00"),
            shift("b", "m2", "b", "08:00", "11:00"),
            shift("c", "m3", "c", "10:00", "14:00", worker=""),
            shift("d", "m4", "d", "11:00", "16:00"),
            shift("e", "m5", "e", "08:00", "11:00", cancelled=True),
            shift("f", "m6", "f", "08:00", "11:00"),
        ]
        patterns = [pattern(f"m{i}", pid, kind, name, address=ADDRESS)
                    for i, (pid, kind, name) in enumerate((
                        ("a", "Πρωινή", NAME), ("b", "Πρωινή", NAME), ("c", "Μεσημεριανή", NAME),
                        ("d", "Πρωινή", NAME), ("e", "Πρωινή", NAME), ("f", "Πρωινή", "Άλλο έργο"),
                    ), 1)]
        groups = {"visible": {"Date": DAY, "AssignmentIds": ["a"]},
                  "cancelled": {"Date": DAY, "AssignmentIds": ["e"]}}
        previews = bar_shift_details(groups, {DAY: rows}, DAY, patterns,
                                     {"b": {"name": "Δεύτερη ομάδα"}, "c": {"name": "Μεσημέρι"}})
        visible = previews["visible"]
        self.assertEqual(dict(visible.preview), {
            "Κοινό έργο": NAME, "Διεύθυνση": ADDRESS, "Βάρδια": "Πρωινή 1",
            "Ίδιο ωράριο": "Πρωινή 2 · 08:00–11:00 · Δεύτερη ομάδα",
            "Επικαλυπτόμενες βάρδιες": "Μεσημεριανή · 10:00–14:00 · Μεσημέρι (επικάλυψη 10:00–11:00)",
        })
        self.assertEqual([label.text for label in visible.same], ["Πρωινή 2"])
        self.assertEqual(dict(previews["cancelled"].preview),
                         {"Κοινό έργο": NAME, "Διεύθυνση": ADDRESS, "Βάρδια": "Πρωινή"})

    def test_same_company_matches_only_within_the_location_of_each_placement(self):
        company = "ALTER LIFE"
        rows = [
            shift("toumba1", "t1", "p", "06:00", "10:00", address="Τούμπα, 12"),
            shift("giannitson", "g", "p", "06:00", "10:00"),
            shift("toumba2", "t2", "q", "07:00", "11:00"),
            shift("other-number", "n", "p", "06:00", "10:00", address="Τούμπα 14"),
        ]
        patterns = [
            pattern("t1", "p", name=company, address="Γιαννιτσών"),
            pattern("g", "p", name=company, address="Γιαννιτσών"),
            pattern("t2", "q", name=company, address="ΤΟΥΜΠΑ  12"),
            pattern("n", "p", name=company, address="Τούμπα 12"),
        ]
        groups = {row["id"]: {"Date": DAY, "AssignmentIds": [row["id"]]} for row in rows}

        details = bar_shift_details(groups, {DAY: rows}, DAY, patterns, {})
        first = dict(details["toumba1"].preview)
        self.assertEqual(first["Διεύθυνση"], "Τούμπα, 12")
        self.assertEqual(first["Βάρδια"], "Πρωινή 1")
        self.assertIn("Πρωινή 2", first["Επικαλυπτόμενες βάρδιες"])
        self.assertNotIn("Ίδιο ωράριο", first)
        self.assertEqual(dict(details["toumba2"].preview)["Βάρδια"], "Πρωινή 2")
        for key, address in (("giannitson", "Γιαννιτσών"), ("other-number", "Τούμπα 14")):
            self.assertEqual(dict(details[key].preview),
                             {"Κοινό έργο": company, "Διεύθυνση": address, "Βάρδια": "Πρωινή"})
            self.assertEqual(details[key].same, [])

    def test_no_address_does_not_match_another_project_card_or_known_address(self):
        rows = [
            shift("a", "m1", "p", "08:00", "12:00"),
            shift("b", "m2", "q", "08:00", "12:00"),
            shift("c", "m3", "p", "08:00", "12:00", address=ADDRESS),
        ]
        patterns = [pattern("m1", "p"), pattern("m2", "q"), pattern("m3", "p")]
        groups = {row["id"]: {"Date": DAY, "AssignmentIds": [row["id"]]} for row in rows}
        details = bar_shift_details(groups, {DAY: rows}, DAY, patterns, {})
        for detail in details.values():
            self.assertEqual([label.text for label in detail.own], ["Πρωινή"])
            self.assertEqual(detail.same, [])

    def test_overnight_overlap_across_the_start_and_end_of_the_week(self):
        sunday = DAY + timedelta(days=6)
        previous = DAY - timedelta(days=1)
        following = sunday + timedelta(days=1)
        assignments = {
            previous: [shift("previous", "night", "n", "22:00", "02:00", day=previous)],
            DAY: [shift("monday", "early", "m", "01:00", "04:00")],
            sunday: [shift("sunday", "night", "n", "22:00", "01:00", day=sunday)],
            following: [shift("following", "early", "m", "00:30", "04:00", day=following)],
        }
        groups = {"mon": {"Date": DAY, "AssignmentIds": ["monday"]},
                  "sun": {"Date": sunday, "AssignmentIds": ["sunday"]}}
        details = bar_shift_details(groups, assignments, DAY,
                                    [pattern("early", "m", address=ADDRESS),
                                     pattern("night", "n", "Βραδινή", address=ADDRESS)], {})
        self.assertIn("επικάλυψη 01:00–02:00", dict(details["mon"].preview)["Επικαλυπτόμενες βάρδιες"])
        self.assertIn("επικάλυψη 23/11 00:30–23/11 01:00",
                      dict(details["sun"].preview)["Επικαλυπτόμενες βάρδιες"])

    def test_old_titles_without_a_link_have_no_shift_info(self):
        examples = {"m": f"{NAME} ΠΡΩΙΝΟ", "a": f"{NAME} ΜΕΣΗΜΕΡΙ", "e": f"{NAME} ΒΡΑΔΥΝΟ 2",
                    "ambiguous": f"{NAME} ΠΡΩΙΝΟ ΚΑΙ ΒΡΑΔΥ"}
        rows = [shift(pid, "series", pid, "09:00", "11:00") for pid in examples]
        groups = {pid: {"Date": DAY, "AssignmentIds": [pid]} for pid in examples}
        details = bar_shift_details(groups, {DAY: rows}, DAY, [pattern("other-series", "m")],
                                    {pid: {"name": title} for pid, title in examples.items()})
        self.assertEqual(details, {})

    def test_explicit_morning_links_follow_the_current_project_of_each_series(self):
        previous = DAY - timedelta(days=1)
        assignments = {
            previous: [shift("previous", "m1", "old1", "06:00", "10:00", day=previous)],
            DAY: [
                shift("morning1", "m1", "current", "06:00", "10:00"),
                shift("morning2", "m2", "current", "07:00", "11:00"),
                shift("manual", None, "current", "08:00", "11:00"),
                shift("other", "m1", "unrelated", "06:00", "10:00"),
            ],
        }
        groups = {row["id"]: {"Date": row["date"], "AssignmentIds": [row["id"]]}
                  for rows in assignments.values() for row in rows}
        patterns = [dict(pattern("m1", "old1", name="ALTERLIFE"), projectId="current"),
                    dict(pattern("m2", "old2", name="ALTERLIFE"), projectId="current")]
        details = bar_shift_details(groups, assignments, DAY, patterns, {"current": {"name": "ALTER LIFE"}})
        self.assertEqual(set(details), {"previous", "morning1", "morning2"})
        self.assertEqual(details["previous"].own[0].text, "Πρωινή")
        for current, other in (("morning1", "Πρωινή 2"), ("morning2", "Πρωινή 1")):
            preview = dict(details[current].preview)["Επικαλυπτόμενες βάρδιες"]
            self.assertIn(other, preview)
            self.assertIn("επικάλυψη 07:00–10:00", preview)

    def test_common_project_choices_deduplicate_spellings_and_known_shift_variants(self):
        projects = [
            {"id": "p", "name": NAME}, {"id": "duplicate", "name": "Alter Life Τσιμισκή\u200b"},
            {"id": "m", "name": f"{NAME} – ΠΡΩΙΝΟ"}, {"id": "a", "name": f"{NAME} ΜΕΣΗΜΕΡΙ"},
            {"id": "e", "name": f"{NAME} ΒΡΑΔΥΝΟ 2"}, {"id": "s", "name": f"{NAME} ΣΑΒΒΑΤΟ ΠΡΩΙΝΟ"},
            {"id": "alias", "name": "Παλιά ανεξάρτητη ονομασία"},
            {"id": "dock", "name": "Κτίριο – Β"}, {"id": "dock2", "name": "ΚΤΙΡΙΟ-Β"},
        ]
        options = common_project_names(projects, [pattern("v", "alias", "Βραδινή")])
        self.assertCountEqual(options, [NAME, f"{NAME} ΣΑΒΒΑΤΟ ΠΡΩΙΝΟ", "Κτίριο – Β"])

    def test_shift_information_is_inside_the_bar_and_keeps_its_position_and_action(self):
        _, groups, _ = chart([shift("a", "series", "p", "09:00", "11:00")])
        build = get_source_functions(ROOT / "gantt_html.py", ("build_html_gantt", "get_local_today"), {
            "datetime": datetime, "timedelta": timedelta, "html_utils": html, "base64": base64,
            "st": SimpleNamespace(session_state=SimpleNamespace(employees=[], leaves=[], assignments_by_date={})),
            "utils": SimpleNamespace(supabase=None, get_employee_name=lambda _: "Άννα"),
            "config": SimpleNamespace(BLUE_STACK_HEX="#0000ff"),
            "fetch_rules": lambda _: ([], ""),
        })["build_html_gantt"]
        keys = {key: "bar-fixture" for key in groups}
        original = build(groups, DAY, 1, keys, 500)
        details = bar_shift_details(groups, {DAY: [
            shift("a", "series", "p", "09:00", "11:00"),
            shift("another", "one", "other", "09:00", "11:00"),
            shift("partial", "two", "other", "10:00", "12:00"),
        ]}, DAY, [pattern("series", "p", name="<έργο>", address=ADDRESS),
                  pattern("one", "other", name="<έργο>", address=ADDRESS),
                  pattern("two", "other", kind="Μεσημεριανή", name="<έργο>", address=ADDRESS)],
                                    {"p": {"name": "Α"}, "other": {"name": "Β"}})
        linked = build(groups, DAY, 1, keys, 500, shift_details=details)
        attrs = r"<a [^>]+id='bar-fixture'[^>]*style='([^']+)'"
        original_styles = re.findall(attrs, original)
        self.assertEqual(len(original_styles), 1)
        self.assertEqual(original_styles, re.findall(attrs, linked))
        markup = r"<div class='gantt-bar-content'>(.*?)</div>(.*?)<template class='gantt-action-options'>"
        (body, original_strip), = re.findall(markup, original)
        (linked_body, strip), = re.findall(markup, linked)
        self.assertEqual(linked_body, body)
        self.assertEqual(original_strip, "")
        self.assertIn("gantt-shift-strip", strip)
        self.assertEqual(strip.count("<svg viewBox='0 0 24 24'"), 2)
        self.assertIn("class='gantt-shift-note'>1</span>", strip)
        self.assertIn("class='gantt-shift-note'>=2</span>", strip)
        self.assertIn("Ίδιο ωράριο", linked)
        self.assertNotIn("Κοινές", strip)
        self.assertNotIn("Μεσημεριανή", strip)
        self.assertIn("<dt>Κοινό έργο</dt><dd>&lt;έργο&gt;</dd><dt>Διεύθυνση</dt><dd>Τσιμισκή 25</dd>"
                      "<dt>Βάρδια</dt><dd>Πρωινή 1</dd>", linked)
        self.assertIn("(επικάλυψη 10:00–11:00)", linked)
