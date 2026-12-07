"""Attendance, cleaning tasks and match-day summaries for the stadium."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import count
from uuid import NAMESPACE_URL, uuid5
import re
import unicodedata

import config
from gantt_staff_transfer import plan_add_to_bar
import placement_details
import placement_hours


STADIUM_WORDS = frozenset({"ΓΗΠΕΔΟ", "ΑΡΗΣ", "ΑΓΩΝΑΣ"})
PRE_MATCH_PROJECT = "Πριν τον αγώνα"
COMPETITIONS = ("Πρωτάθλημα", "Κύπελλο")
MATCH_NO_SHIFT = "Χωρίς βάρδια"
MATCH_NO_STAFF = "Χωρίς προσωπικό"
MATCH_PENDING = "Εκκρεμούν παρουσίες"
MATCH_COMPLETE = "Ολοκληρώθηκε"
STATUSES = ("Εκκρεμεί", "Σε εξέλιξη", "Ολοκληρώθηκε")
_CLOCK_TEXT = r"(?:[01]?\d|2[0-3])(?P<separator>[:.])[0-5]\d(?![\d:.])"
_CLOCK = re.compile(r"(?<![\d:.])" + _CLOCK_TEXT)
_MATCH_AT_TIME = re.compile(r"(?P<label>\bστις\s+)" + _CLOCK_TEXT, re.IGNORECASE)
_KICKOFF_TEXT = re.compile(
    r"(?P<label>\b(?:[ΕΈ]ναρξη\s+(?:του\s+)?αγ[ωώ]να|[ώω]ρα\s+αγ[ωώ]να|αγ[ωώ]νας)"
    r"(?:\s+στις)?\s*[:=–—-]?\s*)" + _CLOCK_TEXT,
    re.IGNORECASE,
)
_ARIS_MATCH_TITLE = re.compile(r"\bΑΡΗΣ\s*[-–—/]\s*([^\W\d_]+)")
_ARIS_TIMED_FIXTURE = re.compile(
    r"(?P<label>\b[αά]ρης\s+.+?\s+στις\s+)" + _CLOCK_TEXT
    + r"(?=\s*\((?:κ[υύ]πελλο|πρωτ[αά]θλημα)\)\s*$)",
    re.IGNORECASE,
)
CATEGORIES = (
    "Δάπεδα", "WC", "Υαλοπίνακες", "Γραφεία / επιφάνειες", "Κερκίδες",
    "Κουζίνα", "Απορρίμματα", "Απολύμανση", "Αναλώσιμα", "Εξωτερικοί χώροι",
    "Γενικός καθαρισμός", "Άλλη εργασία",
)


def _normalized_label(value):
    letters = unicodedata.normalize("NFKD", str(value or ""))
    return " ".join("".join(c for c in letters if not unicodedata.combining(c)).upper().split())


def is_yellow_bar(group):
    """Compare the rendered Gantt color with its existing yellow palette entry."""
    color = (group.get("ColorHex") or "").strip().lstrip("#").casefold()
    return color == config.BASIC_COLORS["Κίτρινο"].lstrip("#").casefold()


def is_stadium_bar(group):
    if not is_yellow_bar(group):
        return False
    title = _normalized_label(f"{group['Project']} {group.get('ProjectDisplay') or ''}")
    return (bool(STADIUM_WORDS.intersection(re.findall(r"[^\W_]+", title)))
            or _normalized_label(group["Project"]) == _normalized_label(PRE_MATCH_PROJECT))


def stadium_bars(groups, selected_day, *, include_unstaffed=False):
    """Find active yellow bars whose title refers to the stadium or a match."""
    bars = []
    for group in groups.values():
        if group["Date"] != selected_day or group["is_cancelled"]:
            continue
        if not include_unstaffed and not group["HasAssignedEmployee"]:
            continue
        if is_stadium_bar(group):
            bars.append(group)

    return sorted(bars, key=lambda group: (
        "ΑΡΗΣ ΓΗΠΕΔΟ" not in _normalized_label(group["Project"]),
        group["StartTime"], group["EndTime"], group["Project"],
    ))


def match_shift_ids(match_day, generation):
    """Concurrent creation for the same day uses the same pair of IDs."""
    return [str(uuid5(NAMESPACE_URL, f"vorasc:stadium:shift:{match_day}:{generation}:{kind}"))
            for kind in ("match", "pre-match")]


def match_shift_hours(match_day, kickoff):
    try:
        start_time = datetime.strptime(kickoff or "", "%H:%M").time()
    except ValueError as exc:
        raise ValueError("Συμπλήρωσε την ώρα έναρξης του αγώνα.") from exc

    match_time = datetime.combine(match_day, start_time)
    start = match_time - timedelta(hours=2)
    end = match_time + timedelta(hours=2)
    if start.date() != match_day:
        raise ValueError("Η βάρδια του αγώνα θα ξεκινούσε την προηγούμενη ημερομηνία.")

    return start.strftime("%H:%M"), end.strftime("%H:%M")


def _match_project_name(opponent):
    return f"ΑΡΗΣ – {' '.join((opponent or '').split())}"


def build_match_shifts(match_day, kickoff, opponent, projects):
    """Build two unstaffed yellow placements and any missing catalog entries."""
    if not (opponent or "").strip():
        raise ValueError("Συμπλήρωσε την αντίπαλη ομάδα.")

    specs = (
        (_match_project_name(opponent), *match_shift_hours(match_day, kickoff)),
        (PRE_MATCH_PROJECT, "08:00", "13:00"),
    )
    color = config.BASIC_COLORS["Κίτρινο"]
    shifts, new_projects = [], []
    project_ids = {str(project["id"]) for project in projects}
    for index, (title, start_time, end_time) in enumerate(specs):
        label = _normalized_label(title)
        existing = next((project for project in projects if _normalized_label(project["name"]) == label), None)
        if existing:
            project_id = existing["id"]
            new_projects.append(None)
        else:
            project_id = str(uuid5(NAMESPACE_URL, f"vorasc:stadium:project:{label}"))
            while project_id in project_ids:
                project_id = str(uuid5(NAMESPACE_URL, project_id))
            new_projects.append({"id": project_id, "name": title, "color": color})
        shifts.append({
            "employeeId": "", "projectId": project_id, "date": match_day,
            "arrivalTime": "", "startTime": start_time, "endTime": end_time,
            "colorName": "Κίτρινο", "colorHex": color,
            "notes": placement_details.with_match_link("", _match_title_key(opponent)) if index == 0 else "",
            "is_cancelled": False, "cancel_reason": "", "recurring_id": None, "is_general": False,
        })
    return shifts, new_projects



def _match_title_key(title):
    label = re.sub(r"(?<=[^\W\d_])\.(?=[^\W\d_])", "", _normalized_label(title))
    return " ".join(re.findall(r"[^\W_]+", label))


def match_shift_key(match):
    return date.fromisoformat(match["match_date"]), _match_title_key(_match_project_name(match.get("opponent")))


def published_shift_hours(matches):
    """Keep only kickoffs with a single published time for this opponent and day."""
    hours = defaultdict(set)
    for match in matches:
        if not match.get("opponent") or not match.get("kickoff"):
            continue
        key = match_shift_key(match)
        try:
            hours[key].add(match_shift_hours(key[0], match["kickoff"]))
        except ValueError:
            continue
    return {key: next(iter(windows)) for key, windows in hours.items() if len(windows) == 1}


def find_match_bar(match_day, title, bars, occupied, deleted_ids, *, single_fixture=False):
    """Prefer a generated ID, then a unique bar for the same teams and date."""
    title = _match_title_key(title)
    opponent = title.removeprefix("ΑΡΗΣ ")
    pre_match_title = f" {_match_title_key(PRE_MATCH_PROJECT)} "
    linked_bars = []
    named_bars = []
    generated_bars = {}
    pre_match_ids = set()
    for bar in bars:
        if bar.get("is_cancelled") or bar.get("Date", match_day) != match_day:
            continue
        name = f" {_match_title_key(bar['Project'])} "
        if pre_match_title in name:
            pre_match_ids.update(map(str, bar["AssignmentIds"]))
            continue
        linked_opponent = bar.get("MatchOpponent")
        if linked_opponent and linked_opponent != opponent:
            continue
        if linked_opponent:
            linked_bars.append(bar)
        same_teams = " ΑΡΗΣ " in name and f" {opponent} " in name
        if same_teams and not bar.get("RecurringId"):
            named_bars.append(bar)
        if single_fixture or same_teams or linked_opponent:
            generated_bars.update((str(row_id), bar) for row_id in bar["AssignmentIds"])
    if len(linked_bars) == 1:
        return linked_bars[0]
    if not generated_bars:
        return None

    paired = named_bars[0] if len(named_bars) == 1 else None
    four_hour_bars = [bar for bar in named_bars if placement_hours.counted_minutes(
        {"startTime": bar["StartTime"], "endTime": bar["EndTime"]},
    ) == 240]
    for generation in count():
        match_id, before_id = match_shift_ids(match_day, generation)
        if match_id in generated_bars:
            return generated_bars[match_id]
        if match_id in occupied:
            continue
        paired_fallback = paired if before_id in pre_match_ids else None
        if before_id in occupied and paired_fallback is None:
            continue
        deleted = deleted_ids([match_id, before_id])
        if match_id in deleted and paired_fallback is not None:
            return paired_fallback
        if not deleted and before_id not in occupied:
            return four_hour_bars[0] if not linked_bars and len(four_hour_bars) == 1 else None


def reschedule_match_bar(bar, scheduled, hours, *, match_title=""):
    """Update a linked shift without replacing its roster or attendance notes."""
    hours_changed = (bar["StartTime"], bar["EndTime"]) != hours
    ids = {str(row_id) for row_id in bar["AssignmentIds"]}
    before = [row for row in scheduled if str(row["id"]) in ids]
    if len(before) != len(ids):
        return [], []
    opponent = _match_title_key(match_title).removeprefix("ΑΡΗΣ ")
    start, end = hours
    after = [dict(row, startTime=start, endTime=end) if hours_changed else dict(row) for row in before]
    if opponent:
        for row in after:
            row["notes"] = placement_details.with_match_link(row.get("notes"), opponent)
    return (before, after) if before != after else ([], [])


def match_bar_text(project, notes, start, end, *, linked=False):
    """Show kickoff from the saved match window, keeping the project and raw notes intact."""
    label = _normalized_label(project)
    if _normalized_label(PRE_MATCH_PROJECT) in label:
        return project, notes
    kickoff = datetime.strptime(start, "%H:%M") + timedelta(hours=2)
    if (kickoff + timedelta(hours=2)).strftime("%H:%M") != end:
        return project, notes
    kickoff_text = kickoff.strftime("%H:%M")

    def format_time(match):
        return kickoff_text.replace(":", match["separator"])

    def format_label(match):
        return match["label"] + format_time(match)

    title, replacements = _KICKOFF_TEXT.subn(format_label, project)
    if not replacements:
        title, replacements = _ARIS_TIMED_FIXTURE.subn(format_label, title)
    if not replacements and linked and len(_MATCH_AT_TIME.findall(title)) == 1:
        title, replacements = _MATCH_AT_TIME.subn(format_label, title)
    matchup = _ARIS_MATCH_TITLE.search(label)
    if not replacements and (linked or (matchup and matchup[1] not in STADIUM_WORDS)) and len(_CLOCK.findall(title)) == 1:
        title, replacements = _CLOCK.subn(format_time, title)
    if linked and not replacements:
        title = f"{title} · Έναρξη αγώνα {kickoff_text}"
    return title, _KICKOFF_TEXT.sub(format_label, notes)


def worked_minutes(arrival, departure, break_minutes):
    start = arrival.hour * 60 + arrival.minute
    end = departure.hour * 60 + departure.minute
    duration = (end - start) % 1440
    if not duration:
        raise ValueError("Η προσέλευση και η αποχώρηση πρέπει να διαφέρουν.")
    if not 0 <= break_minutes <= duration:
        raise ValueError("Το διάλειμμα πρέπει να χωράει μέσα στη βάρδια.")
    return duration - break_minutes


def attendance_time_defaults(assignment, previous):
    if previous and previous.get("did_work", True):
        start, end = previous["arrival"], previous["departure"]
    else:
        start, end = assignment["startTime"], assignment["endTime"]
    return tuple(datetime.strptime(str(value)[:5], "%H:%M").time() for value in (start, end))


def plan_attendance_staff(scheduled, bar, employee_id):
    """Add a worker to the same Gantt bar without inheriting another worker's hours."""
    before, after = plan_add_to_bar(scheduled, bar, [employee_id])
    for row in after:
        if row["employeeId"] == employee_id:
            row["notes"] = placement_hours.combine_notes(row.get("notes"), None)
            break
    return before, after


