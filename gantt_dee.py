"""Prepare a printable Globe work confirmation from a scheduled Gantt bar."""

import json
from functools import lru_cache
from pathlib import Path
import re
import unicodedata


EVENT_PREFIX = "gantt_bar_dee:"
TITLE = "GLOBE ΔΕΕ ΜΑΣΟΥΤΗ"
BUTTON = f"<button type='button' data-gantt-dee>{TITLE}</button>"
LINK = (
    "<a href='javascript:void(0);' id='gantt-dee-event' "
    f"data-gantt-dee-event='{EVENT_PREFIX}' hidden></a>"
)
_TEMPLATE = Path(__file__).with_name("assets") / "dee_globe.html"
_STORE_CODE = re.compile(r"^(?P<name>.+?)\s*\((?P<code>[0-9]+)\)\s*$")


@lru_cache(maxsize=1)
def _template():
    return _TEMPLATE.read_text(encoding="utf-8")


def _work_description(group):
    from periodic_visits import split_notes

    _, link = split_notes(group.get("Notes_Raw"))
    name = link["name"] if link else ""
    hint = unicodedata.normalize("NFD", f"{name} {group.get('Project', '')}".upper())
    hint = "".join(char for char in hint if not unicodedata.combining(char))
    if "ΥΑΛΟΠΙΝΑΚ" in hint:
        return "Καθαρισμός υαλοπινάκων"
    if group.get("IsGeneral") or "ΓΕΝΙΚΟ" in hint:
        return "Γενικός καθαρισμός"
    return name


def prefill(group, employees_by_id):
    project = group["Project"]
    store = _STORE_CODE.fullmatch(project)
    address = (group.get("ProjectDetails") or {}).get("address", "")
    day = group["Date"].strftime("%d/%m/%Y")
    staff = [
        employee["name"]
        for employee_id in dict.fromkeys(group.get("EmployeeIds", ()))
        if employee_id and (employee := employees_by_id.get(employee_id)) and employee.get("name")
    ]
    crew = ", ".join(staff)
    if len(crew) > 125:
        crew = f"Βλ. φύλλο 3 · {len(staff)} εργαζόμενοι"
    cancelled = bool(group.get("is_cancelled"))
    arrival = group.get("ArrivalTime") or group["StartTime"]
    departure = group["EndTime"]
    actual = group.get("ActualHours")
    hours = f"{actual:g}".replace(".", ",") if actual is not None else ""
    workers = [[name, day, arrival, departure, hours] for name in staff]
    if cancelled:
        workers = [[name, day, "", "", ""] for name in staff]

    return {
        "fields": {
            "customer": project,
            "site": address or project,
            "crew": crew,
            "date": day,
            "description": _work_description(group),
            "shop-code": store["code"] if store else "",
            "shop-name": store["name"].strip() if store else project,
            "shop-address": address,
        },
        "supervisor": (group.get("SupportRoles") or {}).get("supervisor", ""),
        "workers": workers,
        "cancelled": cancelled,
        "context": f"{project} · {day}. Έλεγξε τα στοιχεία και τις ώρες πριν από την εκτύπωση.",
    }


def editor_html(group, employees_by_id):
    data = json.dumps(prefill(group, employees_by_id)).replace("<", "\\u003c")
    return _template().replace("<!-- DEE_PREFILL -->", data, 1)


def without_dee_menu(chart_html):
    return chart_html.replace(BUTTON, "").replace(LINK, "")


def handle_click(event, safe_mapping, groups, *, enabled):
    if not event or not event.startswith(EVENT_PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    if not enabled or event == state.get("gantt_last_dee_event"):
        return True
    state.gantt_last_dee_event = event
    safe_id, _, nonce = event.removeprefix(EVENT_PREFIX).partition(":")
    group = groups.get(safe_mapping.get(safe_id)) if nonce else None
    if not group:
        return True

    from streamlit.components.v1 import html

    @st.dialog(TITLE, width="large")
    def show_dee():
        html(editor_html(group, state.get("emp_map", {})), height=680, scrolling=True)

    show_dee()
    return True
