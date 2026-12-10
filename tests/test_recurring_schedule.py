from datetime import date
import unittest

from greek_holidays import holiday_warnings, shift_holidays
from recurring_schedule import recurring_dates


class RecurringScheduleTests(unittest.TestCase):
    def test_weekly_series_skips_epiphany_and_resumes_on_its_weekday(self):
        days = recurring_dates('Εβδομαδιαία', date(2026, 12, 30), date(2026, 12, 31),
                               date(2027, 1, 21), [], '09:00', '11:00')
        self.assertEqual(days, [date(2027, 1, 13), date(2027, 1, 20)])

    def test_monthly_series_skips_march_25_and_resumes_at_the_next_occurrence(self):
        days = recurring_dates('Μηνιαία', date(2027, 2, 25), date(2027, 2, 25),
                               date(2027, 4, 30), [], '09:00', '11:00')
        self.assertEqual(days, [date(2027, 2, 25), date(2027, 4, 25)])

    def test_selected_days_skip_christmas_and_preserve_weekend_work(self):
        days = recurring_dates('Επιλεγμένες Μέρες Εβδομάδας', date(2026, 12, 24), date(2026, 12, 24),
                               date(2027, 1, 3), ['Παρασκευή', 5], '09:00', '11:00')
        self.assertEqual(days, [date(2027, 1, 2)])

    def test_no_overnight_spill_into_epiphany(self):
        day_before = date(2027, 1, 5)
        days = recurring_dates('Εβδομαδιαία', day_before, day_before, date(2027, 1, 12), [], '22:00', '02:00')
        self.assertEqual(days, [date(2027, 1, 12)])
        self.assertEqual(shift_holidays(day_before, '22:00', '00:00'), [])

    def test_manual_holiday_warning_only_for_new_or_moved_work(self):
        holiday = {'projectId': 'project', 'date': '2027-01-06', 'startTime': '09:00', 'endTime': '12:00'}
        warnings = holiday_warnings([], [holiday, {**holiday, 'employeeId': 'other'}])
        self.assertEqual(warnings, ['06/01/2027 · Αργία · Θεοφάνεια'])
        self.assertEqual(holiday_warnings([], [{**holiday, 'is_cancelled': True}]), [])
        self.assertEqual(holiday_warnings([holiday], [{**holiday, 'notes': 'Updated'}]), [])
