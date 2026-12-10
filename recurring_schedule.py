"""Dates shared by the recurring series editor and automatic extensions."""

from calendar import monthrange
from datetime import timedelta

from greek_holidays import shift_holidays


DAY_NAMES = ('Δευτέρα', 'Τρίτη', 'Τετάρτη', 'Πέμπτη', 'Παρασκευή', 'Σάββατο', 'Κυριακή')


def recurring_dates(frequency, anchor, first, last, weekdays, start_time, end_time):
    cursor = max(anchor, first)
    if frequency == 'Εβδομαδιαία':
        cursor += timedelta(days=(anchor - cursor).days % 7)
        dates = (cursor + timedelta(days=i) for i in range(0, (last - cursor).days + 1, 7))
    elif frequency == 'Μηνιαία':
        dates = _monthly_dates(anchor, cursor, last)
    elif frequency == 'Επιλεγμένες Μέρες Εβδομάδας':
        selected = set(weekdays or ())
        days = (cursor + timedelta(days=i) for i in range((last - cursor).days + 1))
        dates = (day for day in days if day.weekday() in selected or DAY_NAMES[day.weekday()] in selected)
    else:
        return []
    return [day for day in dates if not shift_holidays(day, start_time, end_time)]


def _monthly_dates(anchor, first, last):
    month = anchor.replace(day=1)
    day_of_month = anchor.day
    while month <= last:
        days_in_month = monthrange(month.year, month.month)[1]
        day_of_month = min(day_of_month, days_in_month)
        day = month.replace(day=day_of_month)
        if first <= day <= last:
            yield day
        if (last - month).days < days_in_month:
            break
        month += timedelta(days=days_in_month)
