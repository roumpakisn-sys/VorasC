"""Week-scoped Gantt selections and a single, reviewed assignment batch."""
from datetime import timedelta
import hashlib
from html import escape
import json
from pathlib import Path
import re

import config
from assignment_policy import interval
from availability_rules import mins
from gantt_staff_transfer import plan_add_to_bar, remove_from_bar
from gantt_time_drag import START_MINUTE, END_MINUTE
import placement_confirmation
import placement_hours


DIALOG_CSS = Path(__file__).with_suffix(".css")
FIELD_ICONS = {
    "Ωράριο": "schedule",
    "Προσωπικό": "group",
    "Αλλαγή χρώματος": "palette",
    "Διαγράμμιση ως ακυρωμένη": "format_strikethrough",
    "Παρατηρήσεις": "notes",
}
PREFIX = "gantt_bulk:"
STALE = "Η επιλογή έχει αλλάξει. Επίλεξε ξανά τις μπάρες στο Gantt."
LIMIT = "Η μαζική αλλαγή χωρά έως 80 εγγραφές προσωπικού. Επίλεξε λιγότερες μπάρες."


def render_mode(clear_selection):
    import streamlit as st

    def reset():
        state = st.session_state
        if state.gantt_bulk_mode:
            state.gantt_staff_transfer_mode = False
            state.gantt_time_drag_mode = False
            for key in ("gantt_transfer_source", "gantt_transfer_target", "gantt_transfer_staff"):
                state.pop(key, None)
        clear_selection()

    return st.toggle("Πολλαπλή επιλογή", key="gantt_bulk_mode", on_change=reset,
                     help="Κλικ για επιλογή ή αποεπιλογή μπάρας. Έως 80 εγγραφές προσωπικού ανά αποθήκευση.")


def controls(token):
    # Only the interactive iframe receives these controls. The export stays clean.
    return f"""
    <style>
      .gantt-bulk {{ display:flex; align-items:center; flex-wrap:wrap; gap:8px;
        margin:0 0 6px; font:600 13px system-ui,sans-serif; color:var(--gantt-text,#223555); }}
      .gantt-bulk button {{ border-radius:16px; padding:6px 14px; cursor:pointer; font:inherit;
        border:1px solid var(--gantt-frame,#cbd5e1); color:inherit; background:var(--gantt-header,#edf3fa); }}
      .gantt-bulk button[data-edit] {{ background:#17665f; color:white; border-color:#17665f; }}
      .gantt-bulk button:disabled {{ opacity:.55; cursor:default; }}
      .gantt-bulk button:hover:enabled {{ filter:brightness(1.1); }}
      .gantt-bulk output {{ font-variant-numeric:tabular-nums; }}
      #gantt-master-container .mygantt-bar[aria-pressed=true] {{
        outline:2px solid #142b54 !important; outline-offset:-2px !important;
        box-shadow:inset 0 0 0 4px white !important; z-index:24 !important; }}
      #gantt-master-container .mygantt-bar[aria-pressed=true]::after {{
        content:'✓'; position:absolute; top:1px; left:1px; width:17px; height:17px;
        color:white; background:#142b54; border-radius:0 0 8px; font:700 13px/17px system-ui; }}
    </style>
    <div id="gantt-bulk-tools" class="gantt-bulk" data-gantt-bulk="{escape(PREFIX + token, quote=True)}">
      <span>Επιλεγμένες μπάρες <output>0</output></span>
      <button type="button" data-edit disabled>Μαζική επεξεργασία</button>
      <button type="button" data-clear disabled>Καθαρισμός επιλογής</button>
      <span data-stale role="status" hidden>{STALE}</span>
      <a href="javascript:void(0);" id="gantt-bulk-event" hidden></a>
    </div>"""


def _bar_id(token, key, group, by_id):
    rows = [by_id.get(i) for i in sorted(group["AssignmentIds"], key=str)]
    payload = json.dumps([token, key, rows], default=str, sort_keys=True)
    return "bar_" + hashlib.sha256(payload.encode()).hexdigest()[:32]


def bar_ids(groups, assignments, token):
    """A membership or row change must invalidate a pick, even if its group key is unchanged."""
    by_id = {row["id"]: row for row in assignments}
    return {key: _bar_id(token, key, group, by_id) for key, group in groups.items()}


