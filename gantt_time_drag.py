"""Preview and save time-only changes from the optional Gantt drag mode."""

import base64
import hashlib
from html import escape
import json
import re
from pathlib import Path
from urllib.parse import unquote

from assignment_policy import interval, validate_changes
from assignment_store import AssignmentSaveError, load_context, serial
from availability_rules import mins
from gantt_staff_transfer import _rows


DROP_PREFIX = "gantt_time_drop:"
START_MINUTE = 4 * 60
END_MINUTE = 24 * 60
STEP_MINUTES = 5
_LAST_VISIBLE_END = 28 * 60 - 1
_MODE_KEY = "gantt_time_drag_mode"
_HANDLED_KEY = "gantt_time_drag_handled"


def _metadata(group, rows):
    if group.get("is_cancelled"):
        return None
    start, end = mins(group.get("StartTime")), mins(group.get("EndTime"))
    if start is None or end is None or not START_MINUTE <= start < END_MINUTE or start == end:
        return None
    if end < start:
        end += END_MINUTE
    if end > _LAST_VISIBLE_END:
        return None
    source = json.dumps(serial(sorted(rows, key=lambda row: str(row['id']))), sort_keys=True, default=str)
    return {
        "start": start, "end": end, "arrival": mins(group.get("ArrivalTime")),
        "revision": hashlib.sha256(source.encode()).hexdigest(),
    }


def drag_metadata(groups, assignments):
    by_id = {row["id"]: row for row in assignments}
    metadata = {}
    for key, group in groups.items():
        ids = group.get("AssignmentIds", [])
        if not ids or any(row_id not in by_id for row_id in ids):
            continue
        if data := _metadata(group, [by_id[row_id] for row_id in ids]):
            metadata[key] = data
    return metadata


def _time(minutes):
    hour, minute = divmod(minutes % END_MINUTE, 60)
    return f"{hour:02d}:{minute:02d}"


