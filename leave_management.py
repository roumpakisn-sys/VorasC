from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date
from html import escape
from pathlib import Path
from uuid import uuid4

from gantt_helpers import get_local_today


LEAVE_TYPE_NORMAL = "Κανονική Άδεια"
LEAVE_TYPE_SICK = "Αναρρωτική Άδεια"
LEAVE_TYPES = (LEAVE_TYPE_NORMAL, LEAVE_TYPE_SICK)
MONTH_NAMES = (
    "Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος",
    "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος",
)


def normalize_leave_type(leave):
    if isinstance(leave, dict):
        leave = leave.get("leaveType") or leave.get("leave_type")
    value = str(leave or "").strip().lower()
    return LEAVE_TYPE_SICK if "αναρ" in value or "sick" in value else LEAVE_TYPE_NORMAL


def leave_totals(records, period_start, period_end):
    """Count calendar days once per employee and type, without editing legacy rows."""
    first = date(period_start.year, 1, 1).toordinal()
    last = date(period_start.year, 12, 31).toordinal()
    days = defaultdict(set)
    for row in records:
        start, end = row.get("startDate"), row.get("endDate")
        if not isinstance(start, date) or not isinstance(end, date):
            continue
        begin = max(first, start.toordinal())
        finish = min(last, end.toordinal())
        if begin <= finish:
            days[row["employeeId"], normalize_leave_type(row)].update(range(begin, finish + 1))

    period = range(period_start.toordinal(), period_end.toordinal() + 1)
    regular, sick, annual_regular = {}, {}, {}
    for (employee, kind), dates in days.items():
        count = sum(day in period for day in dates)
        if kind == LEAVE_TYPE_SICK:
            sick[employee] = count
        else:
            regular[employee] = count
            annual_regular[employee] = len(dates)
    return regular, sick, annual_regular


def leave_batch(employees, ranges, substitute, leave_type):
    if not employees:
        raise ValueError("Επίλεξε τουλάχιστον έναν εργαζόμενο.")
    if substitute in employees:
        raise ValueError("Ο αντικαταστάτης πρέπει να είναι διαφορετικός από τους επιλεγμένους εργαζομένους.")
    if not ranges or any(start is None or end is None or start > end for start, end in ranges):
        raise ValueError("Σε κάθε εύρος, συμπλήρωσε τις δύο ημερομηνίες με το «Από» πριν ή έως το «Έως».")
    ordered = sorted(ranges)
    if any(start <= previous_end for (_, previous_end), (start, _) in zip(ordered, ordered[1:])):
        raise ValueError("Τα εύρη που καταχωρείς πρέπει να έχουν διαφορετικές ημέρες.")
    return [
        {
            "id": str(uuid4()), "employeeId": employee, "startDate": start, "endDate": end,
            "substituteId": substitute or None, "leaveType": leave_type,
        }
        for employee in employees for start, end in ordered
    ]


def shift_conflicts(records, assignments):
    periods = defaultdict(list)
    for leave in records:
        periods[leave["employeeId"]].append((leave["startDate"], leave["endDate"]))
    conflicts = [
        row for row in assignments
        if any(start <= row["date"] <= end for start, end in periods.get(row.get("employeeId"), ()))
    ]
    return sorted(conflicts, key=lambda row: (row["date"], row["startTime"], str(row["id"])))


def existing_leave_overlap(records, saved_leaves):
    """Find the first overlap with a saved leave, counting both boundary days."""
    for record in records:
        employee = record["employeeId"]
        start, end = record["startDate"], record["endDate"]
        current = next((row for row in saved_leaves if row["id"] == record["id"]), None)
        if current and (current["employeeId"], current["startDate"], current["endDate"]) == (employee, start, end):
            continue
        for saved in saved_leaves:
            if saved["id"] == record["id"] or saved["employeeId"] != employee:
                continue
            overlap_start = max(start, saved["startDate"])
            overlap_end = min(end, saved["endDate"])
            if overlap_start <= overlap_end:
                return employee, overlap_start, overlap_end
    return None


