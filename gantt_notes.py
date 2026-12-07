from datetime import date, timedelta
from time import monotonic
from uuid import uuid4

import streamlit as st


TABLE = "user_preferences"
KEY_PREFIX = "gantt_note:"
CACHE_KEY = "gantt_week_notes_cache"
TYPES = {"reminder": "Υπενθύμιση", "appointment": "Ραντεβού"}
MAX_LENGTH = 300


def _week_key(day):
    return f"{KEY_PREFIX}{day.isoformat()}:"


def load_week(client, username, start):
    rows = (
        client.table(TABLE).select("preference_key,preference_value")
        .eq("username", username)
        .gte("preference_key", _week_key(start))
        .lt("preference_key", _week_key(start + timedelta(days=7)))
        .execute().data
    )
    notes = []
    for row in rows or []:
        value = row["preference_value"]
        if not isinstance(value, dict) or value.get("kind") not in TYPES or not isinstance(value.get("text"), str):
            continue
        day = date.fromisoformat(row["preference_key"].removeprefix(KEY_PREFIX).partition(":")[0])
        notes.append((day, value))
    return sorted(notes, key=lambda note: (note[0], note[1]["time"] or ""))


def save_note(client, username, day, kind, clock, text, note_id):
    text = text.strip()
    if not text:
        raise ValueError("Γράψε πρώτα τη σημείωση ή το θέμα του ραντεβού.")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"Το κείμενο μπορεί να έχει έως {MAX_LENGTH} χαρακτήρες.")
    if kind == "appointment" and clock is None:
        raise ValueError("Διάλεξε ώρα για το ραντεβού.")
    value = {"kind": kind, "time": clock.isoformat(timespec="minutes") if clock is not None else None, "text": text}
    result = client.table(TABLE).upsert(
        {"username": username, "preference_key": f"{_week_key(day)}{note_id}", "preference_value": value},
        on_conflict="username,preference_key",
    ).execute()
    if not result.data:
        raise RuntimeError("The note write did not return a saved row.")


@st.fragment
def render(client, start, selected_day, view):
    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or owner in (None, "", "TAN"):
        return

    scope = (owner, start)
    prefix = f"{view}_week_note_{owner}_{start.isoformat()}"
    pending_key = f"{prefix}_pending"
    feedback_key = f"{prefix}_feedback"
    last_day = start + timedelta(days=6)

    def save():
        if not state.get("authenticated") or owner != state.get("current_user"):
            return
        fields = tuple(state[f"{prefix}_{name}"] for name in ("day", "kind", "time", "text"))
        pending = state.get(pending_key)
        note_id = pending[1] if pending and pending[0] == fields else uuid4().hex
        state[pending_key] = (fields, note_id)
        try:
            save_note(client, owner, *fields, note_id)
        except ValueError as exc:
            state[feedback_key] = (False, str(exc))
        except Exception:
            state[feedback_key] = (False, "Η αποθήκευση δεν επιβεβαιώθηκε. Δοκίμασε ξανά.")
        else:
            state.pop(CACHE_KEY, None)
            state.pop(pending_key, None)
            state[f"{prefix}_text"] = ""
            state[feedback_key] = (True, "Η σημείωση αποθηκεύτηκε.")

    notes = []
    unavailable = client is None
    if not unavailable:
        try:
            cached = state.get(CACHE_KEY)
            now = monotonic()
            if not cached or cached[0] != scope or now - cached[1] >= 15:
                cached = (scope, now, load_week(client, owner, start))
                state[CACHE_KEY] = cached
            notes = cached[2]
        except Exception:
            unavailable = True

    label = "Προσωπικές σημειώσεις και ραντεβού"
    if notes:
        label = f"{label} ({len(notes)})"
    with st.expander(label, expanded=bool(notes) or feedback_key in state, icon=":material/event_note:"):
        if unavailable:
            st.warning("Οι σημειώσεις δεν είναι διαθέσιμες αυτή τη στιγμή.")
            return
        if feedback := state.pop(feedback_key, None):
            success, message = feedback
            (st.success if success else st.error)(message)
        for day, note in notes:
            clock = f" · {note['time']}" if note["time"] else ""
            st.text(f"{day:%d/%m} · {TYPES[note['kind']]}{clock} — {note['text']}")
        with st.popover("Προσθήκη σημείωσης", icon=":material/add:"):
            with st.form(f"{prefix}_form", enter_to_submit=False):
                st.radio("Τύπος", tuple(TYPES), format_func=TYPES.__getitem__, horizontal=True, key=f"{prefix}_kind")
                st.date_input("Ημερομηνία", value=selected_day, min_value=start, max_value=last_day,
                              format="DD/MM/YYYY", key=f"{prefix}_day")
                st.time_input("Ώρα", value=None, step=timedelta(minutes=1), key=f"{prefix}_time",
                              help="Υποχρεωτική για ραντεβού, προαιρετική για υπενθύμιση.")
                st.text_area("Σημείωση ή θέμα ραντεβού", max_chars=MAX_LENGTH, key=f"{prefix}_text")
                st.form_submit_button("Αποθήκευση", on_click=save, type="primary")
