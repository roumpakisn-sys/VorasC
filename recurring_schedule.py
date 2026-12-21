"""Dates shared by the recurring series editor and automatic extensions."""

from calendar import monthrange
from datetime import timedelta

from availability_rules import as_day
import placement_details

DAY_NAMES = ('Δευτέρα', 'Τρίτη', 'Τετάρτη', 'Πέμπτη', 'Παρασκευή', 'Σάββατο', 'Κυριακή')


def series_notes(text, address, original=''):
    """Keep the other placement metadata when editing the two visible inputs."""
    _, details = placement_details.split_notes(original)
    _, opponent = placement_details.split_match_link(original)
    details['address'] = address.strip()
    notes = placement_details.combine_notes(text, details)
    return placement_details.with_match_link(notes, opponent) if opponent else notes


def address_changes(pattern, assignments, address, today):
    """Only update active occurrences that still inherit the series address."""
    _, defaults = placement_details.split_notes(pattern.get('notes'))
    first = max(today, as_day(pattern.get('startDate')) or today)
    for row in assignments:
        if (row.get('recurring_id') != pattern['id'] or row.get('projectId') != pattern['projectId']
                or row.get('is_cancelled')):
            continue
        day = as_day(row.get('date'))
        if day is None or day < first:
            continue
        _, details = placement_details.split_notes(row.get('notes'))
        if details['address'] != defaults['address'] or details['address'] == address.strip():
            continue
        details['address'] = address.strip()
        yield row, {**row, 'notes': placement_details.combine_notes(row.get('notes'), details)}


def recurring_dates(frequency, anchor, first, last, weekdays):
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
    return list(dates)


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
