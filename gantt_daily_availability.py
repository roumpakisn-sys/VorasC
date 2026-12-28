"""Edit whole-day availability from the Gantt staff list."""

from datetime import date, timedelta
from functools import lru_cache, partial
from html import escape
from pathlib import Path
import re
from urllib.parse import quote, unquote
from uuid import uuid4

from availability_rules import as_day, mins
from gantt_bar_delete import can_delete as can_edit


PREFIX = "gantt_daily_availability:"
PENDING = "gantt_daily_availability_pending"
NOTICE = "gantt_daily_availability_notice"
LINK = f"<a href='javascript:void(0);' id='gantt-daily-availability-event' data-gantt-daily-event='{PREFIX}' hidden></a>"


def whole_day_rule(row):
    return (
        row.get("scope") == "date" and row.get("kind") == "unavailable"
        and row.get("is_active") is not False and not (row.get("start_time") or row.get("end_time"))
    )


def day_reason(rule):
    reason = str((rule or {}).get("note") or "").strip()
    return reason if len(reason.split()) == 1 else ""


def day_switch(day):
    title = f"Επεξεργασία διαθεσιμότητας, {day:%d/%m/%Y}"
    return (f"<button type='button' class='gantt-availability-switch' data-gantt-daily-switch "
            f"role='switch' aria-checked='false' title='{title}' aria-label='{title}'></button>")


def staff_markup(label, employee_id, full_name, day, rule, *, editable):
    if editable:
        target = f"{day.isoformat()}:{quote(str(employee_id), safe='')}"
        title = escape(f"Διαθεσιμότητα για {full_name}, {day:%d/%m/%Y}", quote=True)
        symbol = "−" if rule is not None else "⋯"
        label += (f" <button type='button' class='gantt-daily-availability' data-gantt-daily='{target}' "
                  f"title='{title}' aria-label='{title}' hidden>{symbol}</button>")
    if reason := day_reason(rule):
        label += f" <small data-gantt-daily-reason>({escape(reason)})</small>"
    return label


def without_controls(html):
    html = re.sub(r"<button type='button' class='gantt-(?:availability-switch|daily-availability)'"
                  r"[^>]*>[^<]*</button>", "", html)
    return re.sub(r"<small data-gantt-daily-reason>[^<]*</small>",
                  "<small>(δηλωμένη μη διαθεσιμότητα)</small>", html).replace(LINK, "")


def review_day(client, employee_id, day):
    previous_day = day - timedelta(days=1)
    context = client.rpc("assignment_validation_context", {
        "p_employee_ids": [employee_id],
        "p_first": previous_day.isoformat(),
        "p_last": day.isoformat(),
    }).execute().data
    rules = [row for row in context["rules"] if whole_day_rule(row) and as_day(row["rule_date"]) == day]
    if len(rules) > 1:
        raise ValueError("Υπάρχουν πολλοί κανόνες για την ίδια ημέρα. Έλεγξέ τους στη «Διαθεσιμότητα Προσωπικού».")
    rows = []
    for row in context["assignments"]:
        if row.get("is_cancelled"):
            continue
        shift_day = as_day(row["date"])
        start, end = mins(row["startTime"]), mins(row["endTime"])
        overnight = shift_day == previous_day and start is not None and end is not None and 0 < end < start
        if shift_day == day or overnight:
            rows.append(row)
    return next(iter(rules), None), rows


def apply_choice(client, employee_id, day, review, unavailable, reason):
    reason = reason.strip()
    if unavailable and (len(reason.split()) != 1 or len(reason) > 250):
        raise ValueError("Γράψε τον λόγο με μία λέξη.")
    original, rows = review
    request_id = str(uuid4())
    params = {
        "p_request_id": request_id, "p_employee_id": employee_id, "p_day": day.isoformat(),
        "p_reason": reason if unavailable else None, "p_expected_rule": original,
        "p_expected_rows": rows if unavailable else [],
    }

    def confirmed(result):
        if not isinstance(result, dict) or result.get("request_id") != request_id:
            return False
        expected = {row["id"] for row in params["p_expected_rows"]}
        saved = result.get("rows")
        return (isinstance(result.get("changed"), bool) and isinstance(saved, list)
                and len(saved) == len(expected) and {row.get("id") for row in saved} == expected
                and all(row.get("employeeId") == "" for row in saved))

    try:
        result = client.rpc("save_gantt_daily_availability", params).execute().data
        if confirmed(result):
            return result
    except Exception as exc:
        if getattr(exc, "message", "") in ("Daily assignments changed", "Daily availability changed",
                                            "Employee is no longer active"):
            raise ValueError("Το πρόγραμμα ή η διαθεσιμότητα άλλαξε. Κλείσε και άνοιξε ξανά την ημέρα.") from exc
    try:
        result = client.rpc("assignment_write_result", {"p_request_id": request_id}).execute().data
        if confirmed(result):
            return result
    except Exception:
        pass
    raise ValueError("Η αλλαγή δεν επιβεβαιώθηκε. Άνοιξε ξανά τη διαθεσιμότητα της ημέρας.")


