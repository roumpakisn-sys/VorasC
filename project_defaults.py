"""Saved project defaults and live checks for the preferred crew."""
from collections import defaultdict
from datetime import time

from assignment_policy import assess_assignment, interval
from assignment_store import load_context
from availability_rules import mins
from placement_details import normalize as normalize_details


COLUMN = "placement_defaults"


def optional_time(value):
    minutes = mins(value)
    return time(*divmod(minutes, 60)) if minutes is not None else None


def build_profile(details, contact, access, employee_ids, start, end, color):
    if (start is None) != (end is None) or (start is not None and start >= end):
        raise ValueError("Συμπλήρωσε έναρξη και λήξη της ίδιας ημέρας ή άφησε και τις δύο ώρες κενές.")
    values = dict(**normalize_details(details), contact=contact.strip(), access=access.strip(),
                  employee_ids=list(dict.fromkeys(employee_ids)), color=color or "",
                  start_time=start.strftime("%H:%M") if start else "",
                  end_time=end.strftime("%H:%M") if end else "")
    return values if any(values.values()) else None


def profile(project):
    raw = (project or {}).get(COLUMN)
    if not isinstance(raw, dict) or not any(raw.values()):
        return {}
    ids = raw.get("employee_ids")
    return {**raw, "employee_ids": [worker for worker in ids if isinstance(worker, str)]
            if isinstance(ids, list) else []}


def prefill(project, colors):
    values = profile(project)
    if not values:
        return {}
    color = values.get("color")
    if not isinstance(color, str) or color not in colors:
        color = next((name for name, hex_value in colors.items()
                      if hex_value.casefold() == (project.get("color") or "").casefold()), None)
    contact = str(values.get("contact") or "").strip()
    access = str(values.get("access") or "").strip()
    notes = " · ".join(filter(None, (f"Υπεύθυνος έργου — {contact}" if contact else "",
                                    f"Πρόσβαση — {access}" if access else "")))
    return dict(project_details=normalize_details(values), color=color, notes=notes,
                start_time=values.get("start_time"), end_time=values.get("end_time"))


def form_revision(state, round_id, project_id, applying):
    """Use fresh project-specific widgets when moving between saved defaults."""
    key = "qa_project_defaults"
    previous = state.get(key, {})
    if previous.get("round") != round_id:
        previous = dict(round=round_id, project=project_id, version=0, applying=applying)
    elif previous.get("project") != project_id:
        version = previous["version"] + int(previous["applying"] or applying)
        previous = dict(round=round_id, project=project_id, version=version, applying=applying)
    state[key] = previous
    version = previous["version"]
    return f"{round_id}_project_{version}" if version else str(round_id)


def unavailable(rows, context):
    """A suggested crew must be free throughout each proposed shift."""
    assignments = defaultdict(list)
    for row in context["assignments"]:
        if not row.get("is_cancelled"):
            assignments[str(row.get("employeeId") or "")].append(row)
    rejected = {}
    for row in rows:
        worker_id = str(row.get("employeeId") or "")
        if not worker_id or worker_id in rejected:
            continue
        scheduled = assignments[worker_id]
        allowed, reason = assess_assignment(row, scheduled, context["leaves"],
                                           context["employees"], context["rules"])
        if not allowed:
            rejected[worker_id] = reason
            continue
        start, end = interval(row)
        for other in scheduled:
            try:
                other_start, other_end = interval(other)
            except ValueError:
                rejected[worker_id] = "Μη έγκυρο ωράριο υπάρχουσας βάρδιας"
                break
            if start < other_end and other_start < end:
                rejected[worker_id] = "Υπάρχουσα βάρδια στο ίδιο ωράριο"
                break
    return rejected


def suggestions(client, ids, dates, start, end):
    rows = [dict(employeeId=worker, date=day, startTime=start, endTime=end)
            for day in dates for worker in ids]
    rejected = unavailable(rows, load_context(client, rows))
    return [worker for worker in ids if str(worker) not in rejected], rejected


def verify_suggested(ids, rows, context):
    rejected = unavailable([row for row in rows if row.get("employeeId") in ids], context)
    return [f"Η διαθεσιμότητα του προτεινόμενου συνεργείου άλλαξε · {reason}."
            for reason in dict.fromkeys(rejected.values())]


