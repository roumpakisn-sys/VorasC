"""Show the result of a confirmed Gantt placement after the form reruns."""

import streamlit as st


STATE_KEY = "gantt_placement_receipt"
WEEKDAYS = ("τη Δευτέρα", "την Τρίτη", "την Τετάρτη", "την Πέμπτη",
            "την Παρασκευή", "το Σάββατο", "την Κυριακή")


def clear(view):
    receipt = st.session_state.get(STATE_KEY)
    if receipt and receipt["view"] == view:
        st.session_state.pop(STATE_KEY, None)


def remember(view, project_name, saved):
    targets = {}
    for row in saved:
        # A placement with several employees still creates just one bar per day.
        targets.setdefault(row["date"], str(row["id"]))
    if targets:
        st.session_state[STATE_KEY] = {
            "view": view,
            "project_name": project_name,
            "targets": targets,
        }


def render(view, on_open):
    receipt = st.session_state.get(STATE_KEY)
    if not receipt or receipt["view"] != view:
        return

    targets = receipt["targets"]
    days = sorted(targets)
    day = days[0]
    project_name = receipt["project_name"]
    if len(days) == 1:
        message = f"Το {project_name} καταχωρήθηκε {WEEKDAYS[day.weekday()]} {day:%d/%m/%Y}."
    else:
        message = f"Το {project_name} καταχωρήθηκε σε {len(days)} ημερομηνίες."
        day = st.selectbox(
            "Ημερομηνία καταχώρησης",
            days,
            format_func=lambda value: f"{WEEKDAYS[value.weekday()]} {value:%d/%m/%Y}",
            key=f"{view}_placement_receipt_date_{targets[day]}",
        )

    confirmation, action = st.columns([3, 2], vertical_alignment="center")
    confirmation.success(message)
    action.button(
        "Άνοιγμα μπάρας",
        key=f"{view}_open_saved_placement",
        on_click=on_open,
        args=(day, targets[day]),
    )
