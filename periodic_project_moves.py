"""Identify the bars to reassign when a periodic location joins an existing project."""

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


def prepare(client, task):
    scope = _read_scope(client, task['project_id'])
    ids = sorted(row['id'] for row in scope if (link := split_notes(row['notes'])[1])
                 and link['task_id'] == task['id'])
    return {'scope': scope, 'ids': ids}
