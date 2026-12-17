import pandas as pd
from datetime import datetime, date, timedelta
import textwrap
import re
import placement_roles
import placement_details


def get_local_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Athens")).date()
    except Exception:
        return (datetime.utcnow() + timedelta(hours=3)).date()


def get_employee_name(emp_id, emp_map):
    if not emp_id:
        return "Χωρίς Προσωπικό"
    emp = emp_map.get(emp_id)
    return emp.get("name", "Άγνωστος") if emp else "Άγνωστος"


def get_project_info(proj_id, proj_map):
    return proj_map.get(proj_id)


def _to_time_dt(time_value):
    return datetime.combine(
        datetime(1970, 1, 1),
        datetime.strptime(str(time_value)[:5], "%H:%M").time(),
    )


def _clean_leave_note_from_bar(notes):
    """
    Αφαιρεί από την ορατή μπάρα τεχνικές σημειώσεις τύπου:
    [Άδεια: ΟΝΟΜΑ]

    Η πληροφορία μπορεί να υπάρχει ακόμη στις raw σημειώσεις/Notes_List για εσωτερική χρήση,
    αλλά δεν πρέπει να γράφεται μέσα στη μπάρα.
    """
    clean = re.sub(r"\[Άδεια:\s*[^\]]+\]", "", notes or "")
    clean = re.sub(r"\s*\|\s*", " | ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    clean = clean.strip("|").strip()
    return clean


def generate_gantt_chart(
    start_of_week,
    zoom_factor,
    presentation_mode,
    data_version,
    assignments_by_date,
    leaves,
    employees,
    projects,
    emp_map,
    proj_map,
    *,
    stadium_absences=(),
    periodic_patterns=(),
):
    """
    Δημιουργεί τα δεδομένα του Gantt.

    Η σελίδα χρησιμοποιεί κυρίως τα wk_groups και export_data.
    Το πρώτο επιστρεφόμενο αντικείμενο κρατιέται για συμβατότητα με την παλιά Plotly έκδοση.
    """
    from assignment_policy import index_handoff_shifts, previous_project_handoff
    from gantt_bar_identity import bar_fields
    import placement_company
    import placement_confirmation
    import placement_hours
    import periodic_visits
    import stadium_tracking
    export_data = []
    wk_groups = {}
    periodic_targets = {task["id"]: task for task in periodic_visits.get_targets(periodic_patterns)}

    emp_short_names = {}
    for emp in employees or []:
        if not isinstance(emp, dict) or "id" not in emp:
            continue
        eid = emp["id"]
        full_name = emp.get("name", "Άγνωστος")
        parts = full_name.split()
        emp_short_names[eid] = f"{parts[-1]} {parts[0][0]}." if len(parts) > 1 else full_name

    day_names_gr = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]

    for i in range(7):
        curr_date = start_of_week + timedelta(days=i)
        day_assigns = assignments_by_date.get(curr_date, []) if assignments_by_date else []
        if not day_assigns:
            continue

        absent_ids = {
            row["id"] for row in day_assigns
            if stadium_absences and isinstance(row, dict) and row.get("employeeId")
            and stadium_tracking.assignment_attendance_key(row) in stadium_absences
        }
        shifts_by_employee = index_handoff_shifts(
            row for row in day_assigns if isinstance(row, dict) and row.get("id") not in absent_ids
        )

        groups = {}
        handoff_source_ids = set()
        for a in day_assigns:
            if not isinstance(a, dict):
                continue

            project_id = a.get("projectId")
            proj = get_project_info(project_id, proj_map)
            bar = bar_fields(a, curr_date, proj, periodic_targets=periodic_targets)
            key = bar["Key"]
            match_opponent = bar["MatchOpponent"]
            actual_hours = bar["ActualHours"]
            notes = a.get("notes", "") or ""

            if key not in groups:
                groups[key] = {
                    **bar,
                    "Start": _to_time_dt(bar["StartTime"]),
                    "End": _to_time_dt(bar["EndTime"]),
                    "Employees": [],
                    "EmployeeHandoffs": {},
                    "EmployeeIds": [],
                    "ScheduledEmployeeIds": [],
                    "AssignmentIds": [],
                    "Notes_List": [],
                    "Notes_Raw": "",
                    "Notes": "",
                    "LegendGroup": f"{bar['Project']} ({bar['ColorName']})",
                    "RecurringId": a.get("recurring_id"),
                    "HasAssignedEmployee": False,
                }

            if match_opponent and not groups[key]["MatchOpponent"]:
                groups[key]["MatchOpponent"] = match_opponent
            if groups[key]["ActualHours"] != actual_hours:
                groups[key]["ActualHours"] = None

            if notes and notes not in groups[key]["Notes_List"]:
                groups[key]["Notes_List"].append(notes)

            employee_id = a.get("employeeId")
            groups[key]["ScheduledEmployeeIds"].append(employee_id)
            groups[key]["AssignmentIds"].append(a.get("id"))
            if a.get("id") in absent_ids:
                continue
            groups[key]["EmployeeIds"].append(employee_id)

            if not employee_id:
                # Δεν προσθέτουμε εδώ το "ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ".
                # Θα προστεθεί μετά μόνο αν η μπάρα δεν έχει ΚΑΝΕΝΑΝ πραγματικό εργαζόμενο.
                continue

            groups[key]["HasAssignedEmployee"] = True
            formatted_name = emp_short_names.get(employee_id, get_employee_name(employee_id, emp_map))

            if previous := previous_project_handoff(a, shifts_by_employee):
                previous_row, _, previous_end = previous
                previous_project = get_project_info(previous_row.get("projectId"), proj_map)
                if previous_project:
                    project = previous_project.get("name", "Άγνωστο")
                    groups[key]["EmployeeHandoffs"][employee_id] = (project, previous_end.strftime("%H:%M"))
                    if previous_id := previous_row.get("id"):
                        handoff_source_ids.add(previous_id)
                    formatted_name = f"[ΜΕΤΑ ΑΠΟ '{project}' ▶ {formatted_name}]"

            groups[key]["Employees"].append(formatted_name)

        for g in groups.values():
            g["HandoffSourceEmployeeIds"] = [
                employee_id for assignment_id, employee_id in zip(g["AssignmentIds"], g["ScheduledEmployeeIds"])
                if assignment_id in handoff_source_ids
            ]
            if not g.get("HasAssignedEmployee", False):
                g["Employees"] = ["ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ"]

            g["Notes_Raw"] = " | ".join(g["Notes_List"])
            free_notes = {}
            for note in g["Notes_List"]:
                note, _ = placement_roles.split_notes(note)
                note, _ = placement_details.split_notes(note)
                note, _ = placement_company.split_notes(note)
                note, _ = placement_hours.split_notes(note)
                note, _ = periodic_visits.split_notes(note)
                note, _ = placement_confirmation.split_notes(note)
                if note:
                    free_notes[note] = None
            g["Notes"] = _clean_leave_note_from_bar(placement_roles.combine_notes(
                " | ".join(free_notes), g["SupportRoles"]
            ))

            if (g["IsStadium"] or g["MatchOpponent"]) and not g["is_cancelled"]:
                title, g["Notes"] = stadium_tracking.match_bar_text(
                    g["Project"], g["Notes"], g["StartTime"], g["EndTime"], linked=bool(g["MatchOpponent"]),
                )
                g["ProjectDisplay"] = title + g["ProjectDisplay"][len(g["Project"]):]

            export_data.append({
                "Ημερομηνία": curr_date.strftime("%d/%m/%Y"),
                "Ημέρα": day_names_gr[i],
                "Έργο": g["ProjectDisplay"],
                "Προσωπικό": ", ".join(g["Employees"]),
                "Ώρα Προσέλευσης": g["ArrivalTime"] if g["ArrivalTime"] else "-",
                "Ώρα Έναρξης": g["StartTime"],
                "Ώρα Λήξης": g["EndTime"],
                "Πραγματικές Ώρες": g["ActualHours"],
                "Παρατηρήσεις": g["Notes"],
                "Γενικός": "ΝΑΙ" if g.get("IsGeneral", False) else "ΟΧΙ",
                "Ακυρωμένο": "ΝΑΙ" if g["is_cancelled"] else "ΟΧΙ",
                "Λόγος Ακύρωσης": g["cancel_reason"],
            })

        wk_groups.update(groups)

    # Συμβατότητα με την παλιά επιστροφή fig, wk_groups, export_data.
    return None, wk_groups, export_data

