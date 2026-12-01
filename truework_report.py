"""Monthly coverage and work totals for TRUEWORK assignments."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

import config
import periodic_visits
import placement_company
import placement_confirmation
import placement_details
import placement_hours
import stadium_tracking
from gantt_helpers import assignment_absence_names, assignment_color
from replacement_engine import as_date, is_cancelled, leave_dates_hit, minutes_worked


COVERED = "Με προσωπικό"
PARTIAL = "Μερικώς ακάλυπτη"
UNSTAFFED = "Ακάλυπτη"
CANCELLED = "Ακυρωμένη"
PENDING = placement_confirmation.PENDING_LABEL
ATTENDANCE_PENDING = "Εκκρεμούν παρουσίες"
UNLINKED_ATTENDANCE = "Παρουσίες χωρίς σύνδεση βάρδιας"


@dataclass
class Shift:
    project_id: str
    day: date
    start: str
    end: str
    arrival: str
    address: str
    cancelled: bool
    pending: bool
    cancel_reason: str
    workers: set[str] = field(default_factory=set)
    absences: set[str] = field(default_factory=set)
    replacements: set[str] = field(default_factory=set)
    vacancies: int = 0
    regular: bool = False
    is_general: bool = False
    visit_name: str | None = None
    scheduled_minutes: int = 0
    actual_minutes: float = 0
    estimated_minutes: int = 0
    stadium: bool = False
    has_schedule: bool = True
    unrecorded_slots: int = 0
    attendance: list[dict] = field(default_factory=list)
    glasswork: bool = False

    @property
    def schedule(self):
        return f"{self.start}–{self.end}" if self.has_schedule else "—"

    @property
    def kind(self):
        if not self.has_schedule:
            return UNLINKED_ATTENDANCE
        if self.visit_name is not None:
            kind = f"Περιοδική επίσκεψη · {self.visit_name}" if self.visit_name else "Περιοδική επίσκεψη"
        elif self.regular:
            kind = "Τακτικό"
        elif self.is_general:
            kind = "Γενικός καθαρισμός"
        else:
            kind = "Μεμονωμένο"
        return f"Υαλοπίνακες · {kind}" if self.glasswork else kind

    @property
    def status(self):
        if self.cancelled:
            return CANCELLED
        if self.pending:
            return PENDING
        if not self.has_schedule:
            return UNLINKED_ATTENDANCE
        if self.unrecorded_slots:
            return ATTENDANCE_PENDING
        if not self.workers:
            return UNSTAFFED
        if self.vacancies:
            return PARTIAL
        return COVERED


def month_assignments(assignments_by_date, projects, first, end):
    yellow = config.BASIC_COLORS["Κίτρινο"].lstrip("#").casefold()
    selected = []
    for day, rows in assignments_by_date.items():
        if not first <= day < end:
            continue
        for row in rows:
            color = assignment_color(row, projects.get(row.get("projectId")))
            company = placement_company.for_blue(placement_company.split_notes(row.get("notes"))[1], color)
            if color.strip().lstrip("#").casefold() == yellow or company == "truework":
                selected.append(row)
    return selected


def _slot_key(assignment_id, project_id, day):
    return str(assignment_id), str(project_id), day


def _add_stadium_attendance(shift, records, employees):
    present, absent = set(), set()
    for employee_id, row in records.items():
        name = row.get("employee_name") or employees.get(employee_id) or "Άγνωστος εργαζόμενος"
        shift.attendance.append({**row, "employee_name": name})
        if row.get("did_work", True):
            present.add(name)
            shift.actual_minutes += row.get("worked_minutes") or 0
        else:
            absent.add(name)
    shift.workers.update(present)
    shift.absences.update(absent)
    if absent:
        shift.replacements.update(present - absent)
    return bool(present)


def month_shifts(assignments, employees, leaves, attendance=(), *, projects=None):
    """Use recorded stadium attendance and the existing coverage rules for other projects."""
    projects = projects or {}
    leaves_by_employee = defaultdict(list)
    for leave in leaves:
        leaves_by_employee[str(leave.get("employeeId") or "")].append(leave)

    attendance_by_slot = defaultdict(dict)
    for row in attendance:
        key = _slot_key(row["assignment_id"], row["project_id"], as_date(row["work_date"]))
        attendance_by_slot[key][str(row["employee_id"])] = row

    stadium_project_ids = {project_id for _, project_id, _ in attendance_by_slot}
    shifts = {}
    for row in assignments:
        day = as_date(row.get("date"))
        project_id = str(row.get("projectId") or "")
        start, end, arrival = (str(row.get(key) or "")[:5] for key in ("startTime", "endTime", "arrivalTime"))
        notes = row.get("notes") or ""
        _, details = placement_details.split_notes(notes)
        _, visit = periodic_visits.split_notes(notes)
        cancelled = is_cancelled(row)
        pending = not cancelled and placement_confirmation.is_pending(row)
        cancel_reason = (row.get("cancel_reason") or "") if cancelled else ""
        address = details["address"]
        is_general = bool(row.get("is_general"))
        project = projects.get(row.get("projectId")) or {}
        color = assignment_color(row, project)
        company = placement_company.for_blue(placement_company.split_notes(notes)[1], color)
        glasswork = company == "truework"
        slot = _slot_key(row.get("id"), project_id, day)
        key = (project_id, day, start, end, arrival, address, is_general,
               visit["visit_id"] if visit else None, cancelled, pending, cancel_reason, glasswork)
        if key not in shifts:
            project_name = project.get("name") or ""
            display = placement_details.project_label(project_name, details)
            if visit:
                display += " | " + visit["name"]
            stadium = not glasswork and (project_id in stadium_project_ids or stadium_tracking.is_stadium_bar({
                "Project": project_name, "ProjectDisplay": display, "ColorHex": color,
            }))
            shifts[key] = Shift(
                project_id, day, start, end, arrival, address, cancelled, pending, cancel_reason,
                is_general=is_general, visit_name=visit["name"] if visit else None,
                stadium=stadium, glasswork=glasswork,
            )
        shift = shifts[key]
        shift.regular |= bool(row.get("recurring_id"))
        scheduled = minutes_worked(row)
        shift.scheduled_minutes += scheduled
        employee_id = str(row.get("employeeId") or "").strip()
        records = attendance_by_slot.pop(slot, {})
        if shift.stadium or records:
            worked = _add_stadium_attendance(shift, records, employees)
            if not cancelled and not worked:
                if employee_id and employee_id not in records:
                    shift.unrecorded_slots += 1
                else:
                    shift.vacancies += 1
            continue

        absence_names = assignment_absence_names(notes)
        shift.absences.update(absence_names)
        if cancelled:
            continue
        if not employee_id:
            shift.vacancies += 1
            continue

        name = employees.get(employee_id) or "Άγνωστος εργαζόμενος"
        employee_leaves = leaves_by_employee.get(employee_id)
        if employee_leaves and scheduled > 0 and leave_dates_hit(employee_id, row, employee_leaves):
            shift.absences.add(name)
            shift.vacancies += 1
        else:
            shift.workers.add(name)
            actual_hours = placement_hours.split_notes(notes)[1]
            if actual_hours is None:
                shift.estimated_minutes += scheduled
            else:
                shift.actual_minutes += actual_hours * 60

            if any(absent.casefold() != name.casefold() for absent in absence_names):
                shift.replacements.add(name)

    unlinked = {}
    for (_, project_id, day), records in attendance_by_slot.items():
        key = (project_id, day)
        if key not in unlinked:
            unlinked[key] = Shift(project_id, day, "", "", "", "", False, False, "",
                                  stadium=True, has_schedule=False)
        _add_stadium_attendance(unlinked[key], records, employees)

    return sorted(
        [*shifts.values(), *unlinked.values()],
        key=lambda shift: (shift.day, not shift.has_schedule, shift.start, shift.end, shift.project_id, shift.address),
    )


def proforma_groups(shifts):
    """Include scheduled work in the totals once it is active and confirmed."""
    grouped = defaultdict(list)
    for shift in shifts:
        if not shift.cancelled and not shift.pending:
            grouped[(shift.project_id, shift.address, shift.kind)].append(shift)
    return dict(grouped)