def _employee(state, employee_id, day):
    employee = next((e for e in state.get("employees", ()) if str(e.get("id")) == employee_id), None)
    if not employee or employee.get("status", "Ενεργός") != "Ενεργός":
        return None
    if employee.get("is_external_crew"):
        return employee
    for row in state.get("leaves", ()):
        if str(row.get("employeeId")) == employee_id:
            first, last = as_day(row.get("startDate")), as_day(row.get("endDate"))
            if first and last and first <= day <= last:
                return employee
    return None


def handle_click(event, start_of_week, *, enabled):
    if not event or not event.startswith(PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    if not enabled or not can_edit(state) or event == state.get("gantt_last_daily_availability"):
        return True
    state.gantt_last_daily_availability = event
    raw_day, _, target = event.removeprefix(PREFIX).partition(":")
    encoded_id, _, nonce = target.partition(":")
    try:
        day = date.fromisoformat(raw_day)
    except ValueError:
        return True
    employee_id = unquote(encoded_id)
    if nonce and start_of_week <= day < start_of_week + timedelta(days=7) and _employee(state, employee_id, day):
        state[PENDING] = (state.current_user, employee_id, day)
        st.rerun()
    return True


@lru_cache(maxsize=1)
def _component():
    import streamlit as st

    source = Path(__file__)
    html, css, js = (source.with_suffix(f".{ext}").read_text(encoding="utf-8") for ext in ("html", "css", "js"))
    return st.components.v2.component("gantt_daily_availability", html=html, css=css, js=js)


def show_pending(client, on_change):
    import streamlit as st

    state = st.session_state
    if notice := state.pop(NOTICE, None):
        st.toast(notice)
    pending = state.pop(PENDING, None)
    if not pending or not can_edit(state) or client is None:
        return
    owner, employee_id, day = pending
    employee = _employee(state, employee_id, day)
    if not employee or state.current_user != owner:
        return
    try:
        review = review_day(client, employee_id, day)
    except ValueError as exc:
        st.warning(str(exc))
        return
    except Exception:
        st.error("Η διαθεσιμότητα της ημέρας δεν φορτώθηκε.")
        return

    original, rows = review
    projects = {p["id"]: p["name"] for p in state.get("projects", ())}
    shifts = [{
        "project": projects.get(row["projectId"], "Έργο"),
        "day": as_day(row["date"]).strftime("%d/%m"),
        "hours": f"{str(row['startTime'])[:5]}–{str(row['endTime'])[:5]}",
    } for row in rows]
    key = "gantt_daily_availability_" + uuid4().hex
    events = []
    closed = changed = finished = False

    def receive(widget):
        events.append(state[widget].get("request"))

    @st.fragment
    def render():
        nonlocal closed, changed, finished
        if closed or not can_edit(state) or state.current_user != owner:
            return
        event = events.pop(0) if events else None
        response = {}
        if isinstance(event, dict):
            action = event.get("action")
            if action == "close":
                closed = True
                if changed:
                    st.rerun()
                return
            unavailable, reason = event.get("unavailable"), event.get("reason")
            if (action == "save" and not finished and isinstance(unavailable, bool)
                    and isinstance(reason, str) and _employee(state, employee_id, day)):
                response["response"] = event.get("request_id")
                try:
                    result = apply_choice(client, employee_id, day, review, unavailable, reason)
                except ValueError as exc:
                    response["error"] = str(exc)
                else:
                    changed = result["changed"]
                    finished = True
                    if changed:
                        on_change(employee["name"], day, unavailable, result["rows"])
                        state[NOTICE] = ("Η μη διαθεσιμότητα καταχωρήθηκε."
                                         if unavailable else "Η δήλωση για την ημέρα αφαιρέθηκε.")
                    response["saved"] = True
        _component()(key=key, on_request_change=partial(receive, key),
                     data={"employee": employee["name"], "date": day.strftime("%d/%m/%Y"),
                           "reason": (original or {}).get("note") or "", "shifts": shifts, **response})

    render()