def attendance_payload(assignment, employee_name, clock_in, clock_out, pause, area, notes, previous, *, did_work=True):
    minutes = worked_minutes(clock_in, clock_out, pause) if did_work else 0
    return {
        "expected": {**assignment, "date": assignment["date"].isoformat()},
        "assignment_notes": placement_hours.combine_notes(assignment.get("notes"), minutes / 60),
        "expected_attendance_at": previous.get("updated_at"),
        "employee_name": employee_name,
        "did_work": did_work,
        "arrival": clock_in.strftime("%H:%M") if did_work else None,
        "departure": clock_out.strftime("%H:%M") if did_work else None,
        "break_minutes": pause if did_work else 0,
        "area": area.strip(),
        "notes": notes.strip(),
    }


def attendance_key(row):
    return row["assignment_id"], row["project_id"], row["employee_id"], str(row["work_date"])


def assignment_attendance_key(assignment):
    return assignment["id"], assignment["projectId"], assignment["employeeId"], assignment["date"].isoformat()


def match_readiness(bars, scheduled, recorded):
    """Return the match-day status and its first bar that needs attention."""
    if not bars:
        return MATCH_NO_SHIFT, None

    for bar in bars:
        if not bar["HasAssignedEmployee"]:
            return MATCH_NO_STAFF, bar

    expected = {
        row["id"]: assignment_attendance_key(row) for row in scheduled
        if row.get("employeeId") and not row.get("is_cancelled")
    }
    for bar in bars:
        if any(expected[key] not in recorded for key in bar["AssignmentIds"] if key in expected):
            return MATCH_PENDING, bar
    return MATCH_COMPLETE, bars[0]


