"""HTML crew finder. Keep editable UI state on screen, validate every handoff in Python."""
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from hashlib import sha256
from itertools import chain
from pathlib import Path
from uuid import uuid4

import streamlit as st

from availability_rules import mins
from placement_details import normalize as normalize_details
from replacement_engine import interval, is_cancelled
from reverse_schedule import Search, draft, find_slots, snapshot

KEY = "staff_finder"


def _component():
    source = Path(__file__)
    files = tuple(source.with_suffix(ext) for ext in (".html", ".css", ".js"))
    # A frontend-only deploy can leave this Python module running.
    stamps = tuple((info.st_mtime_ns, info.st_size) for info in (path.stat() for path in files))
    return _register_component(files, stamps)


@lru_cache(maxsize=1)
def _register_component(files, stamps):
    html, css, js = (path.read_text(encoding="utf-8") for path in files)
    version = sha256("\0".join((html, css, js)).encode("utf-8")).hexdigest()[:16]
    return st.components.v2.component(
        f"staff_reverse_schedule_{version}", html=html, css=css, js=js,
    )


def _text(values, key, limit):
    value = values.get(key, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid placement field")
    return " ".join(value.splitlines()).strip()


def placement_info(values):
    address = _text(values, "address", 350)
    phone = _text(values, "contact_phone", 80)
    contact = _text(values, "contact_name", 120)
    notes = _text(values, "notes", 1000)
    return dict(project_details=normalize_details(dict(address=address, contact_phone=phone)),
                notes=" · ".join(filter(None, [f"Υπεύθυνος έργου — {contact}" if contact else "", notes])))


class AmbiguousProject(ValueError):
    pass


def parse_search(fields, projects):
    project = fields.get("project")
    custom = _text(fields, "custom_project", 200)
    if project is None and custom:
        matches = [pid for pid, name in projects.items() if name.strip().casefold() == custom.casefold()]
        if len(matches) > 1:
            raise AmbiguousProject()
        if matches:
            project, custom = matches[0], ""
    elif project not in projects or custom:
        raise ValueError("Invalid project")
    first = date.fromisoformat(fields["first"])
    days = tuple(first + timedelta(days=i) for i in sorted(set(fields["days"])) if type(i) is int and 0 <= i < 7)
    if (not days or len(days) != len(fields["days"])
            or any(type(fields[k]) is not int for k in ("count", "duration", "gap", "limit"))
            or not 1 <= fields["count"] <= 5000 or fields["duration"] < 15):
        raise ValueError("Invalid request")
    return Search(project, days, fields["count"], fields["duration"],
                  mins(fields["from"]), mins(fields["until"]), fields["gap"], fields["limit"], custom)


def daily_schedule(days, context, projects, state):
    """Combine the search snapshot with Gantt rows outside its employee scope."""
    groups = {day: {} for day in days}
    covered = set(context["employee_ids"])
    employees = {str(e["id"]): e.get("name") for e in state.employees}
    titles = {str(key): name for key, name in projects.items()}
    fresh = context["assignments"]
    seen = {str(row["id"]) for row in fresh if row.get("id")}
    by_date = state.get("assignments_by_date", {})
    dates = set(days) | {day - timedelta(days=1) for day in days}
    extra = (row for day in dates for row in by_date.get(day, ())
             if str(row.get("employeeId") or "") not in covered and str(row.get("id")) not in seen)
    for row in chain(fresh, extra):
        span = None if is_cancelled(row) else interval(row)
        if not span:
            continue
        start, end = span
        project = str(row.get("projectId") or "")
        worker = str(row.get("employeeId") or "")
        for day in {start.date(), end.date()} & groups.keys():
            midnight = datetime.combine(day, time.min)
            a = max(0, (start - midnight) // timedelta(minutes=1))
            b = min(1440, (end - midnight) // timedelta(minutes=1))
            if a >= b:
                continue
            group = groups[day].setdefault((a, b, project), dict(
                start=a, end=b, title=titles.get(project) or "Άγνωστο έργο", names=[], vacant=0))
            if worker:
                group["names"].append(employees.get(worker) or "Εργαζόμενος")
            else:
                group["vacant"] += 1
    return {day: [items[key] for key in sorted(items)] for day, items in groups.items()}


def overview(query, slots, schedule):
    """Send only display fields and indexes. Omitted starts conflict with the project."""
    days = {day: {"date": day.isoformat(), "slots": [], "work": {}, "schedule": schedule[day]}
            for day in query.days}
    people = {}
    for slot in slots:
        day = days[slot.day]
        team = []
        for person in slot.people:
            if person.id not in people:
                people[person.id] = dict(id=person.id, name=person.name, external=person.external, index=len(people))
            number = people[person.id]["index"]
            team.append(number)
            day["work"][str(number)] = dict(minutes=person.minutes, busy=person.busy)
        day["slots"].append(dict(start=slot.start, team=team,
                                 external=sum(p.external for p in slot.people)))
    return dict(days=list(days.values()), people=list(people.values()),
                best=slots[0].day.isoformat() if slots else None)


def _event():
    st.session_state["rf_event"] = st.session_state[KEY].get("request")


def transfer(client, query, event, owner, active):
    chosen = event["chosen"]
    if (not isinstance(chosen, list) or len(chosen) != query.count or not set(chosen) <= active
            or len(set(chosen)) != len(chosen)):
        raise ValueError("Check team")
    current = find_slots(query, *snapshot(client, query, chosen))
    slot = next(s for s in current if s.day.isoformat() == event["day"] and s.start == event["start"])
    return {**draft(query, slot, chosen, owner), **placement_info(event.get("details", {}))}


def render(client, today):
    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or not owner or owner == "TAN":
        return
    projects = {p["id"]: p["name"] for p in state.projects}
    ids = {e["id"] for e in state.employees if e.get("status", "Ενεργός") == "Ενεργός"}
    if not ids:
        st.info("Χρειάζεται τουλάχιστον ένας ενεργός εργαζόμενος.")
        return
    saved = state.get("rf_result")
    if (not isinstance(saved, dict) or saved.get("owner") != owner
            or (saved["query"].project is not None and saved["query"].project not in projects)):
        saved = None
        state.pop("rf_result", None)
    message = ""
    event = state.pop("rf_event", None)
    if isinstance(event, dict) and event.get("action") == "search":
        try:
            query = parse_search(event["fields"], projects)
            context, project_rows = snapshot(client, query, ids)
            slots = find_slots(query, context, project_rows)
            schedule = daily_schedule(query.days, context, projects, state)
            payload = dict(token=uuid4().hex, fields=event["fields"],
                           title=query.custom_project or projects[query.project],
                           new_project=bool(query.custom_project), **overview(query, slots, schedule))
            saved = dict(owner=owner, query=query, payload=payload)
            state.rf_result = saved
        except AmbiguousProject:
            message = "Υπάρχουν περισσότερα έργα με αυτό το όνομα. Επίλεξε το σωστό από τη λίστα."
        except Exception:
            message = "Δεν ολοκληρώθηκε ο έλεγχος. Τα πεδία και η προηγούμενη εικόνα διατηρήθηκαν. Δοκίμασε ξανά."
    elif isinstance(event, dict) and event.get("action") == "transfer":
        try:
            if (not saved or event.get("token") != saved["payload"]["token"]
                    or (state.get("qa_form_prefill") and event.get("replace") is not True)):
                raise ValueError("Stale draft")
            if parse_search(saved["payload"]["fields"], projects) != saved["query"]:
                raise ValueError("Project changed")
            state.reverse_placement = transfer(client, saved["query"], event, owner, ids)
        except Exception:
            message = "Δεν επιβεβαιώθηκε το ωράριο για όλη την ομάδα. Ανανέωσε τη διαθεσιμότητα."
        else:
            st.switch_page("pages/1_Gantt_Dashboard.py")
            return

    _component()(
        key=KEY,
        data=dict(today=today.isoformat(), projects=[dict(id=k, name=v) for k, v in projects.items()],
                  replace=bool(state.get("qa_form_prefill")), result=saved["payload"] if saved else None,
                  response=event.get("request_id") if isinstance(event, dict) else None, error=message),
        on_request_change=_event,
    )
