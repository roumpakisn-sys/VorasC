"""Reassign one periodic location to an existing project name."""

import uuid

from assignment_store import AssignmentSaveError
from periodic_visits import split_notes


def _read_scope(client, project_id):
    rows = []
    while True:
        batch = (client.table('assignments').select('id,notes').eq('projectId', project_id)
                 .like('notes', '%[Περιοδική επίσκεψη:%')
                 .order('id').range(len(rows), len(rows) + 499).execute().data)
        if not isinstance(batch, list):
            raise AssignmentSaveError('Δεν φορτώθηκαν οι συνδεδεμένες μπάρες.')
        rows.extend(batch)
        if len(batch) < 500:
            return rows


def reassign(client, task, project_id, project_name):
    try:
        scope = _read_scope(client, task['project_id'])
        ids = sorted(row['id'] for row in scope if (link := split_notes(row['notes'])[1])
                     and link['task_id'] == task['id'])
    except Exception as exc:
        raise AssignmentSaveError('Δεν φορτώθηκαν οι συνδεδεμένες μπάρες.') from exc

    request_id = str(uuid.uuid4())
    params = {
        'p_request_id': request_id, 'p_task_id': str(task['id']),
        'p_expected_project': task['project_id'], 'p_expected_notes': task['record']['notes'],
        'p_target_project': project_id, 'p_target_name': project_name, 'p_scope': scope, 'p_ids': ids,
    }
    for rpc, payload in (('reassign_periodic_project', params),
                         ('assignment_write_result', {'p_request_id': request_id})):
        try:
            result = client.rpc(rpc, payload).execute().data
        except Exception as exc:
            if getattr(exc, 'code', '') == '23505':
                message = 'Υπάρχει σύγκρουση βάρδιας στο έργο της αλυσίδας. Έλεγξε τις συνδεδεμένες μπάρες.'
                if 'Periodic task already exists' in str(exc):
                    message = 'Υπάρχει ήδη η ίδια εργασία σε αυτή τη διεύθυνση για την αλυσίδα.'
                raise AssignmentSaveError(message) from exc
            continue
        if isinstance(result, dict) and result.get('request_id') == request_id:
            saved = result.get('pattern') or {}
            if saved.get('id') == task['id'] and saved.get('projectId') == project_id and sorted(result.get('ids', [])) == ids:
                return saved, set(ids)

    raise AssignmentSaveError('Η σύνδεση δεν επιβεβαιώθηκε. Ανανέωσε το πρόγραμμα και ξαναδοκίμασε.')
