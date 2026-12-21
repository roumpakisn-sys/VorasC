import base64
from datetime import date, datetime, timedelta
import html
from pathlib import Path
from types import SimpleNamespace
import unittest

from greek_holidays import holiday_name, official_holiday_name
from recurring_schedule import address_changes, recurring_dates, series_notes
import placement_details
from test_assignment_policy import row
from test_placement_details import chart
from test_regression_smoke import get_source_functions


ROOT = Path(__file__).resolve().parents[1]


class RecurringScheduleTests(unittest.TestCase):
    def test_address_change_only_affects_current_and_future_inherited_shifts(self):
        today = date(2026, 11, 16)
        pattern = dict(id='s', projectId='p', notes='Κλειδιά', startDate=today - timedelta(days=8))
        shift = {**row(), 'recurring_id': 's', 'notes': 'Πίσω είσοδος', 'date': today}
        other = [
            dict(shift, id='old', date=today - timedelta(days=1)),
            dict(shift, id='cancel', is_cancelled=True),
            dict(shift, id='series', recurring_id='second'),
            dict(shift, id='project', projectId='other'),
            dict(shift, id='manual', notes=series_notes('', 'Άλλη διεύθυνση')),
        ]
        changes = list(address_changes(pattern, [shift, *other], 'Εγνατία 24', today))
        self.assertEqual(len(changes), 1)
        old, new = changes[0]
        self.assertEqual(old['notes'], 'Πίσω είσοδος')
        self.assertEqual(list(address_changes(pattern, [new, *other], 'Εγνατία 24', today)), [])
        _, groups, _ = chart([new])
        group, = groups.values()
        self.assertIn('📍 Εγνατία 24', group['ProjectDisplay'])
        self.assertEqual(group['Notes'], 'Πίσω είσοδος')

    def test_series_notes_keep_hidden_phone_and_match_across_edits(self):
        original = placement_details.combine_notes('Αρχικό [Αγώνας Άρη: Α]', {'contact_phone': '123'})
        changed = series_notes('Νέο', 'Οδός 1 [Β]', original)
        self.assertEqual(placement_details.split_notes(changed),
                         ('Νέο', {'contact_phone': '123', 'address': 'Οδός 1 [Β]'}))
        self.assertEqual(series_notes('Αρχικό', '', changed), original)
        self.assertEqual(series_notes('  Κλειδιά  ', '   '), '  Κλειδιά  ')

    def test_weekly_series_keeps_epiphany_on_its_weekday(self):
        days = recurring_dates('Εβδομαδιαία', date(2026, 12, 30), date(2026, 12, 31),
                               date(2027, 1, 21), [])
        self.assertEqual(days, [date(2027, 1, 6), date(2027, 1, 13), date(2027, 1, 20)])

    def test_monthly_series_keeps_march_25(self):
        days = recurring_dates('Μηνιαία', date(2027, 2, 25), date(2027, 2, 25),
                               date(2027, 4, 30), [])
        self.assertEqual(days, [date(2027, 2, 25), date(2027, 3, 25), date(2027, 4, 25)])

    def test_selected_days_keep_christmas_and_new_year(self):
        days = recurring_dates('Επιλεγμένες Μέρες Εβδομάδας', date(2026, 12, 24), date(2026, 12, 24),
                               date(2027, 1, 3), ['Παρασκευή', 5])
        self.assertEqual(days, [date(2026, 12, 25), date(2026, 12, 26), date(2027, 1, 1), date(2027, 1, 2)])


class GanttOfficialHolidayTests(unittest.TestCase):
    def test_official_dates_are_distinct_from_additional_periodic_exclusions(self):
        self.assertEqual(official_holiday_name(date(2027, 5, 3)), 'Δευτέρα του Πάσχα')
        self.assertIsNone(official_holiday_name(date(2027, 3, 15)))
        self.assertEqual(holiday_name(date(2027, 3, 15)), 'Καθαρά Δευτέρα')

    def test_epiphany_label_appears_beside_its_date_with_assignments(self):
        draw = get_source_functions(ROOT / 'gantt_html.py', ('build_html_gantt', 'get_local_today'), {
            'datetime': datetime, 'timedelta': timedelta, 'html_utils': html, 'base64': base64,
            'st': SimpleNamespace(session_state=SimpleNamespace(employees=[], leaves=[], assignments_by_date={})),
            'utils': SimpleNamespace(supabase=None, get_employee_name=lambda eid: 'Άννα'),
            'config': SimpleNamespace(BLUE_STACK_HEX='#0000ff'), 'fetch_rules': lambda _: ([], None),
        })['build_html_gantt']
        _, groups, _ = chart([row()])
        epiphany = date(2027, 1, 6)
        groups = {key: {**group, 'Date': epiphany} for key, group in groups.items()}
        markup = draw(groups, date(2027, 1, 4), 1, {key: 'bar' for key in groups}, 500)
        self.assertEqual(markup.count("class='gantt-day-holiday'"), 1)
        self.assertIn("datetime='2027-01-06'>06/01</time></div>"
                      "<span class='gantt-day-holiday'>"
                      "<span class='gantt-day-holiday-icon' aria-hidden='true'></span>"
                      "<span>Επίσημη αργία · Θεοφάνεια</span></span>", markup)
        icon = base64.b64encode((ROOT / "assets/gantt-holiday-icon.webp").read_bytes()).decode("ascii")
        self.assertEqual(markup.count(f".gantt-day-holiday-icon{{background-image:url('data:image/webp;base64,{icon}'"), 1)
        self.assertIn("class='mygantt-bar'", markup)
