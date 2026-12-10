"""Greek public holidays and additional days used by periodic planning."""

from datetime import date, timedelta
from functools import lru_cache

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
_ADDITIONAL_EASTER_OFFSETS = {
    -48: 'Καθαρά Δευτέρα',
    -2: 'Μεγάλη Παρασκευή',
    -1: 'Μεγάλο Σάββατο',
    0: 'Κυριακή του Πάσχα',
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
def _official_holidays(year):
    holidays = {date(year, month, day): name for (month, day), name in _FIXED.items()}
    if transferred := _MAY_DAY_TRANSFERS.get(year):
        holidays.pop(date(year, 5, 1))
        holidays[transferred] = 'Εργατική Πρωτομαγιά (μεταφορά)'
    easter_monday = _orthodox_easter(year) + timedelta(days=1)
    holidays[easter_monday] = ' / '.join(filter(None, (holidays.get(easter_monday), 'Δευτέρα του Πάσχα')))
    return holidays


def official_holiday_name(day):
    return _official_holidays(day.year).get(day)


@lru_cache(maxsize=12)
def holiday_names(year):
    holidays = _official_holidays(year).copy()
    orthodox_easter = _orthodox_easter(year)
    for offset, name in _ADDITIONAL_EASTER_OFFSETS.items():
        day = orthodox_easter + timedelta(days=offset)
        holidays[day] = ' / '.join(filter(None, (holidays.get(day), name)))
    return holidays


def holiday_name(day):
    return holiday_names(day.year).get(day)


def may_day_transfer_pending(year):
    day = date(year, 5, 1)
    orthodox_easter = _orthodox_easter(year)
    return (year not in _MAY_DAY_TRANSFERS
            and (day.weekday() == 6 or -6 <= (day - orthodox_easter).days <= 1))
