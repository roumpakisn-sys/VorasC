"""Greek calendar holidays used by the scheduling flows."""

from datetime import date, timedelta
from functools import lru_cache

from availability_rules import as_day, mins

_FIXED = {
    (1, 1): 'Πρωτοχρονιά',
    (1, 6): 'Θεοφάνεια',
    (3, 25): '25η Μαρτίου',
    (5, 1): 'Εργατική Πρωτομαγιά',
    (8, 15): 'Κοίμηση της Θεοτόκου',
    (10, 28): '28η Οκτωβρίου',
    (12, 25): 'Χριστούγεννα',
    (12, 26): 'Δεύτερη ημέρα Χριστουγέννων',
}
_EASTER_OFFSETS = {
    -48: 'Καθαρά Δευτέρα',
    -2: 'Μεγάλη Παρασκευή',
    -1: 'Μεγάλο Σάββατο',
    0: 'Κυριακή του Πάσχα',
    1: 'Δευτέρα του Πάσχα',
    50: 'Αγίου Πνεύματος',
}
# Published May Day transfers are set by ministerial decision.
_MAY_DAY_TRANSFERS = {
    2021: date(2021, 5, 4),
    2022: date(2022, 5, 2),
    2024: date(2024, 5, 7),  # ΦΕΚ Β' 1406/04.03.2024
}


def _orthodox_easter(year):
    """Julian computus (Meeus), converted to the Gregorian calendar."""
    full_moon = (19 * (year % 19) + 15) % 30
    sunday_offset = (2 * (year % 4) + 4 * (year % 7) - full_moon + 34) % 7
    month, day_index = divmod(full_moon + sunday_offset + 114, 31)
    julian_date = date(year, month, day_index + 1)
    # Easter is always after February, when the year's leap-day offset applies.
    gregorian_offset = year // 100 - year // 400 - 2
    return julian_date + timedelta(days=gregorian_offset)


@lru_cache(maxsize=12)
def holiday_names(year):
    holidays = {date(year, month, day): name for (month, day), name in _FIXED.items()}
    if transferred := _MAY_DAY_TRANSFERS.get(year):
        holidays.pop(date(year, 5, 1))
        holidays[transferred] = 'Εργατική Πρωτομαγιά (μεταφορά)'
    orthodox_easter = _orthodox_easter(year)
    for offset, name in _EASTER_OFFSETS.items():
        day = orthodox_easter + timedelta(days=offset)
        holidays[day] = ' / '.join(filter(None, (holidays.get(day), name)))
    return holidays


def holiday_name(day):
    return holiday_names(day.year).get(day)


def shift_holidays(day, start_time, end_time):
    day = as_day(day)
    if day is None:
        return []
    start, end = mins(start_time), mins(end_time)
    dates = [day]
    if start is not None and end is not None and 0 < end < start:
        dates.append(day + timedelta(days=1))
    return [(shift_day, name) for shift_day in dates if (name := holiday_name(shift_day))]


def holiday_warnings(before, after):
    """Warn when a manual change adds work on a holiday."""
    def affected(rows):
        return {
            (row.get('projectId'), day, name)
            for row in rows if not row.get('is_cancelled')
            for day, name in shift_holidays(row.get('date'), row.get('startTime'), row.get('endTime'))
        }

    new_dates = {(day, name) for _, day, name in affected(after) - affected(before)}
    return [f'{day:%d/%m/%Y} · Αργία · {name}' for day, name in sorted(new_dates)]


def may_day_transfer_pending(year):
    day = date(year, 5, 1)
    orthodox_easter = _orthodox_easter(year)
    return (year not in _MAY_DAY_TRANSFERS
            and (day.weekday() == 6 or -6 <= (day - orthodox_easter).days <= 1))
