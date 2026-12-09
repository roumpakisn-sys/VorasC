"""Optional worked duration, stored with existing placement metadata in notes."""
import math
import re

from availability_rules import as_day


LABEL = 'Πραγματικές ώρες'
_TAG = re.compile(r'\[Πραγματικές ώρες:\s*([^\]]+)\]')


def normalize(value):
    if value is None or value == '':
        return None
    hours = float(str(value).replace(',', '.'))
    if not math.isfinite(hours) or not 0 <= hours <= 24:
        raise ValueError('Οι πραγματικές ώρες πρέπει να είναι από 0 έως 24.')
    return round(hours, 2)


def split_notes(notes):
    value = None
    text = notes or ''

    def extract(match):
        nonlocal value
        try:
            value = normalize(match[1])
        except ValueError:
            return match[0]
        return ''

    clean = _TAG.sub(extract, text)
    return (clean.strip() if clean != text else text), value


def combine_notes(notes, hours):
    clean, _ = split_notes(notes)
    value = normalize(hours)
    return f'{clean.rstrip()} [{LABEL}: {value:g}]'.strip() if value is not None else clean


def group_suffix(hours):
    value = normalize(hours)
    return f'_hours_{value:g}' if value is not None else ''


def _scheduled_minutes(start, end):
    try:
        start_h, start_m = map(int, start.split(':'))
        end_h, end_m = map(int, end.split(':'))
        if not (0 <= start_h < 24 and 0 <= end_h < 24 and 0 <= start_m < 60 and 0 <= end_m < 60):
            return 0.0
        return float(((end_h * 60 + end_m) - (start_h * 60 + start_m)) % 1440)
    except (TypeError, ValueError):
        return 0.0


def _shift_time(value):
    return str(value or '').strip()[:5]


def counted_minutes(assignment):
    """Worked duration overrides scheduled duration, including an explicit zero."""
    if assignment.get('is_cancelled'):
        return 0.0
    actual = split_notes(assignment.get('notes'))[1]
    if actual is not None:
        return actual * 60
    return _scheduled_minutes(_shift_time(assignment.get('startTime')), _shift_time(assignment.get('endTime')))


def counted_hours(assignment):
    return round(counted_minutes(assignment) / 60, 2)


def shift_hours_row(assignment, work_date):
    """Normalize an active assignment for the daily or period hours lists."""
    start = _shift_time(assignment.get('startTime'))
    end = _shift_time(assignment.get('endTime'))
    notes, actual = split_notes(assignment.get('notes'))
    return {
        'date': work_date,
        'project_id': assignment.get('projectId'),
        'arrival': _shift_time(assignment.get('arrivalTime')),
        'start': start,
        'end': end,
        'hours': actual if actual is not None else _scheduled_minutes(start, end) / 60,
        'actual_hours': actual,
        'notes': notes,
        'assignment_id': assignment.get('id'),
    }


def combine_duplicate_shifts(rows):
    """Count each slot once for one employee, retaining its details."""
    groups = {}
    for row in rows:
        key = (row["date"], row["project_id"], row["start"], row["end"])
        if not (row["project_id"] and row["start"] and row["end"]):
            key = (row["assignment_id"],)
        groups.setdefault(key, []).append(row)

    combined = []
    for group in groups.values():
        if len(group) == 1:
            combined.append(group[0])
            continue
        merged = dict(group[0])
        actual = sorted({row["actual_hours"] for row in group if row["actual_hours"] is not None})
        if len(actual) == 1:
            merged.update(actual_hours=actual[0], hours=actual[0])
        elif len(actual) > 1:
            merged.update(actual_hours=None, hours=None, conflicting_hours=actual)
        merged["notes"] = " | ".join(dict.fromkeys(row["notes"] for row in group if row["notes"]))
        merged["arrival"] = " / ".join(dict.fromkeys(row["arrival"] for row in group if row["arrival"]))
        combined.append(merged)
    return combined


def monthly_employee_hours(assignments, employee_ids, year, month):
    """Use the Employee Hours rules for each employee in the selected month."""
    shifts_by_employee = {employee_id: [] for employee_id in employee_ids}
    for assignment in assignments:
        if not isinstance(assignment, dict) or assignment.get("is_cancelled"):
            continue
        employee_id = assignment.get("employeeId")
        if not employee_id or employee_id not in shifts_by_employee:
            continue
        work_date = as_day(assignment.get("date"))
        if work_date is None or (work_date.year, work_date.month) != (year, month):
            continue
        shifts_by_employee[employee_id].append(shift_hours_row(assignment, work_date))

    totals = {}
    needs_review = set()
    for employee_id, rows in shifts_by_employee.items():
        shifts = combine_duplicate_shifts(rows)
        if any(shift.get("conflicting_hours") for shift in shifts):
            needs_review.add(employee_id)
        totals[employee_id] = round(sum(
            round(shift["hours"], 2) for shift in shifts if shift["hours"] is not None
        ), 2)
    return totals, needs_review


def inputs(*, key, default=None):
    import streamlit as st

    # Keep the widget nullable even when editing a saved numeric value.
    # A numeric widget default otherwise restores itself when the user clears it.
    if key not in st.session_state:
        st.session_state[key] = normalize(default)
    return st.number_input(
        'Πραγματικές ώρες εργασίας (προαιρετικό)', min_value=0.0, max_value=24.0,
        value=None, step=0.25, format='%.2f', key=key,
        placeholder='Κενό = διάρκεια μπάρας',
        help='Σύνολο ωρών ανά εργαζόμενο και ανά ημέρα αυτής της μπάρας. '
             'Π.χ. 6,5 = 6 ώρες και 30 λεπτά. Κενό: μετρά το ωράριο της μπάρας. '
             'Το 0 μετρά ως μηδέν ώρες.',
    )