def period_rows(client, table, order_fields, date_field, start, end):
    """Read the whole selected month even when attendance exceeds the API page size."""
    rows = []
    while True:
        query = client.table(table).select("*").gte(date_field, start.isoformat()).lt(date_field, end.isoformat())
        for field in order_fields:
            query = query.order(field)
        page = query.range(len(rows), len(rows) + 999).execute().data or []
        rows.extend(page)
        if len(page) < 1000:
            return rows


def month_bounds(day):
    start = day.replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1)


def summary(attendance, tasks, matches, selected_day):
    start, end = month_bounds(selected_day)
    by_day = defaultdict(dict)
    by_worker = defaultdict(dict)
    names = {}
    for row in attendance:
        day = date.fromisoformat(str(row["work_date"]))
        minutes = row["worked_minutes"]
        if minutes <= 0 or not start <= day < end:
            continue
        employee = row["employee_id"]
        by_day[day][employee] = by_day[day].get(employee, 0) + minutes
        by_worker[employee][day] = by_day[day][employee]
        names[employee] = row["employee_name"]

    completed = Counter(
        date.fromisoformat(str(row["work_date"])) for row in tasks
        if row["status"] == STATUSES[-1]
    )
    match_days = {date.fromisoformat(str(row["match_date"])) for row in matches}
    daily = [
        (start + timedelta(days=offset)) for offset in range((end - start).days)
    ]
    return {
        "daily": [
            (day, day in match_days, len(by_day[day]), sum(by_day[day].values()), completed[day])
            for day in daily
        ],
        "workers": sorted(
            (names[employee], len(workdays), sum(workdays.values()))
            for employee, workdays in by_worker.items()
        ),
        "selected": sorted((names[worker], minutes) for worker, minutes in by_day[selected_day].items()),
    }

