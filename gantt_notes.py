from datetime import date, datetime, time, timedelta, timezone
from html import escape
from pathlib import Path
from time import monotonic
from uuid import uuid4

import streamlit as st


TABLE = "user_preferences"
KEY_PREFIX = "gantt_note:"
SHARED_OWNER = "__gantt_shared__"
CACHE_KEY = "gantt_week_notes_cache"
TYPES = {"reminder": "Υπενθύμιση", "appointment": "Ραντεβού"}
VISIBILITY = {"private": "Μόνο στον λογαριασμό μου", "shared": "Σε όλους"}
MAX_LENGTH = 300
CSS = Path(__file__).with_name("gantt_notes.css")
TOOLS_CSS = CSS.with_name("gantt_tools.css")


class NoteChanged(ValueError):
    pass


def _week_key(day):
    return f"{KEY_PREFIX}{day.isoformat()}:"


def load_week(client, username, start):
    rows = (
        client.table(TABLE).select("id,username,preference_key,preference_value,updated_at")
        .in_("username", [username, SHARED_OWNER])
        .gte("preference_key", _week_key(start))
        .lt("preference_key", _week_key(start + timedelta(days=7)))
        .execute().data
    )
    notes = []
    for row in rows or []:
        shared = row["username"] == SHARED_OWNER
        if not shared and row["username"] != username:
            continue
        value = row["preference_value"]
        if not isinstance(value, dict) or value.get("kind") not in TYPES or not isinstance(value.get("text"), str):
            continue
        if shared and value["kind"] != "reminder":
            continue
        day = date.fromisoformat(row["preference_key"].removeprefix(KEY_PREFIX).partition(":")[0])
        notes.append((day, dict(
            value, shared=shared, record_id=row["id"], record_key=row["preference_key"],
            revision=row["updated_at"], owner=value.get("created_by") if shared else username,
        )))
    return sorted(notes, key=lambda note: (note[0], note[1].get("time") or ""))


def visible_week(client, start):
    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or not owner:
        return []
    if client is None:
        return None

    scope = (owner, start)
    cached = state.get(CACHE_KEY)
    now = monotonic()
    if cached and cached[0] == scope and now - cached[1] < 15:
        return cached[2]
    try:
        notes = load_week(client, owner, start)
    except Exception:
        return None
    state[CACHE_KEY] = (scope, now, notes)
    return notes


def _note_value(username, kind, clock, text, employee, shared):
    text = text.strip()
    if not text:
        raise ValueError("Γράψε πρώτα τη σημείωση ή το θέμα του ραντεβού.")
    if len(text) > MAX_LENGTH:
        raise ValueError(f"Το κείμενο μπορεί να έχει έως {MAX_LENGTH} χαρακτήρες.")
    value = {"kind": kind, "time": clock.isoformat(timespec="minutes") if clock is not None else None, "text": text}
    if kind == "appointment":
        if clock is None:
            raise ValueError("Διάλεξε ώρα για το ραντεβού.")
        if employee is None:
            raise ValueError("Διάλεξε άτομο για το ραντεβού.")
        value["employee_id"], value["employee_name"] = employee
    elif kind == "reminder" and shared:
        value["created_by"] = username
        username = SHARED_OWNER
    return username, value


def save_note(client, username, day, kind, clock, text, note_id, *, employee=None, shared=False):
    username, value = _note_value(username, kind, clock, text, employee, shared)
    result = client.table(TABLE).upsert(
        {"username": username, "preference_key": f"{_week_key(day)}{note_id}", "preference_value": value},
        on_conflict="username,preference_key",
    ).execute()
    if not result.data:
        raise RuntimeError("The note write did not return a saved row.")
    if username == SHARED_OWNER:
        from utils import touch_app_sync_state
        touch_app_sync_state()


def _can_edit(note, username):
    return bool(note.get("record_id") and note.get("revision") and note.get("owner") == username)


