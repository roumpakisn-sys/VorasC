"""Open on-demand history from the Gantt bar's action menu."""

from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

EVENT_PREFIX = "gantt_bar_history:"
HISTORY_CSS = Path(__file__).with_suffix(".css")
HISTORY_BUTTON = "<button type='button' data-gantt-history='true'>Ιστορικό</button>"
HISTORY_LINK = (
    "<a href='javascript:void(0);' id='gantt-history-event' "
    f"data-gantt-history-event='{EVENT_PREFIX}' hidden></a>"
)


def can_view(state):
    return state.get("authenticated") and state.get("current_user") == "Admin"


def without_history_menu(html):
    return html.replace(HISTORY_BUTTON, "").replace(HISTORY_LINK, "")


def handle_click(event, safe_mapping, groups):
    if not event or not event.startswith(EVENT_PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    if not can_view(state) or event == state.get("gantt_last_history_event"):
        return True
    state.gantt_last_history_event = event
    safe_id, _, nonce = event.removeprefix(EVENT_PREFIX).partition(":")
    group = groups.get(safe_mapping.get(safe_id)) if nonce else None
    if group:
        state.gantt_pending_history = (
            group.get("ProjectDisplay") or group["Project"], group["Date"],
            group["StartTime"], group["EndTime"], list(group["AssignmentIds"]),
        )
        state.skip_remote_sync_once = True
        st.rerun()
    return True


def _local_time(timestamp):
    try:
        stamp = datetime.fromisoformat(timestamp)
        return stamp.astimezone(ZoneInfo("Europe/Athens")).strftime("%d/%m/%Y · %H:%M")
    except (TypeError, ValueError):
        return str(timestamp or "")


def _entries_html(entries):
    from audit_display import grouped_bar_activity

    events = []
    for entry in entries:
        timestamp = escape(_local_time(entry["timestamp"]))
        username = escape(str(entry.get("username") or "Άγνωστος"))
        sections = []
        for heading, changes in grouped_bar_activity(entry["changes"]):
            title = f'<p class="gantt-history-heading">{escape(heading)}</p>'
            items = []
            for description, employees in changes:
                staff = ""
                if employees:
                    staff = f'<span class="gantt-history-staff">{escape(", ".join(employees))}</span>'
                items.append(f"<li>{escape(description)}{staff}</li>")
            section = title + (f"<ul>{''.join(items)}</ul>" if items else "")
            sections.append(f"<section>{section}</section>")
        events.append(
            f"<details><summary>{timestamp} · {username}</summary>"
            f'<div class="gantt-history-detail">{"".join(sections)}</div></details>'
        )
    return f'<div class="gantt-history">{"".join(events)}</div>'


def show_pending():
    import streamlit as st

    selection = st.session_state.pop("gantt_pending_history", None)
    if not selection or not can_view(st.session_state):
        return

    import utils
    from assignment_audit import fetch_bar_activity

    @st.dialog("Ιστορικό μπάρας", width="large")
    def show():
        project, day, start, end, assignment_ids = selection
        st.html(HISTORY_CSS)
        with st.container(key="gantt_bar_history"):
            bar = escape(f"{project} · {day:%d/%m/%Y} · {start}–{end}")
            st.html(f'<p class="gantt-history-bar">{bar}</p>')
        if utils.supabase is None:
            st.warning("Η σύνδεση με τη βάση δεν είναι διαθέσιμη.")
            return
        try:
            with st.spinner("Φόρτωση ιστορικού…"):
                entries = fetch_bar_activity(utils.supabase, assignment_ids)
        except Exception:
            st.error("Δεν ήταν δυνατή η φόρτωση του ιστορικού. Δοκίμασε ξανά από το μενού της μπάρας.")
            return
        if not entries:
            st.info("Δεν υπάρχουν ακόμη καταγεγραμμένες αλλαγές με σύνδεση σε αυτή τη μπάρα.")
            return
        st.html(_entries_html(entries))

    show()
