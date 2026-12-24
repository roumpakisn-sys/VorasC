"""One-off placements from a customer message, confined to a single Gantt dialog."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache, partial
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

import config
from availability_rules import mins
from placement_details import combine_notes
from reverse_schedule import find_slots, snapshot, validate_draft
from reverse_schedule_ui import AmbiguousProject, daily_schedule, overview, parse_search, transfer


def local_now():
    try:
        return datetime.now(ZoneInfo("Europe/Athens"))
    except ZoneInfoNotFoundError:
        return datetime.now(timezone(timedelta(hours=3)))


@lru_cache(maxsize=1)
def _component(files, stamps):
    html, css, parser, script = (file.read_text(encoding="utf-8") for file in files)
    js = f"{parser}\n{script}"
    version = sha256("\0".join((html, css, js)).encode()).hexdigest()[:16]
    return st.components.v2.component(f"message_planner_{version}", html=html, css=css, js=js)


def allowed(state):
    return (config.REVERSE_SCHEDULE_ENABLED and state.get("authenticated")
            and state.get("current_user") not in (None, "", "TAN"))


def batch(draft, color):
    project = None
    pid = draft["project_id"]
    if draft["custom_project"]:
        pid = str(uuid4())
        project = dict(id=pid, name=draft["custom_project"], color=config.BASIC_COLORS[color])
    notes = combine_notes(draft["notes"], draft["project_details"])
    rows = [dict(id=str(uuid4()), employeeId=eid, projectId=pid, date=draft["first_date"],
                 arrivalTime="", startTime=draft["start_time"], endTime=draft["end_time"],
                 colorName=color, colorHex=config.BASIC_COLORS[color], notes=notes,
                 is_cancelled=False, cancel_reason="", recurring_id=None, is_general=False)
            for eid in draft["employee_ids"]]
    return rows, project


def future(day, start, now):
    return (day, start) >= (now.date(), now.hour * 60 + now.minute)


class Planner:
    """A dialog owns its search and one single-use, server-side reviewed placement."""

    def __init__(self, owner):
        self.owner = owner
        self.search = None
        self.review = None
        self.done = False

    def handle(self, event, state, client, save, now):
        if not allowed(state) or self.owner != state["current_user"] or self.done:
            raise ValueError("Expired dialog")
        action = event["action"]
        projects = {p["id"]: p["name"] for p in state.projects}
        workers = {e["id"]: e["name"] for e in state.employees if e.get("status", "Ενεργός") == "Ενεργός"}
        if action == "search":
            self.search = self.review = None
            fields = dict(event["fields"], gap=30, limit=480)
            start, end = mins(fields["from"]), mins(fields["until"])
            if start is None or end is None:
                raise ValueError("Invalid shift times")
            fields["duration"] = end - start
            query = parse_search(fields, projects)
            if not workers or min(query.days) < now.date():
                raise ValueError("Invalid date or empty staff")
            context, existing = snapshot(client, query, workers)
            slots = [slot for slot in find_slots(query, context, existing)
                     if len(slot.people) >= query.count and future(slot.day, slot.start, now)]
            schedule = daily_schedule(query.days, context, projects, state)
            result = overview(query, slots, schedule)
            token = uuid4().hex
            title = query.custom_project or projects[query.project]
            self.search = token, fields, query, title
            return dict(result=dict(token=token, title=title, **result))

        if not self.search:
            raise ValueError("Missing search")
        token, fields, query, title = self.search
        if (event["token"] != token or parse_search(fields, projects) != query
                or (query.project and projects.get(query.project) != title)):
            raise ValueError("Stale search")
        if action == "review":
            self.review = None
            color = event["color"]
            if color not in config.BASIC_COLORS:
                raise ValueError("Unknown color")
            draft = transfer(client, query, event, self.owner, set(workers))
            if not future(draft["first_date"], event["start"], now):
                raise ValueError("Expired slot")
            names = [workers[e] for e in draft["employee_ids"]]
            nonce = uuid4().hex
            self.review = nonce, draft, color, names, event["start"]
            return dict(review=dict(nonce=nonce, title=title, new=bool(query.custom_project),
                                    day=draft["first_date"].strftime("%d/%m/%Y"), color=color,
                                    start=draft["start_time"], end=draft["end_time"], names=names,
                                    notes=draft["notes"], **draft["project_details"]))

        if action != "save" or not self.review or event.get("nonce") != self.review[0]:
            raise ValueError("Missing confirmation")
        _, draft, color, names, start = self.review
        self.review = self.search = None
        if (not future(draft["first_date"], start, now)
                or names != [workers.get(e) for e in draft["employee_ids"]]):
            raise ValueError("Expired selection")
        rows, project = batch(draft, color)
        saved = save([], rows, project=project, extra_validation=partial(validate_draft, client, draft))
        if not saved:
            raise ValueError("Unconfirmed save")
        self.done = True
        return dict(saved=True)


def launch(client, save, clock=local_now):
    state = st.session_state
    if not allowed(state):
        return
    planner = key = None
    events = []

    def receive(widget):
        if widget == key:
            events.append(st.session_state[widget].get("request"))

    # Keep open, search and dismiss local to the fragment. Only a confirmed
    # placement requires the whole dashboard to refresh when leaving.
    @st.fragment
    def render():
        nonlocal planner, key
        if not allowed(state):
            return
        if st.button("🤖 Προγραμματισμός από μήνυμα", key="message_planner_open"):
            events.clear()
            planner = Planner(state.current_user)
            key = "message_planner_" + uuid4().hex
        if not planner or planner.owner != state.get("current_user"):
            return
        now = clock()
        response = {}
        event = events.pop(0) if events else None
        if isinstance(event, dict) and event.get("action") == "close":
            saved = planner.done
            planner = key = None
            events.clear()
            if saved:
                st.rerun()
            return
        # A placeholder would unmount the HTML dialog during a slow lookup.
        # Reserve a stable position ahead of any notices emitted by save().
        slot = st.container()
        if isinstance(event, dict):
            response["response"] = event.get("request_id")
            try:
                response.update(planner.handle(event, state, client, save, now))
            except AmbiguousProject:
                response["error"] = "Υπάρχουν ομώνυμα έργα. Διάλεξε το σωστό από τη λίστα."
            except Exception:
                response["error"] = {
                    "search": "Δεν ολοκληρώθηκε η αναζήτηση. Έλεγξε τα στοιχεία και δοκίμασε ξανά.",
                    "save": "Δεν επιβεβαιώθηκε η καταχώρηση. Έλεγξε το Gantt πριν δοκιμάσεις ξανά.",
                }.get(event.get("action"), "Δεν επιβεβαιώθηκε η διαθεσιμότητα. Κάνε νέα αναζήτηση.")
        projects = [dict(id=p["id"], name=p["name"]) for p in state.projects]
        source = Path(__file__)
        files = (source.with_suffix(".html"), source.with_suffix(".css"),
                 source.with_name("message_parser.js"), source.with_suffix(".js"))
        component = _component(files, tuple(f.stat().st_mtime_ns for f in files))
        with slot:
            component(key=key, on_request_change=partial(receive, key),
                      data=dict(today=now.date().isoformat(), projects=projects,
                                colors=list(config.BASIC_COLORS), **response))

    render()