def crew_picker(client, defaults, active_ids, dates, start, end, key, format_name):
    import streamlit as st

    state = st.session_state
    preferred = tuple(worker for worker in defaults["employee_ids"] if worker in active_ids)
    cache = state.get("qa_preferred_crew", {})
    if cache.get("key") != key:
        cache = {"key": key, "manual": False}
        state["qa_preferred_crew"] = cache

    def manual_selection():
        cache["manual"] = True

    def reset_suggestions():
        cache["manual"] = False
        cache.pop("signature", None)

    signature = (preferred, tuple(dates), start, end, state.get("local_gantt_version"))
    if not cache["manual"] and cache.get("signature") != signature:
        selected, rejected = [], {}
        notice = ""
        if not dates or start is None or end is None or start >= end:
            notice = "Επίλεξε ημερομηνίες και ωράριο για να ελεγχθεί το συνηθισμένο συνεργείο."
        elif not preferred:
            notice = "Το συνηθισμένο συνεργείο του έργου δεν έχει ενεργά μέλη."
        else:
            try:
                selected, rejected = suggestions(client, preferred, dates, start, end)
            except Exception:
                notice = "Δεν επιβεβαιώθηκε η διαθεσιμότητα. Μπορείς να επιλέξεις προσωπικό χειροκίνητα."
        state[key] = selected
        cache.update(signature=signature, selected=selected, rejected=rejected, notice=notice)
    if cache["manual"]:
        st.button("Επαναφορά προτάσεων συνεργείου", key=key + "_refresh", on_click=reset_suggestions)
    elif cache["notice"]:
        st.caption(cache["notice"])
    elif cache["rejected"]:
        st.caption("Χρειάζεται συμπλήρωση συνεργείου · " + " · ".join(
            f"{format_name(worker)} ({reason})" for worker, reason in cache["rejected"].items()))
    selected = st.multiselect("Προσωπικό (Προαιρετικό - Μόνο Ενεργοί)", options=active_ids,
                              format_func=format_name, key=key, on_change=manual_selection)
    return selected, tuple(cache["selected"]) if not cache["manual"] else ()


def editor(projects, employees, utils, colors):
    import streamlit as st
    import placement_details

    if not projects:
        return
    with st.expander("Προεπιλογές τοποθέτησης ανά έργο"):
        by_id = {project["id"]: project for project in projects}
        project_id = st.selectbox("Έργο", list(by_id), format_func=lambda key: by_id[key]["name"],
                                  index=None, key="project_defaults_project")
        if project_id is None:
            return
        selected = by_id[project_id]
        values = profile(selected)
        names = {employee["id"]: employee["name"] + (
            "" if employee.get("status", "Ενεργός") == "Ενεργός" else " (ανενεργός)"
        ) for employee in employees}
        key = f"project_defaults_{project_id}"
        with st.form(key):
            details = placement_details.inputs(key=key + "_details", defaults=values)
            contact = st.text_input("Υπεύθυνος έργου", value=str(values.get("contact") or ""), max_chars=120)
            access = st.text_area("Οδηγίες πρόσβασης", value=str(values.get("access") or ""), max_chars=1000)
            staff = st.multiselect("Συνηθισμένο συνεργείο", list(names), format_func=names.get,
                                   default=[worker for worker in values.get("employee_ids", []) if worker in names])
            left, right = st.columns(2)
            start = left.time_input("Έναρξη", value=optional_time(values.get("start_time")))
            end = right.time_input("Λήξη", value=optional_time(values.get("end_time")))
            palette = [""] + list(colors)
            selected_color = values.get("color") or ""
            color = st.selectbox("Χρώμα μπάρας", palette, format_func=lambda name: name or "Χρώμα έργου",
                                 index=palette.index(selected_color) if selected_color in palette else 0)
            if not st.form_submit_button("Αποθήκευση προεπιλογών"):
                return
            try:
                defaults = build_profile(details, contact, access, staff, start, end, color)
            except ValueError as exc:
                st.error(str(exc))
                return
            if defaults == (selected.get(COLUMN) or None):
                st.caption("Οι προεπιλογές είναι ήδη ενημερωμένες.")
                return
            changes = {COLUMN: defaults}
            if utils.db_update("projects", project_id, changes, old_data={COLUMN: None, **selected}, confirm=True):
                st.session_state.projects = [
                    {**project, **changes} if project["id"] == project_id else project
                    for project in st.session_state.projects
                ]
                st.success("Οι προεπιλογές αποθηκεύτηκαν.")
