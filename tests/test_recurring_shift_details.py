import base64
from copy import deepcopy
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import re
from types import SimpleNamespace
import unittest

from recurring_shift_details import bar_preview_details
from test_placement_details import chart
from test_regression_smoke import get_source_functions


DAY = date(2026, 11, 16)
ROOT = Path(__file__).resolve().parents[1]
NAME = "ALTER LIFE ΤΣΙΜΙΣΚΗ"


def pattern(series, project, kind="Πρωινή", name=NAME):
    return dict(id=series, common_project_link=dict(name=name, source_project_id=project, shift=kind))


def shift(ident, series, project, start, end, *, day=DAY, cancelled=False, worker="e"):
    return dict(id=ident, recurring_id=series, projectId=project, date=day, employeeId=worker,
                startTime=start, endTime=end, is_cancelled=cancelled)


class RecurringShiftDetailsTests(unittest.TestCase):
    def test_two_morning_series_on_one_bar_and_one_slot_per_series(self):
        rows = [
            shift("a", "m1", "p", "08:00", "12:00"),
            shift("teammate", "m1", "p", "08:00", "12:00", worker="e2"),
            shift("b", "m2", "p", "08:00", "12:00", worker="e3"),
        ]
        before = deepcopy(rows)
        groups = {"bar": {"Date": DAY, "AssignmentIds": ["a", "teammate", "b"]}}
        details = dict(bar_preview_details(
            groups, {DAY: rows}, DAY, [pattern("m1", "p"), pattern("m2", "p")],
            {"p": {"name": NAME}},
        )["bar"])
        self.assertEqual(details["Κοινό έργο"], NAME)
        self.assertEqual(details["Βάρδια"], "Πρωινή (2 βάρδιες)")
        self.assertEqual(details["Ίδιο ωράριο"], f"Πρωινή · 08:00–12:00 · {NAME} (2 βάρδιες)")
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
        patterns = [pattern("m1", "a"), pattern("m2", "b"), pattern("m3", "c", "Μεσημεριανή"),
                    pattern("m4", "d"), pattern("m5", "e"), pattern("m6", "f", name="Άλλο έργο")]
        groups = {"visible": {"Date": DAY, "AssignmentIds": ["a"]},
                  "cancelled": {"Date": DAY, "AssignmentIds": ["e"]}}
        previews = bar_preview_details(groups, {DAY: rows}, DAY, patterns,
                                       {"b": {"name": "Δεύτερη ομάδα"}, "c": {"name": "Μεσημέρι"}})
        self.assertEqual(dict(previews["visible"]), {
            "Κοινό έργο": NAME, "Βάρδια": "Πρωινή", "Ίδιο ωράριο": "Πρωινή · 08:00–11:00 · Δεύτερη ομάδα",
            "Επικαλυπτόμενες βάρδιες": "Μεσημεριανή · 10:00–14:00 · Μεσημέρι (κοινές ώρες 10:00–11:00)",
        })
        self.assertEqual(dict(previews["cancelled"]), {"Κοινό έργο": NAME, "Βάρδια": "Πρωινή"})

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
        details = bar_preview_details(groups, assignments, DAY,
                                      [pattern("early", "m"), pattern("night", "n", "Βραδινή")], {})
        self.assertIn("κοινές ώρες 01:00–02:00", dict(details["mon"])["Επικαλυπτόμενες βάρδιες"])
        self.assertIn("κοινές ώρες 23/11 00:30–23/11 01:00",
                      dict(details["sun"])["Επικαλυπτόμενες βάρδιες"])

    def test_shift_information_is_escaped_in_the_preview_only(self):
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
        linked = build(groups, DAY, 1, keys, 500,
                       shift_details={key: [("Κοινό έργο", "<έργο>"), ("Βάρδια", "Πρωινή")] for key in keys})
        attrs = r"<a [^>]+class='mygantt-bar'[^>]+>"
        original_bars = re.findall(attrs, original)
        self.assertEqual(len(original_bars), 1)
        self.assertEqual(original_bars, re.findall(attrs, linked))
        self.assertIn("<dt>Κοινό έργο</dt><dd>&lt;έργο&gt;</dd><dt>Βάρδια</dt><dd>Πρωινή</dd>", linked)
