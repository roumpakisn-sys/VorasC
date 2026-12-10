"""Review and delete only linked periodic visits within one calendar month."""

from collections import Counter
from dataclasses import dataclass
from datetime import date
import uuid

from assignment_store import AssignmentSaveError, serial, undo_actions
import periodic_visits as visits
from periodic_month_plan import shift_month


@dataclass(frozen=True)
class MonthDeletion:
    month: date
    request_id: str
    snapshot: list[dict]
    rows: list[dict]
    visits_by_task: Counter


def preview(client, tasks, month):
    month = month.replace(day=1)
    if client is None:
        raise AssignmentSaveError('Απαιτείται σύνδεση στη βάση για την προεπισκόπηση διαγραφής.')
    end = shift_month(month, 1)
    snapshot = []
    try:
        page = 0
        while True:
            batch = (client.table('assignments').select('*').gte('date', month.isoformat())
                     .lt('date', end.isoformat()).like('notes', '%[Περιοδική επίσκεψη:%')
                     .order('id').range(page, page + 499).execute().data)
            if not isinstance(batch, list):
                raise ValueError('Invalid assignment response')
            snapshot.extend(batch)
            if len(snapshot) > 5000:
                raise AssignmentSaveError('Η διαγραφή υποστηρίζει έως 5.000 καταχωρίσεις ανά μήνα.')
            if len(batch) < 500:
                break
            page += 500
    except AssignmentSaveError:
        raise
    except Exception as exc:
        raise AssignmentSaveError('Δεν φορτώθηκαν οι καταχωρίσεις του μήνα. Δοκιμάστε ξανά.') from exc

    projects = {task['id']: task['project_id'] for task in tasks}
    rows, occurrences = [], set()
    for row in snapshot:
        day = visits.as_day(row.get('date'))
        _, link = visits.split_notes(row.get('notes'))
        if (link and day and month <= day < end and link['task_id'] in projects
                and projects[link['task_id']] == row.get('projectId')):
            rows.append(row)
            occurrences.add((link['task_id'], day, link['visit_id']))
    return MonthDeletion(month, str(uuid.uuid4()), snapshot, rows, Counter(task for task, _, _ in occurrences))


def delete(client, approval):
    ids = {str(row['id']) for row in approval.rows}
    if client is None or not ids or len(ids) != len(approval.rows):
        raise AssignmentSaveError('Η διαγραφή χρειάζεται έγκυρη προεπισκόπηση και σύνδεση στη βάση.')
    params = {
        'p_request_id': approval.request_id, 'p_month': approval.month.isoformat(),
        'p_expected': serial(approval.snapshot), 'p_ids': sorted(ids),
    }

    def confirmed(result):
        return (isinstance(result, dict) and result.get('request_id') == approval.request_id
                and isinstance(result.get('deleted_ids'), list) and set(result['deleted_ids']) == ids
                and len(result['deleted_ids']) == len(ids))

    try:
        if confirmed(client.rpc('delete_periodic_month', params).execute().data):
            return approval.rows
    except Exception:
        # A timed-out HTTP request can still commit. Retrieve the durable receipt.
        pass
    try:
        result = client.rpc('assignment_write_result', {'p_request_id': approval.request_id}).execute().data
        if confirmed(result):
            return approval.rows
    except Exception:
        pass
    raise AssignmentSaveError('Η διαγραφή δεν επιβεβαιώθηκε. Ανοίξτε νέα προεπισκόπηση για έλεγχο του μήνα.')


def record_deletion(state, utils, rows, month, count):
    ids = {str(row['id']) for row in rows}
    state.assignments = [row for row in state.get('assignments', ()) if str(row['id']) not in ids]
    restored = [{key: value for key, value in row.items() if key != 'updated_at'} for row in rows]
    utils.add_transaction(undo_actions(restored, []))
    utils.mark_data_changed()
    utils.touch_app_sync_state()
    utils.log_activity('ΜΑΖΙΚΗ ΔΙΑΓΡΑΦΗ ΠΕΡΙΟΔΙΚΩΝ', 'assignments',
                       f'{month:%m/%Y} · {count} επισκέψεις · {len(rows)} καταχωρίσεις')
    state.skip_remote_sync_once = True
