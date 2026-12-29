"""Read-only shift labels and overlap details for Gantt bars."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import placement_details
from assignment_policy import interval
from recurring_project_links import index_links, site_key


SHORT_LABELS = {"Πρωινή": "Π", "Μεσημεριανή": "Μ", "Βραδινή": "Β"}


@dataclass(frozen=True)
class Shift:
    series_id: str
    project_id: str
    common_project: str
    site: tuple[str, str]
    address: str = field(compare=False)
    kind: str
    start: datetime
    end: datetime
    cancelled: bool

    @property
    def scope(self):
        return self.common_project, self.site


@dataclass(frozen=True)
class ShiftLabel:
    kind: str
    text: str
    compact: str


@dataclass
class BarShiftDetails:
    own: list[ShiftLabel]
    same: list[ShiftLabel]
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
    """Compare linked series within the same site, using each placement's address."""
    patterns = tuple(patterns or ())
    links = index_links(patterns)
    if not links:
        return {}
    series_addresses = {
        pattern["id"]: placement_details.split_notes(pattern.get("notes"))[1]["address"]
        for pattern in patterns if isinstance(pattern, dict) and pattern.get("id")
    }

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
            _, details = placement_details.split_notes(row.get("notes"))
            address = details["address"] or series_addresses.get(series_id, "")
            shift = Shift(series_id, project_id, name, site_key(address, project_id), address,
                          kind, start, end, bool(row.get("is_cancelled")))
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
        by_site = defaultdict(set)
        for assignment_id in group["AssignmentIds"]:
            if shift := assigned.get(assignment_id):
                by_site[shift.scope].add(shift)
        if not by_site:
            continue
        rows, own, same = [], [], []
        same_inside = False
        day = group["Date"]
        for scope, members in by_site.items():
            shifts = sorted(members, key=lambda s: _order(s, projects))
            current = [label_for(s) for s in shifts]
            own.extend(current)
            rows.append(("Κοινό έργο", shifts[0].common_project))
            if shifts[0].address:
                rows.append(("Διεύθυνση", shifts[0].address))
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
                    partial.append(f"{label} (επικάλυψη {common_times})")
            if same_hours:
                rows.append(("Ίδιο ωράριο", _with_counts(same_hours, " | ")))
            if partial:
                rows.append(("Επικαλυπτόμενες βάρδιες", _with_counts(partial, " | ")))
        details[key] = BarShiftDetails(own, same, same_inside, rows)
    return details
