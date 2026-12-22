"""Read-only search for a whole crew in the same time slot."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from availability_rules import as_day, assess_rules
from replacement_engine import interval, is_cancelled

DAY = timedelta(days=1)


@dataclass(frozen=True)
class Search:
    project: str | None
    days: tuple[date, ...]
    count: int
    duration: int
    start: int
    end: int
    gap: int
    limit: int
    custom_project: str = ""

    def __post_init__(self):
        if not self.days or bool(self.project) == bool(self.custom_project.strip()) or self.count < 1:
            raise ValueError("Επίλεξε έργο, προσωπικό και τουλάχιστον μία ημέρα.")
        if max(self.days) - min(self.days) > 6 * DAY:
            raise ValueError("Επίλεξε έως επτά συνεχόμενες ημέρες.")
        if not 0 <= self.start < self.end < 1440 or not 0 < self.duration <= self.end - self.start:
            raise ValueError("Η βάρδια πρέπει να χωράει στο ωράριο της ίδιας ημέρας.")
        if not 0 <= self.gap <= 240 or not self.duration <= self.limit <= 1440:
            raise ValueError("Έλεγξε το διάλειμμα και το ημερήσιο όριο ωρών.")


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    minutes: int
    week: int
    busy: tuple
    external: bool = False


@dataclass(frozen=True)
class Slot:
    day: date
    start: int
    end: int
    people: tuple[Person, ...]

    @property
    def hours(self):
        return f"{clock(self.start)}–{clock(self.end)}"


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def project_rows(client, project, first, last):
    # The employee snapshot omits vacancies and workers outside the candidate list.
    response = (client.table("assignments")
                .select("id,date,startTime,endTime,is_cancelled", count="exact")
                .eq("projectId", project).gte("date", (first - DAY).isoformat())
                .lte("date", last.isoformat()).order("id").execute())
    if not isinstance(response.data, list) or response.count != len(response.data):
        raise ValueError("Incomplete project schedule")
    return response.data


def snapshot(client, query, ids):
    """Read the existing validation RPC, including both boundaries for travel gaps."""
    first, last = min(query.days), max(query.days)
    params = {"p_employee_ids": sorted(set(map(str, ids))),
              "p_first": (first - DAY).isoformat(), "p_last": (last + DAY).isoformat()}
    data = client.rpc("assignment_validation_context", params).execute().data
    if (not isinstance(data, dict) or data.get("first") != params["p_first"]
            or data.get("last") != params["p_last"] or data.get("employee_ids") != params["p_employee_ids"]
            or any(not isinstance(data.get(k), list) for k in ("employees", "assignments", "leaves", "rules"))):
        raise ValueError("Incomplete availability snapshot")
    # A new name has no project id until the Gantt form builds its atomic save.
    return data, project_rows(client, query.project, first, last) if query.project else []


def _group(rows, field):
    result = defaultdict(list)
    for row in rows:
        result[str(row[field])].append(row)
    return result


def _spans(rows):
    spans = []
    for row in rows:
        if is_cancelled(row):
            continue
        span = interval(row)
        if not span:
            return None
        spans.append(span)
    return spans


def _free(spans, start, end, gap=timedelta()):
    return all(a >= end + gap or b + gap <= start for a, b in spans)


def _daily_person(employee, midnight, spans, leaves):
    day = midnight.date()
    for leave in leaves:
        a, b = as_day(leave.get("startDate")), as_day(leave.get("endDate"))
        if not a or not b or a > b or a <= day <= b:
            return None
    busy = tuple((max(0, int((a - midnight).total_seconds() // 60)),
                  min(1440, int((b - midnight).total_seconds() // 60)))
                 for a, b in spans if a < midnight + DAY and b > midnight)
    return Person(employee["id"], employee["name"], sum(b - a for a, b in busy),
                  sum(int((b - a).total_seconds() // 60) for a, b in spans), busy,
                  employee.get("is_external_crew") is True)


def find_slots(query, data, project):
    """All options, ordered by spare staff then earliest start. No relaxed constraints."""
    project_spans = _spans(project)
    if project_spans is None:
        raise ValueError("Invalid project interval")
    work = _group(data["assignments"], "employeeId")
    leaves = _group(data["leaves"], "employeeId")
    rules = _group(data["rules"], "employee_id")
    employees = {str(e["id"]): e for e in data["employees"]
                 if e.get("status", "Ενεργός") == "Ενεργός" and e.get("id")}
    spans = {eid: _spans(work[eid]) for eid in employees}
    gap = timedelta(minutes=query.gap)
    options = []
    for day in sorted(set(query.days)):
        midnight = datetime.combine(day, time.min)
        candidates = {}
        for eid, employee in employees.items():
            if spans[eid] is None:
                continue
            person = _daily_person(employee, midnight, spans[eid], leaves[eid])
            if person and person.minutes + query.duration <= query.limit:
                candidates[eid] = person
        for minute in range(query.start, query.end - query.duration + 1, 15):
            start = midnight + timedelta(minutes=minute)
            end = start + timedelta(minutes=query.duration)
            if not _free(project_spans, start, end):
                continue
            shift = {"date": day, "startTime": clock(minute), "endTime": clock(minute + query.duration)}
            ranked = []
            for eid, person in candidates.items():
                if not _free(spans[eid], start, end, gap):
                    continue
                ok, _, bonus = assess_rules(eid, shift, rules[eid])
                if ok:
                    ranked.append((person, bonus))
            ranked.sort(key=lambda pair: (not pair[0].external, pair[0].minutes, -pair[1], pair[0].week,
                                          pair[0].name, str(pair[0].id)))
            options.append(Slot(day, minute, minute + query.duration, tuple(p for p, _ in ranked)))
    return sorted(options, key=lambda s: (len(s.people) < query.count,
                                         -sum(p.external for p in s.people), -len(s.people),
                                         s.day, s.start))


def draft(query, slot, chosen, owner):
    if (len(set(chosen)) != query.count or len(chosen) != query.count
            or not set(chosen) <= {p.id for p in slot.people}):
        raise ValueError("Η ομάδα δεν είναι πλέον διαθέσιμη. Κάνε νέα αναζήτηση.")
    return dict(first_date=slot.day, duration=1, project_id=query.project, custom_project=query.custom_project,
                start_time=clock(slot.start), end_time=clock(slot.end), employee_ids=list(chosen),
                finder_owner=owner, finder_gap=query.gap, finder_limit=query.limit)


def receive(state, payload, continuous):
    custom = (payload.get("custom_project") or "").strip()
    project_ok = (payload["project_id"] is None if custom else
                  payload["project_id"] in {p["id"] for p in state["projects"]})
    if (payload["finder_owner"] != state.get("current_user")
            or not project_ok
            or not set(payload["employee_ids"]) <= {e["id"] for e in state["employees"]
                                                     if e.get("status", "Ενεργός") == "Ενεργός"}):
        return False
    state["qa_form_prefill"] = payload
    state["qa_date_mode"] = continuous
    state["qa_rc"] = state.get("qa_rc", 0) + 1
    return True


def validate_draft(client, payload, rows, context):
    """Extra checks only on Finder drafts. Standard manual entries retain ΜΕΤΑ ΑΠΟ."""
    if not rows or any(not r.get("employeeId") for r in rows):
        return ["Επίλεξε προσωπικό για την πρόταση."]
    days = {as_day(r["date"]) for r in rows}
    project_id = rows[0]["projectId"]
    new_name = payload["project_id"] is None and bool(payload.get("custom_project"))
    if (len(days) != 1 or not project_id or any(r["projectId"] != project_id for r in rows)
            or (not new_name and project_id != payload["project_id"])):
        return ["Για άλλο έργο ή περισσότερες ημέρες, καθάρισε πρώτα την πρόταση."]
    day = days.pop()
    start, end = interval(rows[0])
    duration = int((end - start).total_seconds() // 60)
    if duration > payload["finder_limit"]:
        return ["Η διάρκεια ξεπερνά το ημερήσιο όριο της πρότασης."]
    if len(set(r["employeeId"] for r in rows)) != len(payload["employee_ids"]):
        return ["Διατήρησε τον αριθμό ατόμων της πρότασης ή καθάρισε την πρόταση."]
    query = Search(project_id, (day,), len(rows), duration,
                   start.hour * 60 + start.minute, end.hour * 60 + end.minute,
                   payload["finder_gap"], payload["finder_limit"])
    try:
        # The normal save snapshot ends on the shift day. Also check next-day gaps.
        fresh, project = snapshot(client, query, [r["employeeId"] for r in rows])
        for data in (context, fresh):
            slots = find_slots(query, data, project)
            if not slots or not {r["employeeId"] for r in rows} <= {p.id for p in slots[0].people}:
                return ["Η ομάδα ή το έργο δεν είναι διαθέσιμα με αυτά τα όρια. Κάνε νέα αναζήτηση."]
    except Exception:
        return ["Δεν επιβεβαιώθηκε η διαθεσιμότητα. Κάνε νέα αναζήτηση."]
    return []