def selection(event, token, mapping, groups, assignments):
    scope, _, payload = event.removeprefix(PREFIX).partition(":")
    nonce, _, values = payload.partition(":")
    ids = values.split(",")
    if (not event.startswith(PREFIX) or not token or scope != token or not nonce
            or len(set(ids)) != len(ids) or any(i not in mapping for i in ids)):
        raise ValueError(STALE)
    chosen = [groups[mapping[i]] for i in ids]
    row_ids = [i for group in chosen for i in group["AssignmentIds"]]
    if len(row_ids) > 80:
        raise ValueError(LIMIT)
    by_id = {r["id"]: r for r in assignments}
    if (any(not g["AssignmentIds"] for g in chosen) or len(set(row_ids)) != len(row_ids)
            or any(i not in by_id for i in row_ids)):
        raise ValueError(STALE)
    if any(_bar_id(token, mapping[i], g, by_id) != i for i, g in zip(ids, chosen)):
        raise ValueError(STALE)
    return set(ids), [(g, [dict(by_id[i]) for i in g["AssignmentIds"]]) for g in chosen]


def _hours(row, delta, start, end, arrival):
    if delta:
        first, last = interval(row)
        day = first.date()
        first += timedelta(minutes=delta)
        last += timedelta(minutes=delta)
        if first.date() != day:
            raise ValueError("Η έναρξη πρέπει να παραμείνει στην ίδια ημέρα.")
        start, end = first.strftime("%H:%M"), last.strftime("%H:%M")
        if row.get("arrivalTime"):
            minute = mins(row["arrivalTime"])
            if minute is None or not 0 <= minute + delta < END_MINUTE:
                raise ValueError("Η προσέλευση πρέπει να παραμείνει στην ίδια ημέρα.")
            hour, minute = divmod(minute + delta, 60)
            arrival = f"{hour:02d}:{minute:02d}"
    updates = {k: v for k, v in (("startTime", start), ("endTime", end), ("arrivalTime", arrival))
               if v is not None and mins(row.get(k)) != mins(v)}
    if start or end:
        first, last = interval({**row, **updates})
        if mins(first) < START_MINUTE or (last.date() > first.date() and mins(last) >= START_MINUTE):
            raise ValueError("Το νέο ωράριο ξεπερνά τα όρια της ημέρας του Gantt (04:00–03:59).")
    return updates


def plan(selected, *, delta=0, start=None, end=None, arrival=None, color=None, note="",
         worker=None, replace=None, remove=(), cancel_reason=None):
    """Transform copies of every slot. Do not flatten worker notes or unrelated bar metadata."""
    if remove and (worker or replace):
        raise ValueError("Επίλεξε μία ενέργεια προσωπικού.")
    note = note.strip()
    if "[" in note and ":" in note:
        raise ValueError("Γράψε την παρατήρηση χωρίς αγκύλες. Χρησιμοποιούνται για ειδικά πεδία.")
    result = []
    for group, rows in selected:
        label = f"{group['Date']:%d/%m} · {group['Project']}"
        updates = {}
        if delta or start or end or arrival:
            try:
                updates.update(_hours(rows[0], delta, start, end, arrival))
            except ValueError as exc:
                raise ValueError(f"{label} · {exc}") from exc
        if color:
            updates.update(colorName=color, colorHex=config.BASIC_COLORS[color])
        crew = {r.get("employeeId") for r in rows}
        proposed = [dict(row) for row in rows]
        removed = {eid for eid in remove if eid and eid in crew}
        stadium = group.get("IsStadium") or group.get("MatchOpponent")
        if removed:
            proposed = remove_from_bar(rows, removed)
            if stadium and not any(r.get("employeeId") for r in proposed):
                for row in proposed:
                    row["notes"] = placement_hours.combine_notes(row.get("notes"), None)
        elif worker and (not replace or replace in crew):
            if group.get("is_cancelled"):
                raise ValueError(f"{label} · Δεν αλλάζει προσωπικό σε ακυρωμένη βάρδια.")
            if worker in crew:
                raise ValueError(f"{label} · Ο εργαζόμενος υπάρχει ήδη στη μπάρα.")
            if replace:
                if stadium:
                    raise ValueError(f"{label} · Άλλαξε το προσωπικό από τις παρουσίες του γηπέδου.")
                for row in proposed:
                    if row.get("employeeId") == replace:
                        row["employeeId"] = worker
            else:
                _, proposed = plan_add_to_bar(rows, group, [worker])
                if stadium:
                    for row in proposed:
                        if row.get("employeeId") == worker:
                            row["notes"] = placement_hours.combine_notes(row.get("notes"), None)
        for row in proposed:
            row.update(updates)
            if cancel_reason is not None:
                previous = row.get("cancel_reason") if row.get("is_cancelled") else ""
                row.update(is_cancelled=True, cancel_reason=cancel_reason.strip() or previous or "")
                if placement_confirmation.split_notes(row.get("notes"))[1] is not None:
                    row["notes"] = placement_confirmation.combine_notes(row["notes"], None)
            if note:
                row["notes"] = " | ".join(filter(None, (row.get("notes"), note)))
        result.append((group, rows, proposed))
    if sum(len(after) for _, _, after in result) > 80:
        raise ValueError(LIMIT)
    return result


