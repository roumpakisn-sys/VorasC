from datetime import date
import unittest

from gantt_search import find_placements, find_search_bar, reveal_search_project


class GanttSearchTests(unittest.TestCase):
    def test_accent_insensitive_search_crosses_weeks_and_can_include_history(self):
        previous, today, later = [date(2026, 11, d) for d in (16, 17, 25)]
        row = {'projectId': 'p', 'employeeId': 'e', 'startTime': '09:00', 'endTime': '12:00'}
        assignments = {later: [{**row, 'id': 'next'}],
                       previous: [{**row, 'id': 'old'}],
                       today: [{**row, 'id': 'today'}, {**row, 'id': 'vacancy', 'employeeId': ''}]}
        projects, employees = {'p': {'name': 'ISOMAT'}}, {'e': {'name': 'Μαρία Νικολάου'}}
        upcoming = find_placements(assignments, projects, employees, 'μαρια ΝΙΚΟΛΑΟΥ', today)
        self.assertEqual([(day, ident) for day, ident, _ in upcoming], [(today, 'today'), (later, 'next')])
        all_dates = find_placements(assignments, projects, employees, 'isomat')
        self.assertEqual([ident for _, ident, _ in all_dates], ['old', 'today', 'vacancy', 'next'])
        self.assertIn('Χωρίς προσωπικό', all_dates[2][2])

    def test_hidden_project_reveals_crew_and_selects_bar_by_assignment_id(self):
        day = date(2026, 11, 25)
        shown = {'id': 'a', 'projectId': 'shown'}
        worker = {'id': 'b', 'projectId': 'hidden'}
        colleague = {'id': 'c', 'projectId': 'hidden'}
        unrelated = {'id': 'd', 'projectId': 'other-hidden'}
        filtered = {day: [shown]}
        unfiltered = {day: [shown, worker, colleague, unrelated]}
        target = (day, 'b')
        self.assertEqual(reveal_search_project(filtered, unfiltered, target), {day: [shown, worker, colleague]})
        self.assertEqual(filtered, {day: [shown]})
        groups = {'same-time': {'Date': day, 'AssignmentIds': ['a']},
                  'matched-bar': {'Date': day, 'AssignmentIds': ['c', 'b']}}
        self.assertEqual(find_search_bar(groups, target), 'matched-bar')
        self.assertIsNone(find_search_bar(groups, (day, 'd')))

    def test_common_project_search_combines_only_linked_series_and_keeps_bar_ids(self):
        day = date(2026, 11, 25)
        row = dict(employeeId="e", startTime="08:00", endTime="10:00")
        assignments = {day: [
            dict(row, id="morning", projectId="p1", recurring_id="series1"),
            dict(row, id="evening", projectId="p2", recurring_id="series2", startTime="21:00", endTime="23:00"),
            dict(row, id="manual", projectId="p1"),
            dict(row, id="moved", projectId="p3", recurring_id="series1"),
            dict(row, id="current-project", projectId="p4", recurring_id="series1", startTime="10:00", endTime="12:00"),
        ]}
        projects = {"p1": {"name": "Παλιά πρωινή ονομασία"}, "p2": {"name": "Παλιά βραδινή ονομασία"},
                    "p3": {"name": "Άλλο έργο"}, "p4": {"name": "Τρέχον έργο της σειράς"}}
        employees = {"e": {"name": "Άννα"}}
        patterns = [
            dict(id=series, projectId=current,
                 common_project_link=dict(name="ALTER LIFE ΤΣΙΜΙΣΚΗ", shift=shift, source_project_id=pid))
            for series, shift, pid, current in (("series1", "Πρωινή", "p1", "p4"), ("series2", "Βραδινή", "p2", "p2"))
        ]
        matches = find_placements(assignments, projects, employees, "alter τσιμισκη", recurring_patterns=patterns)
        self.assertEqual([ident for _, ident, _ in matches], ["morning", "current-project", "evening"])
        self.assertIn("ALTER LIFE ΤΣΙΜΙΣΚΗ · Βραδινή", matches[2][2])
        one_shift = find_placements(assignments, projects, employees, "τσιμισκη βραδινη αννα",
                                    recurring_patterns=patterns)
        self.assertEqual([ident for _, ident, _ in one_shift], ["evening"])
        old_query = find_placements(assignments, projects, employees, "παλια πρωινη", recurring_patterns=patterns)
        self.assertCountEqual([ident for _, ident, _ in old_query], ["morning", "manual"])
