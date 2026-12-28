"""Gantt actions and history for linked work visits."""

from datetime import time, timedelta
import re

from gantt_helpers import clean_conflict_leave_notes, get_local_today
from gantt_history import _local_time
import gantt_bar_delete
import periodic_visits
import placement_links
import placement_roles
from availability_rules import as_day, mins


EVENT_PREFIX = "gantt_linked_visit:"
PENDING = "gantt_linked_visit_pending"
TARGET = "gantt_linked_visit_target"
LINK = ("<a href='javascript:void(0);' id='gantt-linked-visit' "
        f"data-gantt-linked-event='{EVENT_PREFIX}' hidden></a>")


def menu_options(group):
    items = [(kind, label) for kind, label in placement_links.LABELS.items()
             if placement_links.source_available(group, kind)]
    if group.get("LinkedVisit"):
        items.append(("view", "Συνδεδεμένες εργασίες"))
    return "".join(f"<button type='button' data-gantt-linked='{kind}'>{label}</button>" for kind, label in items)


def without_menu(html):
    return re.sub(r"<button type='button' data-gantt-linked='[a-z]+'[^>]*>[^<]*</button>", "", html).replace(LINK, "")


def handle_click(event, safe_mapping, groups, *, enabled):
    if not event or not event.startswith(EVENT_PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    if not enabled or not gantt_bar_delete.can_delete(state) or event == state.get("gantt_last_linked_visit"):
        return True
    state.gantt_last_linked_visit = event
    safe_id, _, action = event.removeprefix(EVENT_PREFIX).partition(":")
    kind, separator, nonce = action.partition(":")
    group = groups.get(safe_mapping.get(safe_id)) if separator and nonce else None
    if group and ((kind == "view" and group.get("LinkedVisit")) or placement_links.source_available(group, kind)):
        state[PENDING] = (state.current_user, kind, group)
        st.rerun()
    return True


def _show_history(group):
    import streamlit as st
    import utils

    state = st.session_state
    chain = group["LinkedVisit"]["chain"]
    visits = placement_links.related_visits(state.assignments, chain)
    current = group["LinkedVisit"]["id"]
    existing = {row["visit_link"]["id"] for row in visits}
    missing = {row["visit_link"]["parent"]: row["visit_link"]["origin"] for row in visits
               if row["visit_link"].get("parent") and row["visit_link"]["parent"] not in existing}
    for record in missing.values():
        day = as_day(record["date"])
        st.caption(f"Καταγεγραμμένη αρχική επίσκεψη · {day:%d/%m/%Y} · {record['start']}–{record['end']}")
        if record["cancel_reason"]:
            st.caption(f"Αιτία ακύρωσης · {record['cancel_reason']}")

    for row in visits:
        link = row["visit_link"]
        day = as_day(row["date"])
        label = placement_links.LABELS.get(link.get("kind"), "Αρχική εργασία")
        status = " · Ακυρωμένη" if row.get("is_cancelled") else ""
        project = utils.get_project_name(row["projectId"])
        with st.container(border=True):
            st.write(f"{day:%d/%m/%Y} · {str(row['startTime'])[:5]}–{str(row['endTime'])[:5]} · {project}")
            st.caption(label + status)
            if row.get("is_cancelled") and row.get("cancel_reason"):
                st.caption(f"Αιτία ακύρωσης · {row['cancel_reason']}")
            if link.get("by"):
                st.caption(f"{link['by']} · {_local_time(link['at'])}")
            if link["id"] != current and st.button("Άνοιγμα στο Gantt", key=f"linked_open_{link['id']}"):
                state[TARGET] = (day, row["id"])
                st.rerun()


def _edit_link(selection, group, before, save):
    import streamlit as st

    state = st.session_state
    owner, kind, _ = selection
    transfer = kind == "transfer"
    key = f"linked_{kind}_{before[0]['id']}"
    origin_day = group["Date"]
    cancelled = group.get("is_cancelled")
    default_day = origin_day if transfer and not cancelled else max(
        get_local_today(), origin_day + timedelta(days=1),
    )
    staff = {employee["id"]: employee["name"] for employee in state.employees
             if employee.get("id") and employee.get("status", "Ενεργός") == "Ενεργός"}
    default_staff = list(dict.fromkeys(row["employeeId"] for row in before if row.get("employeeId") in staff))
    text, _ = placement_roles.split_notes(group.get("Notes", ""))
    text = clean_conflict_leave_notes(text)

    def clock(value):
        minute = mins(value)
        return time(*divmod(minute, 60)) if minute is not None else None

    with st.form(key):
        day = st.date_input("Νέα ημερομηνία", value=default_day, format="DD/MM/YYYY")
        start_col, end_col = st.columns(2)
        start = start_col.time_input("Έναρξη", value=clock(group["StartTime"]), step=300)
        end = end_col.time_input("Λήξη", value=clock(group["EndTime"]), step=300)
        arrival = st.time_input("Προσέλευση", value=clock(group.get("ArrivalTime")), step=300)
        employees = st.multiselect("Προσωπικό", staff, default=default_staff, format_func=staff.get)
        description = st.text_area("Περιγραφή συμπληρωματικής εργασίας" if kind == "supplement" else "Παρατηρήσεις",
                                   value="" if kind == "supplement" else text)
        cancel_reason = ""
        if transfer and not cancelled:
            cancel_reason = st.text_input("Λόγος ακύρωσης αρχικής εργασίας", value="Μεταφορά εργασίας")
        submit = st.form_submit_button("Επιβεβαίωση μεταφοράς" if transfer else "Δημιουργία συνδεδεμένης εργασίας",
                                       type="primary")
        override = periodic_visits.spacing_review_control(key)

    if not (submit or override) or not gantt_bar_delete.can_delete(state) or state.current_user != owner:
        return
    try:
        after, child_id = placement_links.plan(
            before, group, kind, day, start.strftime("%H:%M") if start else "", end.strftime("%H:%M") if end else "",
            arrival.strftime("%H:%M") if arrival else "", employees, description.strip(), state.current_user,
            cancel_reason=cancel_reason,
        )
    except ValueError as exc:
        st.error(str(exc))
        return
    if transfer:
        state[PENDING] = selection
        periodic_visits.confirm_spacing(before, after, key, override=override)
        state.pop(PENDING, None)
    if save(before, after) is None:
        return
    state["gantt_linked_visit_notice"] = (
        "Η νέα εργασία καταχωρήθηκε και συνδέθηκε με την αρχική ακυρωμένη."
        if transfer else "Η συνδεδεμένη εργασία αποθηκεύτηκε."
    )
    state[TARGET] = (day, child_id)
    st.rerun()


def show_pending(save):
    import streamlit as st

    state = st.session_state
    notice = state.pop("gantt_linked_visit_notice", None)
    if notice:
        st.success(notice)
    selection = state.pop(PENDING, None)
    if not selection or not gantt_bar_delete.can_delete(state) or selection[0] != state.current_user:
        return
    _, kind, group = selection
    title = "Συνδεδεμένες εργασίες" if kind == "view" else placement_links.LABELS[kind]

    @st.dialog(title, width="large")
    def dialog():
        st.caption(f"{group['Project']} · {group['Date']:%d/%m/%Y} · "
                   f"{group['StartTime']}–{group['EndTime']}")
        if kind == "view":
            _show_history(group)
            return
        try:
            before = placement_links.rows_for_group(group, state.assignments)
        except ValueError as exc:
            st.warning(str(exc))
            return
        if kind == "transfer":
            st.info("Η αρχική μπάρα μένει στο ίδιο σημείο ως ακυρωμένη. "
                    "Η νέα εργασία θα συνδεθεί μαζί της.")
            if group.get("is_cancelled"):
                st.caption(f"Ακυρωμένη επίσκεψη · {group.get('cancel_reason') or 'Χωρίς καταχωρισμένη αιτία'}")
        _edit_link(selection, group, before, save)

    dialog()
