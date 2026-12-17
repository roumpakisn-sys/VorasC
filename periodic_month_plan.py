"""Prepare proposed periodic visits without writing assignments or rendering the Gantt."""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
import uuid

from assignment_policy import assess_assignment, interval
from assignment_store import load_recurring_context
from config import BASIC_COLORS
from greek_holidays import holiday_name
import periodic_visits as visits
import placement_company
import placement_details


@dataclass(frozen=True)
class Proposal:
    task_id: str
    preferred_day: date
    day: date
    rows: tuple[dict, ...]
    explanation: str = ''


def shift_month(day, months):
    return visits._month_start(day.year * 12 + day.month - 1 + months)


def active_tasks(tasks, month):
    return [task for task in tasks if task.get('active', True) and visits.period_bounds(task, month)]


def read_visits(client, tasks, month):
    """Fetch the relevant projects in bounded pages, including adjacent visits."""
    project_ids = sorted({task['project_id'] for task in tasks})
    if not project_ids:
        return []
    start = min(shift_month(month, -task['period_months'] - 1) for task in tasks)
    end = max(shift_month(visits.period_bounds(task, month)[1], 1) for task in tasks)
    rows = []
    for offset in range(0, len(project_ids), 50):
        projects = project_ids[offset:offset + 50]
        page = 0
        while True:
            batch = (client.table('assignments').select(
                'id,employeeId,projectId,date,startTime,endTime,arrivalTime,colorName,colorHex,notes,is_cancelled,is_general'
            ).in_('projectId', projects).like('notes', '%[Περιοδική επίσκεψη:%')
                     .gte('date', start.isoformat()).lt('date', end.isoformat())
                     .order('id').range(page, page + 499).execute().data)
            if not isinstance(batch, list):
                raise ValueError('Δεν φορτώθηκαν οι υπάρχουσες επισκέψεις.')
            rows.extend(batch)
            if len(batch) < 500:
                break
            page += 500
    return rows


def read_task_versions(client, tasks):
    task_ids = [task['id'] for task in tasks]
    versions = {}
    for offset in range(0, len(task_ids), 50):
        batch = (client.table('recurring_patterns').select('id,notes,projectId,type,startDate')
                 .in_('id', task_ids[offset:offset + 50]).execute().data)
        if not isinstance(batch, list):
            raise ValueError('Δεν φορτώθηκαν οι ρυθμίσεις περιοδικών εργασιών.')
        versions.update(task_versions(batch))
    return versions


def task_versions(records):
    return {record['id']: (record.get('notes'), record.get('projectId'), record.get('type'),
                           visits.as_day(record.get('startDate'))) for record in records}


def linked_rows(tasks, assignments):
    projects = {task['id']: task['project_id'] for task in tasks}
    project_ids = set(projects.values())
    by_task = defaultdict(list)
    for row in assignments:
        if row.get('projectId') not in project_ids:
            continue
        _, link = visits.split_notes(row.get('notes'))
        if link and projects.get(link['task_id']) == row['projectId']:
            by_task[link['task_id']].append(row)
    return by_task


def visit_snapshot(tasks, assignments):
    return {
        row['id']: (task_id, visits.as_day(row['date']), row.get('employeeId'), row.get('startTime'),
                    row.get('endTime'), row.get('arrivalTime'), row.get('is_cancelled'),
                    row.get('colorName'), row.get('colorHex'), row.get('is_general'), row.get('notes'))
        for task_id, rows in linked_rows(tasks, assignments).items() for row in rows
    }