def _selection_html(selected):
    days = [group["Date"] for group, _ in selected]
    first, last = min(days), max(days)
    dates = f"{last:%d/%m/%Y}" if first == last else f"{first:%d/%m} – {last:%d/%m/%Y}"
    count = "1 επιλεγμένη μπάρα" if len(selected) == 1 else f"{len(selected)} επιλεγμένες μπάρες"
    return (
        '<header class="gb-selection">'
        f'<strong>{count}</strong><span>{dates}</span></header>'
    )


def _swatch(color):
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", str(color)):
        return ""
    return f'<i class="gb-swatch" aria-hidden="true" style="background-color:{color}"></i>'


def _preview(group, rows, proposed, names, note=""):
    def schedule(row):
        return escape(f"{str(row['startTime'])[:5]}–{str(row['endTime'])[:5]}")

    def crew(records):
        members = [str(names.get(r["employeeId"], r["employeeId"])) for r in records if r.get("employeeId")]
        return escape(", ".join(members) or "Χωρίς προσωπικό")

    old = rows[0]
    day = group["Date"]
    weekday = ("Δευ", "Τρί", "Τετ", "Πέμ", "Παρ", "Σάβ", "Κυρ")[day.weekday()]
    project = escape(str(group.get("ProjectDisplay") or group["Project"]))
    mark = _swatch(group.get("ColorHex") or old.get("colorHex"))
    changes = []
    if not proposed:
        changes.append("Οριστική διαγραφή μπάρας")
    else:
        new = proposed[0]
        if schedule(old) != schedule(new):
            changes.append(f"{schedule(old)} → {schedule(new)}")
        if mins(old.get("arrivalTime")) != mins(new.get("arrivalTime")):
            changes.append(f"Προσέλευση {escape(str(new['arrivalTime'])[:5])}")
        if (old.get("colorName"), old.get("colorHex")) != (new.get("colorName"), new.get("colorHex")):
            previous = escape(str(old.get("colorName") or "Προεπιλογή"))
            color = escape(str(new.get("colorName") or "Προεπιλογή"))
            changes.append(f'{previous} → {_swatch(new.get("colorHex"))}{color}')
        if [r.get("employeeId") for r in rows] != [r.get("employeeId") for r in proposed]:
            changes.append(f"Νέα ομάδα · {crew(proposed)}")
        if new.get("is_cancelled") and (not old.get("is_cancelled") or old.get("cancel_reason") != new.get("cancel_reason")):
            reason = escape(str(new.get("cancel_reason") or ""))
            changes.append("Διαγράμμιση" + (f" · {reason}" if reason else ""))
        if note:
            changes.append(f"Παρατήρηση · {escape(note)}")
    details = "".join(f"<li>{change}</li>" for change in changes)
    status = f"<ul>{details}</ul>" if changes else '<span class="gb-muted">Καμία</span>'
    return (
        f'<tr><td data-label="Ημέρα"><time datetime="{day.isoformat()}">{weekday} {day:%d/%m}</time></td>'
        f'<th scope="row" data-label="Έργο">{mark}{project}</th>'
        f'<td data-label="Ωράριο">{schedule(old)}</td>'
        f'<td data-label="Προσωπικό">{crew(rows)}</td>'
        f'<td data-label="Αλλαγές">{status}</td></tr>'
    )


