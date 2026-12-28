"""Edit whole-day availability from the Gantt staff list."""

from datetime import date, timedelta
from html import escape
import re
from urllib.parse import quote, unquote
from uuid import NAMESPACE_URL, uuid5

from availability_rules import TABLE, as_day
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


def fetch_day_rule(client, employee_id, day):
    rows = (client.table(TABLE).select("*").eq("employee_id", employee_id)
            .eq("rule_date", day.isoformat()).eq("scope", "date").eq("kind", "unavailable")
            .eq("is_active", True).execute().data)
    rules = [row for row in rows if whole_day_rule(row)]
    if len(rules) > 1:
        raise ValueError("Υπάρχουν πολλοί κανόνες για την ίδια ημέρα. Έλεγξέ τους στη «Διαθεσιμότητα Προσωπικού».")
    return next(iter(rules), None)


def apply_choice(client, employee_id, day, original, unavailable, reason):
    reason = reason.strip()
    if unavailable and (len(reason.split()) != 1 or len(reason) > 250):
        raise ValueError("Γράψε τον λόγο με μία λέξη.")
    if fetch_day_rule(client, employee_id, day) != original:
        raise ValueError("Η διαθεσιμότητα άλλαξε. Άνοιξε ξανά την ημέρα για να δεις την τρέχουσα κατάσταση.")
    if original is None:
        if not unavailable:
            return False
        rule_id = str(uuid5(NAMESPACE_URL, f"staffpro:daily-availability:{day.isoformat()}:{employee_id}"))
        result = client.table(TABLE).insert({
            "id": rule_id, "employee_id": employee_id, "scope": "date", "rule_date": day.isoformat(),
            "kind": "unavailable", "note": reason, "is_active": True,
        }).execute()
    else:
        if unavailable and reason == original["note"]:
            return False
        rule_id = original["id"]
        table = client.table(TABLE)
        request = table.update({"note": reason}) if unavailable else table.delete()
        request = (request.eq("id", rule_id).eq("employee_id", employee_id).eq("scope", "date")
                   .eq("rule_date", day.isoformat()).eq("kind", "unavailable").eq("is_active", True)
                   .eq("note", original["note"]).eq("created_at", original["created_at"]))
        for field in ("start_time", "end_time"):
            value = original.get(field)
            request = request.is_(field, "null") if value is None else request.eq(field, value)
        result = request.execute()
    if {str(row.get("id")) for row in (result.data or [])} != {rule_id}:
        raise ValueError("Η αλλαγή δεν επιβεβαιώθηκε. Άνοιξε ξανά τη διαθεσιμότητα της ημέρας.")
    return True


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
        original = fetch_day_rule(client, employee_id, day)
    except ValueError as exc:
        st.warning(str(exc))
        return
    except Exception:
        st.error("Η διαθεσιμότητα της ημέρας δεν φορτώθηκε.")
        return

    @st.dialog("Διαθεσιμότητα ημέρας")
    def dialog():
        st.caption(f"{employee['name']} · {day:%d/%m/%Y}")
        with st.form(f"gantt_availability_{employee_id}_{day.isoformat()}"):
            unavailable = st.checkbox("Δεν μπορεί να δουλέψει αυτή την ημέρα", value=True)
            reason = st.text_input("Λόγος (μία λέξη)", value=(original or {}).get("note") or "",
                                   placeholder="π.χ. Ραντεβού", max_chars=250)
            saved = st.form_submit_button("Αποθήκευση", type="primary")
        if not saved or not can_edit(state) or state.current_user != owner or not _employee(state, employee_id, day):
            return
        try:
            changed = apply_choice(client, employee_id, day, original, unavailable, reason)
        except ValueError as exc:
            st.error(str(exc))
            return
        except Exception:
            st.error("Η αλλαγή δεν επιβεβαιώθηκε. Άνοιξε ξανά τη διαθεσιμότητα της ημέρας.")
            return
        if changed:
            on_change(employee["name"], day, unavailable)
            state[NOTICE] = "Η μη διαθεσιμότητα καταχωρήθηκε." if unavailable else "Η δήλωση για την ημέρα αφαιρέθηκε."
        st.rerun()

    dialog()