class Availability:
    def __init__(self, context):
        self.employees = {str(row['id']): row for row in context['employees']}
        self.shifts = defaultdict(list)
        self.leaves = defaultdict(list)
        self.rules = defaultdict(list)
        for row in context['leaves']:
            self.leaves[str(row['employeeId'])].append(row)
        for row in context['rules']:
            self.rules[str(row['employee_id'])].append(row)
        self.add(context['assignments'])

    def add(self, rows):
        for row in rows:
            if row.get('employeeId') and not row.get('is_cancelled'):
                self.shifts[str(row['employeeId'])].append(row)

    def conflicts(self, rows):
        pending = defaultdict(list)
        reasons = []
        for row in rows:
            employee_id = str(row.get('employeeId') or '')
            employee = self.employees.get(employee_id)
            name = employee.get('name', employee_id) if employee else employee_id
            if not employee_id:
                reasons.append('Λείπει προσωπικό από την επίσκεψη αναφοράς')
                continue
            others = self.shifts[employee_id] + pending[employee_id]
            ok, reason = assess_assignment(row, others, self.leaves[employee_id],
                                           [employee] if employee else [], self.rules[employee_id])
            if ok:
                start, end = interval(row)
                for other in others:
                    other_start, other_end = interval(other)
                    if start < other_end and other_start < end:
                        ok, reason = False, f'Επικάλυψη με βάρδια {other_start:%H:%M}–{other_end:%H:%M}'
                        break
            if not ok:
                reasons.append(f'{name} · {reason}')
            pending[employee_id].append(row)
        return list(dict.fromkeys(reasons))


def validate_batch(rows, context):
    """Use the same strict overlap check against the atomic writer's fresh snapshot."""
    availability = Availability(context)
    problems = []
    for row in rows:
        reasons = availability.conflicts([row])
        if not reasons and (closed := _nonworking_day((interval(row)[1] - timedelta(microseconds=1)).date())):
            reasons.append(closed)
        if start_closed := _nonworking_day(row['date']):
            reasons.append(start_closed)
        problems.extend(f"{row['date']:%d/%m/%Y} · {reason}" for reason in reasons)
        availability.add([row])
    return list(dict.fromkeys(problems))


def _nonworking_day(day):
    if name := holiday_name(day):
        return f'Αργία · {name}'
    return 'Σαββατοκύριακο' if day.weekday() >= 5 else ''


def _with_latest_hours(source_rows, latest_rows):
    """Keep the reference crew, applying the latest hours for each worker."""
    time_fields = ('startTime', 'endTime', 'arrivalTime')
    latest_by_employee = defaultdict(list)
    for row in sorted(latest_rows, key=lambda row: (str(row.get('startTime')), row['id'])):
        times = tuple(row.get(field) for field in time_fields)
        employee_times = latest_by_employee[row.get('employeeId')]
        if times not in employee_times:
            employee_times.append(times)
    common_times = Counter(times for blocks in latest_by_employee.values() for times in blocks).most_common(1)[0][0]

    reference_by_employee = defaultdict(list)
    for row in sorted(source_rows, key=lambda row: (str(row.get('startTime')), row['id'])):
        reference_by_employee[row.get('employeeId')].append(row)
    return [
        {**reference[min(index, len(reference) - 1)], **dict(zip(time_fields, times))}
        for employee_id, reference in reference_by_employee.items()
        for index, times in enumerate(latest_by_employee.get(employee_id) or [common_times])
    ]


def _spacing(task):
    minimum, maximum = task.get('min_gap_days', 0), task.get('max_gap_days', 0)
    if task['period_months'] == 1 and task['visit_target'] == 2:
        return max(11, minimum), min(maximum or 19, 19), 15
    return max(1, minimum), maximum, 0