def _preview_html(changes, names, note, deleting):
    count = sum(before != after for _, before, after in changes)
    body = "".join(_preview(*part, names, note) for part in changes)
    title = "Προεπισκόπηση διαγραφής" if deleting else "Προεπισκόπηση αλλαγών"
    return (
        f'<section class="gb-review{" gb-delete" if deleting else ""}">'
        f'<header><strong>{title}</strong><span role="status">{count} από {len(changes)}</span></header>'
        f'<div class="gb-scroll" tabindex="0" role="region" aria-label="{title}">'
        '<table><thead><tr><th scope="col">Ημέρα</th><th scope="col">Έργο</th>'
        '<th scope="col">Ωράριο</th><th scope="col">Προσωπικό</th>'
        f'<th scope="col">Αλλαγές</th></tr></thead><tbody>{body}</tbody></table></div></section>'
    )


def _inputs(st, selected, names, active, key):
    actions, summary = st.columns(2, vertical_alignment="center")
    mode = actions.radio("Ενέργεια", ["Επεξεργασία", "Μαζική διαγραφή"], horizontal=True,
                         label_visibility="collapsed", key=f"{key}_action")
    summary.html(_selection_html(selected))
    if mode == "Μαζική διαγραφή":
        return {"delete_bars": True}, False
    st.html('<div class="gb-fields"><strong>Πεδία για αλλαγή</strong>'
            '<span>Μπορείς να επιλέξεις περισσότερα από ένα.</span></div>')
    options = st.pills("Πεδία για αλλαγή", list(FIELD_ICONS), label_visibility="collapsed",
                       format_func=lambda field: f":material/{FIELD_ICONS[field]}: {field}",
                       selection_mode="multi", key=f"{key}_fields")
    values = {}
    if "Ωράριο" in options:
        mode = st.radio("Ωράριο", ["Μετατόπιση", "Κοινές ώρες"], horizontal=True, key=f"{key}_mode")
        if mode == "Μετατόπιση":
            values["delta"] = st.number_input("Λεπτά μετατόπισης μαζί με την προσέλευση (π.χ. −30 ή 60)",
                                              -1435, 1435, 0, step=5, key=f"{key}_delta")
        else:
            st.caption("Τα κενά πεδία διατηρούν την ώρα κάθε μπάρας.")
            for col, field, label in zip(st.columns(3), ("start", "end", "arrival"),
                                         ("Έναρξη", "Λήξη", "Προσέλευση")):
                value = col.time_input(label, value=None, step=300, key=f"{key}_{field}")
                if value:
                    values[field] = value.strftime("%H:%M")
    if "Προσωπικό" in options:
        current = {r["employeeId"] for _, rows in selected for r in rows if r.get("employeeId")}
        action = st.radio("Ενέργεια προσωπικού", ["Προσθήκη ή αντικατάσταση", "Αφαίρεση προσωπικού"],
                          horizontal=True, key=f"{key}_staff_action")
        if action == "Αφαίρεση προσωπικού":
            everyone = st.checkbox("Αφαίρεση όλου του προσωπικού", key=f"{key}_everyone")
            values["remove"] = current if everyone else st.multiselect(
                "Εργαζόμενοι για αφαίρεση", sorted(current, key=lambda e: names.get(e, e)),
                format_func=lambda e: names.get(e, e), key=f"{key}_remove")
            st.caption("Οι μπάρες παραμένουν στο Gantt, ακόμη κι αν μείνουν χωρίς προσωπικό.")
        else:
            left, right = st.columns(2)
            source = left.selectbox("Εργαζόμενος προς αντικατάσταση", [None, *sorted(current, key=lambda e: names.get(e, e))],
                                    format_func=lambda e: names.get(e, e) if e else "Προσθήκη σε όλες τις μπάρες",
                                    key=f"{key}_source")
            values["replace"] = source
            values["worker"] = right.selectbox("Νέος εργαζόμενος", [e for e in active if e != source],
                                                format_func=names.get, index=None, placeholder="Επιλογή εργαζομένου",
                                                key=f"{key}_worker")
            if source:
                st.caption("Η αντικατάσταση αφορά μόνο τις μπάρες όπου έχει τοποθετηθεί ο συγκεκριμένος εργαζόμενος.")
    if "Διαγράμμιση ως ακυρωμένη" in options:
        values["cancel_reason"] = st.text_input("Αιτία ακύρωσης", key=f"{key}_reason",
                                                placeholder="Προαιρετική · ισχύει για όλες τις επιλεγμένες μπάρες")
        st.caption("Με κενή αιτία διατηρείται τυχόν προηγούμενη αιτία ακύρωσης.")
    if "Αλλαγή χρώματος" in options:
        values["color"] = st.selectbox("Νέο χρώμα", list(config.BASIC_COLORS), index=None,
                                        placeholder="Επιλογή χρώματος", key=f"{key}_color")
    if "Παρατηρήσεις" in options:
        values["note"] = st.text_input("Προσθήκη στις υπάρχουσες παρατηρήσεις", key=f"{key}_note").strip()
    incomplete = (("Προσωπικό" in options and not (values.get("worker") or values.get("remove")))
                  or ("Αλλαγή χρώματος" in options and not values["color"])
                  or ("Παρατηρήσεις" in options and not values["note"])
                  or ("Ωράριο" in options and not any(values.get(k) for k in ("start", "end", "arrival", "delta"))))
    return values, incomplete