def leave_calendar_html(month, leaves, employee_names, periods, *, exclude_id=None):
    month_end = month.replace(day=monthrange(month.year, month.month)[1])
    booked = defaultdict(set)
    for leave in leaves:
        employee = leave["employeeId"]
        if employee not in employee_names or leave["id"] == exclude_id:
            continue
        start = max(month, leave["startDate"])
        end = min(month_end, leave["endDate"])
        if start > end:
            continue
        kind = normalize_leave_type(leave)
        for day in range(start.day, end.day + 1):
            booked[day].add((employee_names[employee], kind))

    weeks = []
    for week in Calendar().monthdayscalendar(month.year, month.month):
        cells = []
        for day in week:
            if not day:
                cells.append("<td></td>")
                continue
            day_date = month.replace(day=day)
            bookings = booked.get(day, ())
            classes = {"sick" if kind == LEAVE_TYPE_SICK else "regular" for _, kind in bookings}
            label = f"{day_date:%d/%m/%Y}"
            if bookings:
                people = ", ".join(f"{name} · {kind}" for name, kind in sorted(bookings))
                label += f" · {people}"
                if any(start and end and start <= day_date <= end for start, end in periods):
                    classes.add("overlap")
                    label += " · Επικάλυψη με το νέο εύρος"
            cells.append(
                f'<td><time class="leave-calendar-day {" ".join(sorted(classes))}" datetime="{day_date.isoformat()}" '
                f'title="{escape(label)}" aria-label="{escape(label)}">{day}</time></td>'
            )
        weeks.append(f"<tr>{''.join(cells)}</tr>")

    weekdays = "".join(f'<th scope="col">{day}</th>' for day in ("Δε", "Τρ", "Τε", "Πε", "Πα", "Σα", "Κυ"))
    return (
        f'<table class="leave-calendar-grid" aria-label="Άδειες · {MONTH_NAMES[month.month - 1]} {month.year}">'
        f"<thead><tr>{weekdays}</tr></thead><tbody>{''.join(weeks)}</tbody></table>"
        '<div class="leave-calendar-legend"><span class="regular">Κανονική</span>'
        '<span class="sick">Αναρρωτική</span><span class="overlap">Επικάλυψη</span></div>'
    )


def _render_leave_calendar(st, key, employee_names, leaves, periods, *, exclude_id=None):
    if not employee_names:
        return
    state = st.session_state
    focus = next((start or end for start, end in reversed(periods) if start or end), get_local_today())
    anchor = (focus.replace(day=1), exclude_id)
    month_key, anchor_key = f"leave_calendar_month_{key}", f"leave_calendar_anchor_{key}"
    if state.get(anchor_key) != anchor:
        state[anchor_key] = anchor
        state[month_key] = anchor[0]
    month = state[month_key]

    def move_month(offset):
        year, month_index = divmod(month.month - 1 + offset, 12)
        state[month_key] = date(month.year + year, month_index + 1, 1)

    with st.container(key=f"leave_calendar_panel_{key}"):
        previous, title, following = st.columns([1, 4, 1], gap="small", vertical_alignment="center")
        previous.button("‹", key=f"{month_key}_prev", help="Προηγούμενος μήνας", on_click=move_month, args=(-1,))
        title.html(f'<p class="leave-calendar-title">{MONTH_NAMES[month.month - 1]} {month.year}</p>')
        following.button("›", key=f"{month_key}_next", help="Επόμενος μήνας", on_click=move_month, args=(1,))
        st.html(leave_calendar_html(month, leaves, employee_names, periods, exclude_id=exclude_id))