def plan_change(value, token, safe_mapping, groups, assignments):
    try:
        if not value.startswith(DROP_PREFIX) or len(value) > 1024:
            raise ValueError
        event = json.loads(unquote(value[len(DROP_PREFIX):]))
        mode, delta = event["mode"], event["delta"]
        if (event["token"] != token or mode not in ("move", "resize")
                or type(delta) is not int or not delta or delta % STEP_MINUTES):
            raise ValueError
        group = groups[safe_mapping[event["bar"]]]
    except (IndexError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Η αλλαγή ωραρίου δεν είναι πλέον διαθέσιμη. Επίλεξε ξανά τη μπάρα.") from exc

    before = _rows(group, assignments)
    original = _metadata(group, before)
    if not original or original["revision"] != event.get("revision"):
        raise ValueError("Η μπάρα άλλαξε. Έλεγξε το νέο πρόγραμμα και δοκίμασε ξανά.")

    start = original["start"] + (delta if mode == "move" else 0)
    end = original["end"] + delta
    arrival = original["arrival"]
    if mode == "move" and arrival is not None:
        arrival += delta
        if not 0 <= arrival < END_MINUTE:
            raise ValueError("Η ώρα προσέλευσης πρέπει να μένει στην ίδια ημέρα.")
    if not START_MINUTE <= start < END_MINUTE or not start < end <= _LAST_VISIBLE_END or end - start >= END_MINUTE:
        raise ValueError("Το νέο ωράριο είναι εκτός των ορίων της μπάρας.")

    updates = {"endTime": _time(end)}
    if mode == "move":
        updates["startTime"] = _time(start)
        if arrival is not None:
            updates["arrivalTime"] = _time(arrival)
    return group, [dict(row) for row in before], [dict(row, **updates) for row in before]


def staff_overlaps(before, after, context, projects):
    original_ids = {str(row["id"]) for row in before}
    names = {str(row["id"]): row.get("name") for row in context["employees"]}
    by_worker = {}
    for row in context["assignments"]:
        eid = row.get("employeeId")
        if eid and not row.get("is_cancelled") and str(row["id"]) not in original_ids:
            by_worker.setdefault(str(eid), []).append(row)
    overlaps = []
    for row in after:
        eid = str(row.get("employeeId") or "")
        start, end = interval(row)
        for other in by_worker.get(eid, ()):
            try:
                other_start, other_end = interval(other)
            except ValueError:
                continue  # The existing validation policy reports malformed rows.
            if start < other_end and other_start < end:
                project = (projects.get(other.get("projectId")) or {}).get("name") or "Άλλο έργο"
                overlaps.append(f"{names.get(eid) or eid} · {project} · {other_start:%d/%m %H:%M}–{other_end:%H:%M}")
    return list(dict.fromkeys(overlaps))


def render_mode(clear_selection):
    import streamlit as st

    def reset():
        st.session_state.pop(_HANDLED_KEY, None)
        clear_selection()

    enabled = st.toggle("Ενεργοποίηση αλλαγής ωραρίου", key=_MODE_KEY, on_change=reset)
    if enabled:
        st.caption("Σύρε τη μπάρα για μετακίνηση ή τη δεξιά άκρη της για αλλαγή λήξης. Βήμα 5 λεπτών.")
    return enabled


def open_preview(value, token, safe_mapping, groups, assignments, client, projects, save, clear_selection):
    import streamlit as st

    if value == st.session_state.get(_HANDLED_KEY):
        return
    st.session_state[_HANDLED_KEY] = value
    group, before, after = plan_change(value, token, safe_mapping, groups, assignments)
    try:
        if client is None:
            raise AssignmentSaveError("Δεν υπάρχει σύνδεση στη Supabase.")
        context = load_context(client, after)
        warnings = staff_overlaps(before, after, context, projects)
        errors = validate_changes(before, after, context)
    except Exception as exc:
        raise ValueError("Δεν ολοκληρώθηκε ο έλεγχος του νέου ωραρίου. Δοκίμασε ξανά.") from exc

    @st.dialog("Αλλαγή ωραρίου βάρδιας")
    def review():
        st.write(group.get("ProjectDisplay") or group["Project"])
        st.caption(f"{group['Date']:%d/%m/%Y}")
        start = _time(mins(after[0]["startTime"]))
        st.write(f"**{group['StartTime']}–{group['EndTime']} → {start}–{after[0]['endTime']}**")
        if after[0].get("arrivalTime") and mins(after[0]["arrivalTime"]) != mins(before[0].get("arrivalTime")):
            st.caption(f"Νέα προσέλευση {after[0]['arrivalTime']}")
        if warnings:
            st.warning("Επικαλύψεις προσωπικού\n\n" + "\n\n".join(warnings))
        else:
            st.caption("Καμία επικάλυψη προσωπικού.")
        if errors:
            st.error("\n\n".join(errors))
        cancel, confirm = st.columns(2)
        if cancel.button("Ακύρωση", width="stretch"):
            st.rerun()
        if confirm.button("Επιβεβαίωση", type="primary", disabled=bool(errors), width="stretch"):
            if save(before, after) is not None:
                clear_selection()
                st.toast("Το ωράριο της βάρδιας ενημερώθηκε.")
                st.rerun()

    review()


def controls(token):
    js = Path(__file__).with_suffix(".js").read_bytes()
    encoded = base64.b64encode(js).decode("ascii")
    return f"""<!--gantt-time-controls-->
<style>
    .mygantt-bar[data-gantt-time] {{ cursor: grab !important; touch-action: pan-y; }}
    .mygantt-bar[data-gantt-time]::after {{
        content: ""; height: 100%; width: min(9px, 33%); position: absolute; top: 0; right: 0;
        background: rgba(255, 255, 255, .26); cursor: ew-resize; z-index: 4;
    }}
    .mygantt-bar.gantt-time-dragging {{ transition: none !important; z-index: 45 !important; }}
    #gantt-time-preview {{
        position: fixed; z-index: 150; padding: 5px 8px; border-radius: 6px; pointer-events: none;
        color: #fff; background: #1e293b; white-space: nowrap; font: 700 13px system-ui, sans-serif;
    }}
</style>
<a href="javascript:void(0);" id="gantt-time-event" data-gantt-time-event="{escape(token, quote=True)}" hidden></a>
<span id="gantt-time-preview" aria-hidden="true" hidden></span>
<img src='x' style='display:none;' onerror='eval(atob("{encoded}"))'>
<!--/gantt-time-controls-->"""


def without_controls(html):
    return re.sub(r"<!--gantt-time-controls-->.*?<!--/gantt-time-controls-->| data-gantt-time='[^']*'",
                  "", html, flags=re.DOTALL)