def _choose(options, fixed_days, spacing):
    """Keep the most visits, then favor the previous dates and the ideal interval."""
    minimum, maximum, ideal = spacing
    states = {(None, None): (0, ())}

    def cost(first, second):
        if first is None or second is None:
            return 0
        gap = (second - first).days
        if gap < minimum or (maximum and gap > maximum):
            return None
        return 2 * abs(gap - ideal) if ideal else 0

    def score(state):
        return -len(state[1]), state[0]

    for slot, candidates in enumerate(options):
        updated = dict(states)
        for proposal in candidates:
            day = proposal.day
            index = bisect_left(fixed_days, day)
            previous = fixed_days[index - 1] if index else None
            for (last, _), (running_cost, selected) in states.items():
                if last is not None and last >= day:
                    continue
                if last == day - timedelta(days=1) and any(
                    before['employeeId'] == after['employeeId'] and interval(before)[1] > interval(after)[0]
                    for before in selected[-1].rows for after in proposal.rows
                ):
                    continue
                gap_cost = cost(previous if last is None or (previous and previous > last) else last, day)
                if gap_cost is None:
                    continue
                if last is not None and previous and previous > last:
                    after_last = fixed_days[bisect_left(fixed_days, last)]
                    bridge = cost(last, after_last)
                    if bridge is None:
                        continue
                    gap_cost += bridge
                distance = abs((day - proposal.preferred_day).days)
                entry = running_cost + gap_cost + distance, (*selected, proposal)
                key = (day, slot)
                if key not in updated or score(entry) < score(updated[key]):
                    updated[key] = entry
        states = updated

    viable = []
    for (last, _), (running_cost, selected) in states.items():
        index = bisect_left(fixed_days, last) if last else len(fixed_days)
        following = fixed_days[index] if index < len(fixed_days) else None
        final_cost = cost(last, following)
        if final_cost is not None:
            viable.append((running_cost + final_cost, selected))
    return min(viable, key=score)[1]


def _template_rows(task, source_rows, day, visit_id):
    link = {'task_id': task['id'], 'visit_id': str(visit_id), 'name': task['name']}
    fields = ('employeeId', 'arrivalTime', 'startTime', 'endTime', 'colorName', 'colorHex', 'is_general')
    defaults = task.get('placement_defaults', {})
    overrides = {}
    if (color := defaults.get('color')) in BASIC_COLORS:
        overrides.update(colorName=color, colorHex=BASIC_COLORS[color])
    if arrival := defaults.get('arrival_time'):
        overrides['arrivalTime'] = arrival
    if 'is_general' in defaults:
        overrides['is_general'] = bool(defaults['is_general'])
    result = []
    # Stable IDs protect the same visit slot against concurrent planning/retries.
    for position, row in enumerate(sorted(source_rows, key=lambda item: item['id'])):
        _, details = placement_details.split_notes(row.get('notes'))
        details = placement_details.with_address(details, visits.task_address(task))
        _, company = placement_company.split_notes(row.get('notes'))
        notes = placement_details.combine_notes('', details)
        notes = visits.combine_notes(placement_company.combine_notes(notes, company), link)
        result.append({
            **{field: row[field] for field in fields if field in row},
            **overrides,
            'id': str(visit_id if position == 0 else uuid.uuid5(visit_id, str(position))),
            'projectId': task['project_id'], 'date': day, 'notes': notes, 'is_cancelled': False,
        })
    return tuple(result)


def _reference_visits(task, rows, month):
    previous = shift_month(month, -1)
    templates = visits._scheduled_visits(task, rows, previous, month)
    if templates or task['period_months'] == 1:
        return templates
    cycle = shift_month(month, -task['period_months'])
    return visits._scheduled_visits(task, rows, cycle, shift_month(cycle, 1))


