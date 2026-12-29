"""Read-only shift details for the existing Gantt bar preview."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from assignment_policy import interval
from recurring_project_links import index_links


@dataclass(frozen=True)
class Shift:
    series_id: str
    project_id: str
    common_project: str
    kind: str
    start: datetime
    end: datetime
    cancelled: bool


def _span(start, end, day):
    fmt = "%H:%M" if start.date() == end.date() == day else "%d/%m %H:%M"
    return f"{start:{fmt}}–{end:{fmt}}"


def _with_counts(values, separator=" · "):
    return separator.join(f"{value} ({count} βάρδιες)" if count > 1 else value
                      for value, count in Counter(values).items())


def bar_preview_details(groups, assignments_by_date, week, patterns, projects):
    """Keep distinct series even when their assignments share an existing bar."""
    links = index_links(patterns)
    if not links:
        return {}

    assigned = {}
    active = defaultdict(set)
    for offset in range(-1, 8):
        day = week + timedelta(days=offset)
        for row in assignments_by_date.get(day, ()):
            series_id, project_id = row.get("recurring_id"), row.get("projectId")
            link = links.get((series_id, project_id))
            if not link or not row.get("id"):
                continue
            try:
                start, end = interval(row)
            except ValueError:
                continue
            name, kind = link
            shift = Shift(series_id, project_id, name, kind, start, end, bool(row.get("is_cancelled")))
            assigned[row["id"]] = shift
            if not shift.cancelled:
                active[name].add(shift)

    ordered = {name: sorted(shifts, key=lambda s: (s.start, s.end, s.project_id, s.series_id))
               for name, shifts in active.items()}

    details = {}
    for key, group in groups.items():
        by_project = defaultdict(dict)
        for assignment_id in group["AssignmentIds"]:
            if shift := assigned.get(assignment_id):
                by_project[shift.common_project][shift] = None
        if not by_project:
            continue
        rows = []
        day = group["Date"]
        for name, shifts in by_project.items():
            rows.extend([("Κοινό έργο", name), ("Βάρδια", _with_counts(s.kind for s in shifts))])
            same_hours, partial = [], []
            for other in ordered.get(name, ()):
                coinciding = [shift for shift in shifts if not shift.cancelled and shift != other
                              and shift.start < other.end and other.start < shift.end]
                if not coinciding:
                    continue
                title = (projects.get(other.project_id) or {}).get("name")
                label = " · ".join(filter(None, (other.kind, _span(other.start, other.end, day), title)))
                if any((shift.start, shift.end) == (other.start, other.end) for shift in coinciding):
                    same_hours.append(label)
                else:
                    common = {(max(s.start, other.start), min(s.end, other.end)) for s in coinciding}
                    common_times = ", ".join(_span(start, end, day) for start, end in sorted(common))
                    partial.append(f"{label} (κοινές ώρες {common_times})")
            if same_hours:
                rows.append(("Ίδιο ωράριο", _with_counts(same_hours, " | ")))
            if partial:
                rows.append(("Επικαλυπτόμενες βάρδιες", _with_counts(partial, " | ")))
        details[key] = rows
    return details
