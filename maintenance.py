"""Read-only review of possible duplicates; never delete or merge by inference.

An assignment ID can be referenced by attendance/history, and an identical
project name is not proof of an identical site. Automatic maintenance must
never rewrite IDs, delete rows, or replace the session's confirmed snapshot.
"""
from collections import defaultdict

from availability_rules import as_day, mins
import placement_details


def _id(value):
    return str(value) if value is not None else ""


def _time_label(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _address(notes):
    return placement_details.split_notes(notes if isinstance(notes, str) else "")[1]["address"]


def duplicate_active_slots(assignments):
    """Report distinct active, staffed IDs sharing the database's slot identity.

    Cancelled history, empty bars, and a repeated copy of the same ID are not
    active duplicate assignments. Different notes never justify deletion.
    """
    slots = defaultdict(dict)
    for row in assignments:
        if not isinstance(row, dict) or row.get("is_cancelled"):
            continue
        row_id, project, employee = (_id(row.get(key)) for key in ("id", "projectId", "employeeId"))
        day = as_day(row.get("date"))
        start, end = (mins(value.strip() if isinstance(value, str) else value)
                      for value in (row.get("startTime"), row.get("endTime")))
        if not all(value.strip() for value in (row_id, project, employee)):
            continue
        if day is None or start is None or end is None or start == end:
            continue
        slots[(day, project, employee, start, end)][row_id] = row.get("notes")
    duplicates = sorted((slot, entries) for slot, entries in slots.items() if len(entries) > 1)
    return [
        {"date": day, "project_id": project, "employee_id": employee,
         "start": _time_label(start), "end": _time_label(end),
         "ids": tuple(sorted(entries)),
         "addresses": tuple(sorted({_address(notes) for notes in entries.values()} - {""}))}
        for (day, project, employee, start, end), entries in duplicates
    ]


def homonymous_projects(projects):
    """Same normalized name, different project IDs: candidates for review only."""
    groups = defaultdict(dict)
    for row in projects:
        if not isinstance(row, dict):
            continue
        project_id = _id(row.get("id"))
        name = str(row.get("name") or "").strip()
        if project_id.strip() and name:
            groups[name.casefold()][project_id] = name
    return [
        tuple({"id": project_id, "name": name} for project_id, name in sorted(entries.items()))
        for _, entries in sorted(groups.items()) if len(entries) > 1
    ]


def project_review_rows(project_groups, assignments, patterns):
    """Show references and known addresses without changing any of them."""
    candidates = {project["id"] for group in project_groups for project in group}
    active, cancelled, series = defaultdict(set), defaultdict(set), defaultdict(set)
    addresses = defaultdict(set)
    for row in assignments:
        if not isinstance(row, dict):
            continue
        project_id = _id(row.get("projectId"))
        if project_id not in candidates:
            continue
        if row_id := _id(row.get("id")):
            (cancelled if row.get("is_cancelled") else active)[project_id].add(row_id)
        if address := _address(row.get("notes")):
            addresses[project_id].add(address)

    from periodic_visits import get_targets, task_address
    targets = []
    for pattern in patterns:
        if not isinstance(pattern, dict):
            continue
        project_id = _id(pattern.get("projectId"))
        if project_id not in candidates:
            continue
        if (pattern_id := _id(pattern.get("id"))).strip():
            series[project_id].add(pattern_id)
            targets.append(pattern)
    for task in get_targets(targets):
        if address := task_address(task):
            addresses[_id(task["project_id"])].add(address)

    return [
        {"Έργο": project["name"], "ID έργου": project_id,
         "Ενεργές εγγραφές": len(active[project_id]), "Ακυρωμένες εγγραφές": len(cancelled[project_id]),
         "Περιοδικές / επαναλήψεις": len(series[project_id]),
         "Γνωστές διευθύνσεις": " · ".join(sorted(addresses[project_id]))}
        for group in project_groups for project in group for project_id in (project["id"],)
    ]


def build_review(assignments, projects, patterns, employees):
    """Build the complete read-only report once per confirmed chart snapshot."""
    duplicates = duplicate_active_slots(assignments)
    project_groups = homonymous_projects(projects)
    shift_rows = []
    if duplicates:
        project_names = {_id(p.get("id")): p.get("name") for p in projects if isinstance(p, dict)}
        employee_names = {_id(e.get("id")): e.get("name") for e in employees if isinstance(e, dict)}
        shift_rows = [
            {"Ημερομηνία": item["date"].strftime("%d/%m/%Y"),
             "Έργο": project_names.get(item["project_id"]) or item["project_id"],
             "Εργαζόμενος": employee_names.get(item["employee_id"]) or item["employee_id"],
             "Ωράριο": f'{item["start"]}–{item["end"]}',
             "Ενεργές εγγραφές": len(item["ids"]),
             "Διευθύνσεις": " · ".join(item["addresses"]),
             "ID εγγραφών": " · ".join(item["ids"])}
            for item in duplicates
        ]
    return {
        "shift_rows": shift_rows,
        "project_groups": len(project_groups),
        "project_rows": project_review_rows(project_groups, assignments, patterns) if project_groups else [],
    }


def session_review(state):
    """Reuse only this user's last report until a local write or sync changes the schedule."""
    version = state.get("local_gantt_version")
    key = (state.get("current_user"), version)
    cached = state.get("schedule_review_cache")
    if version is not None and cached is not None and cached[0] == key:
        return cached[1]
    report = build_review(state.get("assignments", ()), state.get("projects", ()),
                          state.get("recurring_patterns", ()), state.get("employees", ()))
    if version is not None:
        state["schedule_review_cache"] = (key, report)
    return report


def draw_review(review):
    """Identical conditional, read-only indicators in Management and Gantt."""
    import streamlit as st

    if shift_rows := review["shift_rows"]:
        with st.expander(f"⚠️ Πιθανές διπλές ενεργές βάρδιες ({len(shift_rows)})"):
            st.caption("Έλεγχος του φορτωμένου προγράμματος μόνο για ενημέρωση. Δεν διαγράφηκε ή τροποποιήθηκε καμία βάρδια.")
            st.dataframe(shift_rows, hide_index=True, width="stretch")
    if review["project_groups"]:
        with st.expander(f'⚠️ Ομώνυμα έργα προς έλεγχο ({review["project_groups"]} ομάδες)'):
            st.caption("Το ίδιο όνομα δεν σημαίνει ίδιο υποκατάστημα. Δεν έγινε αυτόματη συγχώνευση ή διαγραφή.")
            st.dataframe(review["project_rows"], hide_index=True, width="stretch")


def render_review(assignments, projects, patterns, employees):
    """Management's normal read-only panel; no UI on a clean snapshot."""
    draw_review(build_review(assignments, projects, patterns, employees))


# Compatibility with old imports or already-open sessions. These former
# write paths are now strictly read-only, even if an old caller invokes them.
def cleanup_duplicates():
    import streamlit as st
    return duplicate_active_slots(st.session_state.get("assignments", ()))


def cleanup_projects():
    import streamlit as st
    return homonymous_projects(st.session_state.get("projects", ()))
