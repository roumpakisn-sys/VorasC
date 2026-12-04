"""Readable before/after audit details for confirmed Gantt saves."""
from datetime import date
import json
from uuid import UUID

import placement_company
import placement_details
import placement_roles
import placement_hours
import periodic_visits
import placement_confirmation


HISTORY_PREFIX = "[gantt-history:v1]"


def _change_lines(before, after, employees, projects):
    employee_names = {str(r['id']): r.get('name') for r in employees}
    project_names = {str(r['id']): r.get('name') for r in projects}

    def name(value, names, empty):
        return str(names.get(str(value)) or value or empty)

    def day(value):
        text = str(value or '').split('T')[0]
        try:
            return date.fromisoformat(text).strftime('%d/%m/%Y')
        except ValueError:
            return text

    def clock(value):
        return str(value or '')[:5]

    def fields(row):
        notes, roles = placement_roles.split_notes(row.get('notes'))
        notes, details = placement_details.split_notes(notes)
        notes, company = placement_company.split_notes(notes)
        notes, actual_hours = placement_hours.split_notes(notes)
        notes, visit = periodic_visits.split_notes(notes)
        notes, pending = placement_confirmation.split_notes(notes)
        return {
            'Εργαζόμενος': name(row.get('employeeId'), employee_names, 'Χωρίς προσωπικό'),
            'Έργο': name(row.get('projectId'), project_names, 'Άγνωστο έργο'),
            'Ημερομηνία': day(row.get('date')),
            'Έναρξη': clock(row.get('startTime')),
            'Λήξη': clock(row.get('endTime')),
            'Προσέλευση': clock(row.get('arrivalTime')),
            'Χρώμα': row.get('colorName') or '',
            'Κωδικός χρώματος': row.get('colorHex') or '',
            'Ακύρωση': 'Ναι' if row.get('is_cancelled') else 'Όχι',
            'Αιτία ακύρωσης': row.get('cancel_reason') or '',
            'Γενικός καθαρισμός': 'Ναι' if row.get('is_general') else 'Όχι',
            'Επαναλαμβανόμενη σειρά': row.get('recurring_id') or '',
            'Παρατηρήσεις': notes,
            'Εταιρεία υαλοπινάκων': placement_company.COMPANIES.get(company, ''),
            'Επιβεβαίωση πελάτη': placement_confirmation.PENDING_LABEL if pending is not None else '',
            'Επανεπικοινωνία': day(pending),
            'Περιοδική εργασία': visit['name'] if visit else '',
            'Πραγματικές ώρες': f'{actual_hours:g}' if actual_hours is not None else '',
            **{label: roles[key] for key, label in placement_roles.LABELS.items()},
            **{label: details[key] for key, label in placement_details.LABELS.items()},
        }

    def heading(values):
        return (f"{values['Έργο']} — {values['Εργαζόμενος']} "
                f"({values['Ημερομηνία']}, {values['Έναρξη']}–{values['Λήξη']})")

    def snapshot(action, values):
        extra = [f'{key}: {value}' for key, value in list(values.items())[5:]
                 if value and value != 'Όχι']
        return f'{action}: {heading(values)}' + ('; ' + '; '.join(extra) if extra else '')

    old_by_id = {str(row['id']): row for row in before}
    new_ids = {str(row['id']) for row in after}
    lines = []
    for row in after:
        old = old_by_id.get(str(row['id']))
        current = fields(row)
        if old is None:
            lines.append((str(row['id']), snapshot('Προσθήκη', current)))
            continue
        previous = fields(old)
        changes = []
        for key, value in current.items():
            if value == previous[key]:
                continue
            if key == 'Επιβεβαίωση πελάτη' and not value and not row.get('is_cancelled'):
                value = 'Επιβεβαιώθηκε'
            changes.append(f'{key}: {previous[key] or "(κενό)"} → {value or "(κενό)"}')
        if changes:
            lines.append((str(row['id']), f'Αλλαγή: {heading(previous)}; ' + '; '.join(changes)))
    for row in before:
        if str(row['id']) not in new_ids:
            lines.append((str(row['id']), snapshot('Αφαίρεση', fields(row))))
    return lines


def _summarize(lines):
    return ' | '.join(text for _, text in lines) or 'Χωρίς αλλαγές στα στοιχεία των βαρδιών'


def format_assignment_changes(before, after, employees=(), projects=()):
    return _summarize(_change_lines(before, after, employees, projects))


def format_bar_activity(before, after, employees=(), projects=()):
    """Store the old and new bar memberships with each audit entry."""
    from gantt_bar_identity import bar_fields

    lines = _change_lines(before, after, employees, projects)
    if not lines:
        return _summarize(lines)

    project_map = {row["id"]: row for row in projects}
    groups = {}
    members = {}
    for row in (*before, *after):
        day = str(row.get("date") or "")[:10]
        try:
            key = bar_fields(row, day, project_map.get(row.get("projectId")))["Key"]
        except (ValueError, KeyError, TypeError, AttributeError):
            return _summarize(lines)
        group = groups.setdefault(key, len(groups))
        members.setdefault(str(row["id"]), set()).add(group)

    payload = {"members": {key: sorted(memberships) for key, memberships in members.items()}, "changes": lines}
    index = "".join(f"|{key}|" for key in members)
    return HISTORY_PREFIX + index + "\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def decode_bar_activity(details):
    if not isinstance(details, str) or not details.startswith(HISTORY_PREFIX):
        return None
    try:
        entry = json.loads(details.partition("\n")[2])
    except ValueError:
        return None
    if isinstance(entry, dict) and isinstance(entry.get("members"), dict) and isinstance(entry.get("changes"), list):
        return entry
    return None


def activity_summary(details):
    entry = decode_bar_activity(details)
    return _summarize(entry["changes"]) if entry else details


def bar_activity_lines(details, assignment_ids):
    entry = decode_bar_activity(details)
    if not entry:
        return []
    members = entry["members"]
    selected_groups = {group for key in assignment_ids for group in members.get(key, ())}
    return [line for key, line in entry["changes"] if selected_groups.intersection(members.get(key, ()))]


def fetch_bar_activity(client, assignment_ids, *, limit=25):
    """Read history only on request, and only for exact assignment UUIDs."""
    ids = set()
    for key in assignment_ids:
        try:
            ids.add(str(UUID(str(key))))
        except ValueError:
            continue
    results = {}
    ids = sorted(ids)
    for offset in range(0, len(ids), 40):
        terms = ",".join(f"details.like.*|{key}|*" for key in ids[offset:offset + 40])
        rows = (client.table("activity_logs").select("id,timestamp,username,details")
                .eq("action_type", "ΑΠΟΘΗΚΕΥΣΗ GANTT").eq("table_name", "assignments")
                .or_(terms).order("timestamp", desc=True).limit(limit).execute().data or [])
        for row in rows:
            if lines := bar_activity_lines(row["details"], ids):
                results[row["id"]] = {**row, "changes": lines}
    return sorted(results.values(), key=lambda row: row["timestamp"], reverse=True)[:limit]