def propose(tasks, assignments, month, today, context):
    by_task = linked_rows(tasks, assignments)
    availability = Availability(context)
    end = shift_month(month, 1)
    calendar = (month + timedelta(days=i) for i in range((end - month).days))
    weekdays = [day for day in calendar if day >= today and not _nonworking_day(day)]
    proposed, notices = [], []
    for task in tasks:
        rows = by_task[task['id']]
        bounds = visits.period_bounds(task, month)
        remaining = visits.target_for_period(task, bounds) - len(visits.count_visits(task, rows, month))
        if remaining <= 0:
            continue
        templates = _reference_visits(task, rows, month)
        if not templates:
            if task['period_months'] == 1:
                notices.append((task['id'], 'Χρειάζεται επίσκεψη αναφοράς από τον προηγούμενο μήνα.'))
            continue
        # Earlier placements already saved in the target month can refine the hours.
        history = visits._scheduled_visits(task, rows, month, end)
        history_days = [day for (day, _), _ in history]
        fixed_days = sorted({day for row in rows if not row.get('is_cancelled')
                             and (day := visits.as_day(row['date'])) is not None})
        days = [day for day in weekdays if day not in fixed_days]
        if not days:
            notices.append((task['id'], 'Δεν απομένουν εργάσιμες ημερομηνίες στον μήνα.'))
            continue
        preferred = [(month.replace(day=min(old_day.day, (end - month).days)), group)
                     for (old_day, _), group in templates]
        intended = remaining if task['period_months'] == 1 else min(remaining, len(preferred))
        slots = min(intended, len(days))
        existing = [day for day in fixed_days if month <= day < end]
        for day in existing:
            if preferred:
                preferred.remove(min(preferred, key=lambda item: abs((item[0] - day).days)))
        while len(preferred) < slots:
            base, group = preferred[-1] if preferred else (month, templates[-1][1])
            preferred.append((min(base + timedelta(days=15), end - timedelta(days=1)), group))
        occupied = {str(row['id']) for row in rows}
        alternatives, failures = [], []
        next_slot = 0
        for preferred_day, source_rows in preferred[:slots]:
            while True:
                visit_id = uuid.uuid5(uuid.UUID(task['id']), f"staffpro-month-plan:{bounds[0]}:{next_slot}")
                next_slot += 1
                if str(visit_id) not in occupied:
                    break
            options, blocked = [], {}
            hours_by_visit = {}
            for day in days:
                latest_index = bisect_left(history_days, day) - 1
                if latest_index not in hours_by_visit:
                    hours_by_visit[latest_index] = (
                        _with_latest_hours(source_rows, history[latest_index][1]) if latest_index >= 0 else source_rows
                    )
                candidate = _template_rows(task, hours_by_visit[latest_index], day, visit_id)
                reasons = availability.conflicts(candidate)
                if not reasons:
                    reasons = list(dict.fromkeys(
                        f'Η βάρδια συνεχίζεται σε μη εργάσιμη ημέρα · {closed}' for row in candidate
                        if (closed := _nonworking_day((interval(row)[1] - timedelta(microseconds=1)).date()))
                    ))
                if reasons:
                    blocked[day] = reasons
                else:
                    options.append((day, candidate))
            if blocked:
                closest = min(blocked, key=lambda day: abs((day - preferred_day).days))
                failures.extend(blocked[closest])
            explanation = _nonworking_day(preferred_day) or ' · '.join(blocked.get(preferred_day, []))
            alternatives.append([Proposal(task['id'], preferred_day, day, candidate,
                                           explanation or ('Απόσταση επισκέψεων / διαθεσιμότητα'
                                                           if day != preferred_day else ''))
                                 for day, candidate in options])
        selected = _choose(alternatives, fixed_days, _spacing(task))
        proposed.extend(selected)
        for proposal in selected:
            availability.add(proposal.rows)
        if len(selected) < intended:
            details = ' · '.join(list(dict.fromkeys(failures))[:3])
            notices.append((task['id'], f'Εκκρεμούν {intended - len(selected)} επισκέψεις. '
                            + (details or 'Δεν βρέθηκε ημερομηνία μέσα στα όρια απόστασης.')))
    return proposed, notices


def preview(client, tasks, month, today):
    assignments = read_visits(client, tasks, month)
    by_task = linked_rows(tasks, assignments)
    employees = set()
    for task in tasks:
        for _, group in _reference_visits(task, by_task[task['id']], month):
            employees.update(row['employeeId'] for row in group if row.get('employeeId'))
    context = load_recurring_context(client, employees, month, shift_month(month, 1))
    proposals, notices = propose(tasks, assignments, month, today, context)
    return proposals, notices, visit_snapshot(tasks, assignments)