def handle_event(event, token, mapping, groups, save, clear_selection):
    if not event or not event.startswith(PREFIX):
        return
    import streamlit as st

    state = st.session_state
    owner = state.get("current_user")

    def allowed():
        return (owner and owner != "TAN" and state.get("authenticated")
                and owner == state.get("current_user") and state.get("gantt_bulk_mode"))

    if not allowed() or state.get("gantt_bulk_handled") == event:
        return
    state.gantt_bulk_handled = event
    try:
        picked, selected = selection(event, token, mapping, groups, state.assignments)
    except ValueError as exc:
        st.warning(str(exc))
        return
    key = "bulk_" + hashlib.sha256(event.encode()).hexdigest()[:16]
    names = {e["id"]: e["name"] for e in state.employees}
    active = [e["id"] for e in state.employees if e.get("status", "Ενεργός") == "Ενεργός"]

    @st.dialog("Μαζική επεξεργασία μπαρών", width="large")
    def review():
        if not allowed() or not picked.issubset(state.get("gantt_bulk_visible", ())):
            st.warning(STALE)
            return
        st.html(DIALOG_CSS)
        values, incomplete = _inputs(st, selected, names, active, key)
        deleting = values.get("delete_bars", False)
        try:
            changes = [(g, rows, []) for g, rows in selected] if deleting else plan(selected, **values)
        except ValueError as exc:
            st.error(str(exc))
            return
        st.html(_preview_html(changes, names, values.get("note"), deleting))
        changed = [(old, new) for _, old, new in changes if old != new]
        label = f"Επιβεβαίωση αλλαγών ({len(changed)})"
        if deleting:
            st.html('<aside class="gb-warning" role="alert">Η διαγραφή αφαιρεί τις επιλεγμένες μπάρες '
                    'μαζί με όλες τις τοποθετήσεις τους από το Gantt.</aside>')
            incomplete = not st.checkbox("Επιβεβαιώνω την οριστική διαγραφή των επιλεγμένων μπαρών",
                                         key=f"{key}_approve_delete")
            label = f"Οριστική διαγραφή ({len(selected)})"
        cancel, confirm = st.columns(2)
        if cancel.button("Ακύρωση", width="stretch", key=f"{key}_cancel"):
            st.rerun()
            return
        button_key = f"{key}_delete" if deleting else f"{key}_confirm"
        confirmed = confirm.button(label, type="primary", width="stretch", key=button_key,
                                   icon=":material/delete:" if deleting else ":material/check:",
                                   disabled=incomplete or not changed)
        if not confirmed or incomplete or not changed:
            return
        before = [row for old, _ in changed for row in old]
        after = [row for _, new in changed for row in new]
        result = save(before, [], delete_bars=True) if deleting else save(before, after)
        if result is not None:
            clear_selection()
            st.toast(f"Διαγραμμένες μπάρες · {len(changed)}" if deleting else f"Ενημερωμένες μπάρες · {len(changed)}")
            st.rerun()

    review()