def render(active_employee_ids, insert_records, update_record, finish_action):
    import streamlit as st
    import utils

    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or not owner:
        return
    state.setdefault("leave_reset_counter", 0)
    if (state.get("pending_leave") or {}).get("owner") != owner:
        state.pending_leave = None
        state.leave_conflicts = []
    generation = state.leave_reset_counter
    count_key = f"leave_range_count_{generation}"
    state.setdefault(count_key, 1)

    def reset():
        state.pop(count_key, None)
        state.leave_reset_counter += 1
        state.pending_leave = None
        state.leave_conflicts = []

    def persist(pending):
        records = pending["records"]
        if pending["type"] == "new":
            saved_ids = {row["id"] for row in state.leaves}
            saved = all(row["id"] in saved_ids for row in records) or insert_records("leaves", records)
            message = "Η άδεια καταχωρήθηκε." if len(records) == 1 else f"Καταχωρήθηκαν {len(records)} άδειες."
        else:
            record = records[0]
            existing = next((row for row in state.leaves if row["id"] == record["id"]), None)
            if existing is None:
                st.error("Η άδεια δεν είναι πλέον διαθέσιμη για επεξεργασία.")
                state.pending_leave = None
                return
            saved = update_record("leaves", existing, {key: value for key, value in record.items() if key != "id"})
            message = "Οι αλλαγές στην άδεια αποθηκεύτηκαν."
        if saved:
            reset()
            finish_action(message)

    def review(mode, submitted=False):
        pending = state.get("pending_leave")
        if not pending or pending["type"] != mode:
            return
        if mode == "edit" and not any(row["id"] == pending["records"][0]["id"] for row in state.leaves):
            st.error("Η άδεια δεν είναι πλέον διαθέσιμη για επεξεργασία.")
            state.pending_leave = None
            state.leave_conflicts = []
            return
        if overlap := existing_leave_overlap(pending["records"], state.leaves):
            employee, start, end = overlap
            period = f"{start:%d/%m/%Y}" if start == end else f"{start:%d/%m/%Y} – {end:%d/%m/%Y}"
            st.error(f"{utils.get_employee_name(employee)} · Υπάρχει ήδη άδεια για {period}.")
            state.leave_conflicts = []
            if submitted or st.button("Ακύρωση εκκρεμότητας", key=f"leave_cancel_{mode}"):
                state.pending_leave = None
                if not submitted:
                    st.rerun()
            return
        conflicts = state.leave_conflicts = shift_conflicts(pending["records"], state.assignments)
        if not conflicts:
            if submitted or st.button("Αποθήκευση εκκρεμούς καταχώρησης", key=f"leave_retry_{mode}"):
                persist(pending)
            elif st.button("Ακύρωση εκκρεμότητας", key=f"leave_cancel_{mode}"):
                state.pending_leave = None
                state.leave_conflicts = []
                st.rerun()
            return

        st.html(
            '<div class="leave-conflict-heading" role="status"><strong>Εμπλοκή με βάρδιες</strong>'
            '<p>Ενέκρινε την αφαίρεση από κάθε βάρδια πριν αποθηκευτούν οι άδειες.</p></div>'
        )
        for shift in conflicts:
            employee = utils.get_employee_name(shift["employeeId"])
            project = utils.get_project_name(shift["projectId"])
            desc, action = st.columns([4, 1.75], vertical_alignment="center")
            desc.html(
                f'<div class="leave-conflict-row"><strong>{escape(employee)}</strong>'
                f'<span>{shift["date"]:%d/%m/%Y} · {escape(project)} · '
                f'{escape(str(shift["startTime"]))}–{escape(str(shift["endTime"]))}</span></div>'
            )
            revision = (shift.get("updated_at"), shift["employeeId"], shift["date"],
                        shift["projectId"], shift["startTime"], shift["endTime"])
            if action.button("Έγκριση (Αφαίρεση)", key=f"leave_resolve_{mode}_{shift['id']}_{revision}"):
                if update_record("assignments", shift, {"employeeId": ""}):
                    state.leave_conflicts = shift_conflicts(pending["records"], state.assignments)
                    if not state.leave_conflicts:
                        persist(pending)
                    else:
                        st.rerun()
                return
        if st.button("Ακύρωση εκκρεμότητας", key=f"leave_cancel_{mode}"):
            state.pending_leave = None
            state.leave_conflicts = []
            st.rerun()

    def substitute_name(employee_id):
        return utils.get_employee_name(employee_id) if employee_id else "Χωρίς Αντικαταστάτη"

    st.html(Path(__file__).with_name("leave_management.css"))
    with st.container(key="leave_management"):
        st.html(
            '<header class="leave-page-heading"><span class="leave-page-icon" aria-hidden="true">▦</span>'
            '<h1>Διαχείριση Αδειών</h1></header>'
        )
        tab_list, tab_add, tab_edit = st.tabs(["Λίστα Αδειών", "Καταχώρηση", "Επεξεργασία"])
        with tab_list, st.container(key="leave_list"):
            _render_list(st, utils)

        with tab_add, st.container(key="leave_add"):
            st.html('<h2 class="leave-section-heading">Νέα άδεια</h2>')
            disabled = bool(state.get("pending_leave"))
            employee_col, substitute_col, type_col = st.columns([1.5, 1, 1])
            employees = employee_col.multiselect(
                "Ενεργοί εργαζόμενοι", active_employee_ids, format_func=utils.get_employee_name,
                key=f"leave_employees_{generation}", disabled=disabled,
            )
            substitute = substitute_col.selectbox(
                "Αντικαταστάτης (προαιρετικό)", ["", *active_employee_ids], format_func=substitute_name,
                key=f"leave_substitute_{generation}", disabled=disabled,
            )
            leave_type = type_col.selectbox("Τύπος άδειας", LEAVE_TYPES, key=f"leave_type_{generation}",
                                           disabled=disabled)
            st.html('<p class="leave-hint">Η αναρρωτική άδεια δεν μειώνει το υπόλοιπο κανονικής άδειας.</p>')
            calendar_preview = st.container()
            st.html('<h3 class="leave-section-heading">Εύρη ημερομηνιών</h3>')
            periods = []
            for index in range(state[count_key]):
                with st.container(key=f"leave_period_{index}"):
                    st.html(f'<span class="leave-period-label">Εύρος {index + 1}</span>')
                    from_col, to_col = st.columns(2)
                    default = get_local_today() if index == 0 else None
                    start = from_col.date_input("Από", value=default, format="DD/MM/YYYY",
                                                key=f"leave_start_{generation}_{index}", disabled=disabled)
                    end = to_col.date_input("Έως", value=default, format="DD/MM/YYYY",
                                            key=f"leave_end_{generation}_{index}", disabled=disabled)
                    periods.append((start, end))
            with calendar_preview:
                _render_leave_calendar(
                    st, f"add_{generation}", {employee: utils.get_employee_name(employee) for employee in employees},
                    state.leaves, periods,
                )
            extend, remove = st.columns(2)
            extend.button("Προσθήκη εύρους", icon=":material/add:", disabled=disabled,
                          on_click=lambda: state.update({count_key: state[count_key] + 1}))
            if state[count_key] > 1:
                remove.button("Αφαίρεση τελευταίου εύρους", disabled=disabled,
                              on_click=lambda: state.update({count_key: state[count_key] - 1}))
            save_col, clear_col = st.columns(2)
            submitted = False
            if save_col.button("Καταχώρηση Άδειας", type="primary", disabled=disabled):
                try:
                    records = leave_batch(employees, periods, substitute, leave_type)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    state.pending_leave = {"owner": owner, "type": "new", "records": records}
                    submitted = True
            clear_col.button("Καθαρισμός", icon=":material/mop:", on_click=reset)
            review("new", submitted)

        with tab_edit, st.container(key="leave_edit"):
            st.html('<h2 class="leave-section-heading">Επεξεργασία άδειας</h2>')
            if not state.leaves:
                st.info("Δεν υπάρχουν άδειες προς επεξεργασία.")
            else:
                options = {
                    row["id"]: (
                        f'{utils.get_employee_name(row["employeeId"])}'
                        f' ({row["startDate"]:%d/%m/%Y} – {row["endDate"]:%d/%m/%Y})'
                    ) for row in state.leaves
                }
                disabled = bool(state.get("pending_leave"))
                selected = st.selectbox("Επιλέξτε άδεια", list(options), format_func=options.__getitem__,
                                        key=f"edit_leave_sel_{generation}", disabled=disabled)
                current = next(row for row in state.leaves if row["id"] == selected)
                edit_key = f"leave_edit_{selected}_{generation}"
                c1, c2, c3 = st.columns(3)
                current_employee = current["employeeId"]
                employee_options = list(dict.fromkeys([*active_employee_ids, current_employee]))
                employee = c1.selectbox("Υπάλληλος", employee_options, index=employee_options.index(current_employee),
                                        format_func=utils.get_employee_name, key=f"{edit_key}_emp", disabled=disabled)
                current_sub = current.get("substituteId") or ""
                substitute_options = list(dict.fromkeys(["", *active_employee_ids, current_sub]))
                substitute = c2.selectbox("Αντικαταστάτης", substitute_options,
                                          index=substitute_options.index(current_sub), format_func=substitute_name,
                                          key=f"{edit_key}_sub", disabled=disabled)
                leave_type = c3.selectbox("Τύπος άδειας", LEAVE_TYPES,
                                           index=LEAVE_TYPES.index(normalize_leave_type(current)),
                                           key=f"{edit_key}_type", disabled=disabled)
                start = c1.date_input("Από", value=current["startDate"], format="DD/MM/YYYY",
                                      key=f"{edit_key}_start", disabled=disabled)
                end = c2.date_input("Έως", value=current["endDate"], format="DD/MM/YYYY",
                                    key=f"{edit_key}_end", disabled=disabled)
                _render_leave_calendar(
                    st, f"edit_{generation}", {employee: utils.get_employee_name(employee)},
                    state.leaves, [(start, end)], exclude_id=selected,
                )
                submitted = False
                if st.button("Αποθήκευση Αλλαγών", type="primary", key=f"{edit_key}_save", disabled=disabled):
                    if start > end:
                        st.error("Η ημερομηνία «Από» πρέπει να είναι πριν ή ίση με την «Έως».")
                    elif employee == substitute:
                        st.error("Ο αντικαταστάτης δεν μπορεί να είναι το ίδιο πρόσωπο.")
                    else:
                        state.pending_leave = {
                            "owner": owner, "type": "edit", "records": [{
                                "id": selected, "employeeId": employee, "startDate": start, "endDate": end,
                                "substituteId": substitute or None, "leaveType": leave_type,
                            }],
                        }
                        submitted = True
                review("edit", submitted)


