"""Read-only shift labels and overlap details for Gantt bars."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from assignment_policy import interval
from recurring_project_links import index_links, shift_from_title


SHORT_LABELS = {"Πρωινή": "Π", "Μεσημεριανή": "Μ", "Βραδινή": "Β"}


@dataclass(frozen=True)
class Shift:
    series_id: str
    project_id: str
    common_project: str | None
    kind: str
    start: datetime
    end: datetime
    cancelled: bool

    @property
    def scope(self):
        return ("common", self.common_project) if self.common_project else ("project", self.project_id)


@dataclass(frozen=True)
class ShiftLabel:
    kind: str
    text: str
    compact: str


@dataclass
class BarShiftDetails:
    own: list[ShiftLabel]
    same: list[ShiftLabel]
    overlapping: list[ShiftLabel]
    same_inside: bool
    preview: list[tuple[str, str]]


def _order(shift, projects):
    title = (projects.get(shift.project_id) or {}).get("name") or ""
    return shift.start, shift.end, title.casefold(), shift.project_id, shift.series_id


def _span(start, end, day):
    fmt = "%H:%M" if start.date() == end.date() == day else "%d/%m %H:%M"
    return f"{start:{fmt}}–{end:{fmt}}"


def _with_counts(values, separator=" · "):
    return separator.join(f"{value} ({count} βάρδιες)" if count > 1 else value
                      for value, count in Counter(values).items())


def bar_shift_details(groups, assignments_by_date, week, patterns, projects):
    """Keep distinct series even when their assignments share an existing bar."""
    links = index_links(patterns)
    kinds = {pid: kind for pid, row in projects.items() if (kind := shift_from_title(row.get("name")))}
    if not links and not kinds:
        return {}

    assigned = {}
    active = defaultdict(set)
    for offset in range(-1, 8):
        day = week + timedelta(days=offset)
        for row in assignments_by_date.get(day, ()):
            series_id, project_id = row.get("recurring_id"), row.get("projectId")
            link = links.get((series_id, project_id))
            name, kind = link if link else (None, kinds.get(project_id))
            if not kind or not row.get("id"):
                continue
            try:
                start, end = interval(row)
            except ValueError:
                continue
            shift = Shift(series_id or "", project_id, name, kind, start, end, bool(row.get("is_cancelled")))
            assigned[row["id"]] = shift
            if not shift.cancelled:
                active[shift.scope].add(shift)

    ordered = {scope: sorted(shifts, key=lambda s: _order(s, projects)) for scope, shifts in active.items()}
    labels = {}
    for shifts in ordered.values():
        by_kind = defaultdict(list)
        for shift in shifts:
            by_kind[shift.start.date(), shift.kind].append(shift)
        for (_, kind), matching in by_kind.items():
            for index, shift in enumerate(matching, start=1):
                numbered = len(matching) > 1
                labels[shift] = ShiftLabel(kind, f"{kind} {index}" if numbered else kind,
                                           f"{SHORT_LABELS[kind]}{index}" if numbered else SHORT_LABELS[kind])

    def label_for(shift):
        return labels.get(shift) or ShiftLabel(shift.kind, shift.kind, SHORT_LABELS[shift.kind])

    details = {}
    for key, group in groups.items():
        by_project = defaultdict(set)
        for assignment_id in group["AssignmentIds"]:
            if shift := assigned.get(assignment_id):
                by_project[shift.scope].add(shift)
        if not by_project:
            continue
        rows, own, same, overlapping = [], [], [], []
        same_inside = False
        day = group["Date"]
        for scope, members in by_project.items():
            shifts = sorted(members, key=lambda s: _order(s, projects))
            current = [label_for(s) for s in shifts]
            own.extend(current)
            if shifts[0].common_project:
                rows.append(("Κοινό έργο", shifts[0].common_project))
            rows.append(("Βάρδια", _with_counts(label.text for label in current)))
            same_hours, partial = [], []
            for other in ordered.get(scope, ()):
                coinciding = [shift for shift in shifts if not shift.cancelled and shift != other
                              and shift.start < other.end and other.start < shift.end]
                if not coinciding:
                    continue
                title = (projects.get(other.project_id) or {}).get("name")
                shift_label = label_for(other)
                label = " · ".join(filter(None, (shift_label.text, _span(other.start, other.end, day), title)))
                if any((shift.start, shift.end) == (other.start, other.end) for shift in coinciding):
                    same_hours.append(label)
                    if other in members:
                        same_inside = True
                    else:
                        same.append(shift_label)
                else:
                    common = {(max(s.start, other.start), min(s.end, other.end)) for s in coinciding}
                    common_times = ", ".join(_span(start, end, day) for start, end in sorted(common))
                    partial.append(f"{label} (κοινές ώρες {common_times})")
                    overlapping.append(shift_label)
            if same_hours:
                rows.append(("Ίδιο ωράριο", _with_counts(same_hours, " | ")))
            if partial:
                rows.append(("Επικαλυπτόμενες βάρδιες", _with_counts(partial, " | ")))
        details[key] = BarShiftDetails(own, same, overlapping, same_inside, rows)
    return details