def update_note(client, username, original, day, clock, text, *, employee=None, shared=False):
    if not _can_edit(original, username):
        raise ValueError("Μόνο ο δημιουργός μπορεί να επεξεργαστεί την καταχώρηση.")
    owner, value = _note_value(username, original["kind"], clock, text, employee, shared)
    note_id = original["record_key"].rsplit(":", 1)[-1]
    query = (
        client.table(TABLE).update({
            "username": owner,
            "preference_key": f"{_week_key(day)}{note_id}",
            "preference_value": value,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        .eq("id", original["record_id"])
        .eq("username", SHARED_OWNER if original["shared"] else username)
        .eq("preference_key", original["record_key"])
        .eq("updated_at", original["revision"])
    )
    if original["shared"]:
        query = query.eq("preference_value->>created_by", username)
    if not query.execute().data:
        raise NoteChanged("Η καταχώρηση έχει αλλάξει. Επίλεξέ την ξανά για επεξεργασία.")
    if original["shared"] or owner == SHARED_OWNER:
        from utils import touch_app_sync_state
        touch_app_sync_state()


def _notes_html(notes, employee_names):
    cards = []
    for day, note in notes:
        kind = note["kind"]
        clock = note.get("time")
        time_tag = f'<time datetime="{day.isoformat()}T{escape(clock)}">{escape(clock)}</time>' if clock else ""
        person = employee_names.get(note.get("employee_id")) or note.get("employee_name")
        person_tag = f'<span class="gantt-note-person">Με {escape(person)}</span>' if person else ""
        visibility = VISIBILITY["shared" if note.get("shared") else "private"]
        cards.append(f"""
            <li class="gantt-note-card gantt-note-{kind}">
                <div class="gantt-note-date">
                    <time datetime="{day.isoformat()}">{day:%d/%m}</time>{time_tag}
                </div>
                <div class="gantt-note-body">
                    <div class="gantt-note-details">
                        <strong>{TYPES[kind]}</strong>{person_tag}
                        <span class="gantt-note-visibility">{visibility}</span>
                    </div>
                    <p>{escape(note["text"])}</p>
                </div>
            </li>
        """)
    return '<ul class="gantt-note-list" role="list">' + "".join(cards) + "</ul>"


def chart_notes(client, start):
    notes = visible_week(client, start)
    if not notes:
        return {}
    employee_names = {
        employee["id"]: employee.get("name")
        for employee in st.session_state.get("employees", []) if "id" in employee
    }
    by_day = {}
    for day, note in notes:
        kind = note["kind"]
        clock = note.get("time")
        time_tag = f"<time datetime='{day.isoformat()}T{escape(clock)}'>{escape(clock)}</time>" if clock else ""
        person = employee_names.get(note.get("employee_id")) or note.get("employee_name")
        person_tag = f"<span class='gantt-day-note-person'>Με {escape(person)}</span>" if person else ""
        by_day.setdefault(day, []).append(
            f"<li class='gantt-day-note' data-kind='{kind}'>"
            f"<div class='gantt-day-note-heading'><strong>{TYPES[kind]}</strong>{time_tag}</div>"
            f"<div class='gantt-day-note-text'>{escape(note['text'])}</div>{person_tag}</li>"
        )
    return {
        day: "<aside class='gantt-day-notes' aria-label='Σημειώσεις και ραντεβού'><ul role='list'>"
        + "".join(items) + "</ul></aside>"
        for day, items in by_day.items()
    }


def _note_form(prefix, day, kind, employee_names, submit, *, original=None):
    initial = original or {}
    with st.form(f"{prefix}_form", enter_to_submit=False):
        st.date_input("Ημερομηνία", value=day, format="DD/MM/YYYY", key=f"{prefix}_day")
        clock = initial.get("time")
        st.time_input("Ώρα", value=time.fromisoformat(clock) if clock else None, step=timedelta(minutes=1),
                      key=f"{prefix}_time", help="Υποχρεωτική για ραντεβού, προαιρετική για υπενθύμιση.")
        if kind == "appointment":
            ordered = sorted(employee_names, key=lambda employee_id: employee_names[employee_id].casefold())
            assigned = initial.get("employee_id")
            st.selectbox("Άτομο", ordered, index=ordered.index(assigned) if assigned in employee_names else None,
                         format_func=employee_names.__getitem__, placeholder="Επίλεξε εργαζόμενο",
                         key=f"{prefix}_employee")
        else:
            st.radio("Ορατότητα", tuple(VISIBILITY), index=int(bool(initial.get("shared"))),
                     format_func=VISIBILITY.__getitem__, key=f"{prefix}_visibility")
        st.text_area("Σημείωση ή θέμα ραντεβού", value=initial.get("text", ""), max_chars=MAX_LENGTH,
                     key=f"{prefix}_text")
        st.form_submit_button("Αποθήκευση αλλαγών" if original else "Αποθήκευση", on_click=submit,
                              args=(prefix, kind, employee_names, original), type="primary")


@st.fragment
def render(client, start, selected_day, view, *, editable):
    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or not owner:
        return
    editable = editable and owner != "TAN"

    prefix = f"{view}_week_note_{owner}_{start.isoformat()}"
    pending_key = f"{prefix}_pending"
    feedback_key = f"{prefix}_feedback"
    refresh_key = f"{prefix}_refresh_chart"
    edit_choice_key = f"{prefix}_edit_choice"
    edit_snapshot_key = f"{prefix}_edit_snapshot"
    refresh_chart = state.pop(refresh_key, False)
    employees = {
        employee["id"]: employee for employee in state.get("employees", [])
        if employee.get("id") is not None and employee.get("name")
    }
    employee_names = {employee_id: employee["name"] for employee_id, employee in employees.items()}
    active_names = {
        employee_id: employee_names[employee_id]
        for employee_id, employee in employees.items() if employee.get("status", "Ενεργός") == "Ενεργός"
    }

    def close_editor():
        state[edit_choice_key] = None
        state.pop(edit_snapshot_key, None)

    def save(form_key, kind, names, original):
        if not editable or not state.get("authenticated") or owner != state.get("current_user"):
            return
        day, clock, text = (state[f"{form_key}_{name}"] for name in ("day", "time", "text"))
        employee_id = state.get(f"{form_key}_employee") if kind == "appointment" else None
        employee = (employee_id, names[employee_id]) if employee_id in names else None
        shared = kind == "reminder" and state.get(f"{form_key}_visibility") == "shared"
        try:
            if original:
                update_note(client, owner, original, day, clock, text, employee=employee, shared=shared)
            else:
                selection = (day, kind, clock, text, employee_id, shared)
                pending = state.get(pending_key)
                note_id = pending[1] if pending and pending[0] == selection else uuid4().hex
                state[pending_key] = (selection, note_id)
                save_note(client, owner, day, kind, clock, text, note_id, employee=employee, shared=shared)
        except NoteChanged as exc:
            close_editor()
            state.pop(CACHE_KEY, None)
            state[refresh_key] = True
            state[feedback_key] = (False, str(exc))
        except ValueError as exc:
            state[feedback_key] = (False, str(exc))
        except Exception:
            state[feedback_key] = (False, "Η αποθήκευση δεν επιβεβαιώθηκε. Δοκίμασε ξανά.")
        else:
            state.pop(CACHE_KEY, None)
            if original:
                close_editor()
                state[feedback_key] = (True, f"Οι αλλαγές αποθηκεύτηκαν για τις {day:%d/%m/%Y}.")
            else:
                state.pop(pending_key, None)
                state[f"{form_key}_text"] = ""
                if kind == "appointment":
                    state[f"{form_key}_employee"] = None
                else:
                    state[f"{form_key}_visibility"] = "private"
                state[feedback_key] = (True, f"Η σημείωση αποθηκεύτηκε για τις {day:%d/%m/%Y}.")
            if original or start <= day < start + timedelta(days=7):
                state[refresh_key] = True

    notes = visible_week(client, start)
    unavailable = notes is None
    editable_notes = {
        note["record_id"]: (day, note) for day, note in notes or () if _can_edit(note, owner)
    } if editable else {}

    if not editable and not notes:
        return
    if view == "mobile":
        st.html(TOOLS_CSS)
    st.html(CSS)
    with st.container(key="gantt_tool_notes"), st.expander("Σημειώσεις και ραντεβού"):
        if editable and not unavailable:
            with st.popover("Προσθήκη σημείωσης", icon=":material/add:"):
                kind = st.radio("Τύπος", tuple(TYPES), format_func=TYPES.__getitem__,
                                horizontal=True, key=f"{prefix}_kind")
                _note_form(prefix, selected_day, kind, active_names, save)
        if editable_notes:
            if state.get(edit_choice_key) not in editable_notes:
                close_editor()
            with st.popover("Επεξεργασία καταχώρησης", icon=":material/edit:"):
                def note_label(record_id):
                    day, note = editable_notes[record_id]
                    clock = f" · {note['time']}" if note.get("time") else ""
                    return f"{day:%d/%m} · {TYPES[note['kind']]}{clock} — {' '.join(note['text'].split())}"

                selected = st.selectbox(
                    "Καταχώρηση", tuple(editable_notes), index=None, format_func=note_label,
                    placeholder="Επίλεξε υπενθύμιση ή ραντεβού", key=edit_choice_key,
                )
                if selected:
                    snapshot = state.get(edit_snapshot_key)
                    if not snapshot or snapshot[1]["record_id"] != selected:
                        snapshot = state[edit_snapshot_key] = editable_notes[selected]
                    day, original = snapshot
                    names = active_names.copy()
                    assigned = original.get("employee_id")
                    if assigned is not None and assigned not in names:
                        names[assigned] = employee_names.get(assigned) or original.get("employee_name") or "Άγνωστο άτομο"
                    _note_form(f"{prefix}_edit_{selected}", day, original["kind"], names, save, original=original)
        if unavailable:
            st.warning("Οι σημειώσεις δεν είναι διαθέσιμες αυτή τη στιγμή.")
        if not refresh_chart and (feedback := state.pop(feedback_key, None)):
            success, message = feedback
            (st.success if success else st.error)(message)
        if notes:
            st.html(_notes_html(notes, employee_names))
    if refresh_chart:
        state["skip_remote_sync_once"] = True
        st.rerun()