def _render_list(st, utils):
    st.html('<h2 class="leave-section-heading">Καταχωρημένες άδειες</h2>')
    records = st.session_state.leaves
    if not records:
        st.info("Δεν υπάρχουν καταχωρημένες άδειες.")
        return
    for leave in records:
        employee = utils.get_employee_name(leave["employeeId"])
        substitute_id = leave.get("substituteId")
        substitute = utils.get_employee_name(substitute_id) if substitute_id else "—"
        leave_type = normalize_leave_type(leave)
        status = "sick" if leave_type == LEAVE_TYPE_SICK else "regular"
        card, action = st.columns([6, 1], vertical_alignment="center")
        card.html(
            f'<article class="leave-record"><div><small>Υπάλληλος</small><strong>{escape(employee)}</strong></div>'
            f'<div><small>Από</small><time datetime="{leave["startDate"].isoformat()}">{leave["startDate"]:%d/%m/%Y}</time></div>'
            f'<div><small>Έως</small><time datetime="{leave["endDate"].isoformat()}">{leave["endDate"]:%d/%m/%Y}</time></div>'
            f'<div><small>Αντικαταστάτης</small>{escape(substitute)}</div>'
            f'<div><small>Τύπος άδειας</small><span class="leave-status {status}">{leave_type}</span></div></article>'
        )
        if action.button("Διαγραφή", icon=":material/delete:", key=f"del_leave_{leave['id']}"):
            if utils.db_delete("leaves", "id", leave["id"], deleted_records=[leave]):
                st.session_state.leaves = [row for row in records if row["id"] != leave["id"]]
                st.rerun()
