"""Plan changes to placed bars when the linked periodic task is edited."""

from collections import defaultdict
import uuid

from assignment_policy import EDIT_FIELDS, needs_validation, validate_changes
from assignment_store import AssignmentSaveError, confirmed_result, load_context, preserve_ids, serial
import config
from gantt_bar_identity import bar_fields
import periodic_visits as visits
import placement_company
import placement_details
import placement_hours


def changes_for_bars(before, after):
    old, new = (task.get('placement_defaults', {}) for task in (before, after))
    fields = {}
    hours = new.get('start_time'), new.get('end_time')
    if all(hours) and hours != (old.get('start_time'), old.get('end_time')):
        fields.update(startTime=hours[0], endTime=hours[1])
    if new.get('arrival_time') != old.get('arrival_time'):
        fields['arrivalTime'] = new.get('arrival_time', '')
    if bool(new.get('is_general')) != bool(old.get('is_general')):
        fields['is_general'] = bool(new.get('is_general'))
    if (color := new.get('color')) in config.BASIC_COLORS and color != old.get('color'):
        fields.update(colorName=color, colorHex=config.BASIC_COLORS[color])

    crew = new.get('employee_ids', [])
    upgrade = {'fields': fields}
    if set(crew) != set(old.get('employee_ids', [])):
        upgrade['crew'] = list(dict.fromkeys(crew)) or ['']
    if new.get('company', '') != old.get('company', ''):
        upgrade['company'] = new.get('company', '')
    if visits.task_address(before) != visits.task_address(after):
        upgrade['address'] = visits.task_address(after)
    return upgrade if fields or len(upgrade) > 1 else {}


def _edited_notes(row, original_address, changes):
    notes = row.get('notes') or ''
    if 'address' in changes:
        _, details = placement_details.split_notes(notes)
        if changes['address'] or details['address'] == original_address:
            details['address'] = changes['address']
            notes = placement_details.combine_notes(notes, details)
    if 'company' in changes:
        notes = placement_company.combine_notes(notes, changes['company'])
    return notes


def _edited_crew(rows, crew):
    current = {row.get('employeeId') or '': row for row in rows}
    added_notes, _ = placement_hours.split_notes(rows[0].get('notes'))
    proposed = [
        dict(current[worker]) if worker in current else {
            **rows[0], 'id': str(uuid.uuid4()), 'employeeId': worker, 'notes': added_notes,
        }
        for worker in crew
    ]
    return preserve_ids(rows, proposed)


def plan(task, scope, changes):
    groups = defaultdict(list)
    for row in scope:
        _, link = visits.split_notes(row.get('notes'))
        if not link or link['task_id'] != task['id'] or row['projectId'] != task['project_id'] or row.get('is_cancelled'):
            continue
        key = bar_fields(row, visits.as_day(row['date']), None)['Key']
        groups[key].append(row)

    before, after = [], []
    count = 0
    for rows in groups.values():
        members = _edited_crew(rows, changes['crew']) if 'crew' in changes else rows
        proposed = [{**row, **changes['fields'],
                     'notes': _edited_notes(row, visits.task_address(task), changes)} for row in members]
        if {row['id']: row for row in rows} == {row['id']: row for row in proposed}:
            continue
        before.extend(rows)
        after.extend(proposed)
        count += 1
    return before, after, count


def _read_scope(client, project_id, first):
    rows = []
    while True:
        query = (client.table('assignments').select('*').eq('projectId', project_id)
                 .like('notes', '%[Περιοδική επίσκεψη:%').or_('is_cancelled.is.null,is_cancelled.eq.false'))
        if first is not None:
            query = query.gte('date', first.isoformat())
        page = query.order('id').range(len(rows), len(rows) + 499).execute().data
        if not isinstance(page, list):
            raise AssignmentSaveError('Δεν φορτώθηκαν οι συνδεδεμένες μπάρες.')
        rows.extend(page)
        if len(page) < 500:
            return rows


def save(client, task, record, changes, first):
    try:
        scope = _read_scope(client, task['project_id'], first)
        before, after, count = plan(task, scope, changes)
        previous = {row['id']: row for row in before}
        changed = [row for row in after if needs_validation(previous.get(row['id']), row)]
        context = load_context(client, changed)
        if errors := validate_changes(before, after, context):
            raise AssignmentSaveError('Δεν έγινε αποθήκευση. ' + ' · '.join(errors[:5]))
    except AssignmentSaveError:
        raise
    except Exception as exc:
        raise AssignmentSaveError('Δεν ολοκληρώθηκε ο έλεγχος των συνδεδεμένων μπαρών.') from exc

    request_id = str(uuid.uuid4())
    params = {
        'p_request_id': request_id, 'p_task_id': str(task['id']),
        'p_expected_notes': task['record']['notes'], 'p_notes': record['notes'],
        'p_from': serial(first), 'p_scope': scope, 'p_ids': list(previous),
        'p_records': [{k: serial(v) for k, v in row.items() if k in ('id', *EDIT_FIELDS)} for row in after],
        'p_context': context if changed else None,
    }
    wanted_deleted = set(previous) - {row['id'] for row in after}
    for rpc, payload in (('save_periodic_edit', params), ('assignment_write_result', {'p_request_id': request_id})):
        try:
            result = client.rpc(rpc, payload).execute().data
        except Exception:
            continue
        if (confirmed_result(result, request_id, after)
                and set(result.get('deleted_ids', [])) == wanted_deleted
                and (result.get('pattern') or {}).get('notes') == record['notes']):
            return before, result['rows'], count, result['pattern']
    raise AssignmentSaveError('Η αποθήκευση δεν επιβεβαιώθηκε. Ανανέωσε το πρόγραμμα και έλεγξε τις μπάρες.')
