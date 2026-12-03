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
):
    """
    Δημιουργεί τα δεδομένα του Gantt.

    Η σελίδα χρησιμοποιεί κυρίως τα wk_groups και export_data.
    Το πρώτο επιστρεφόμενο αντικείμενο κρατιέται για συμβατότητα με την παλιά Plotly έκδοση.
    """
    from assignment_policy import interval
    from gantt_helpers import assignment_color
    import placement_company
    import placement_confirmation
    import placement_hours
    import periodic_visits
    import stadium_tracking
    export_data = []
    wk_groups = {}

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
        emp_day_assigns = {}
        shift_times = {}
        for da in day_assigns:
            if not isinstance(da, dict) or da.get("is_cancelled"):
                continue
            eid = da.get("employeeId")
            assignment_id = da.get("id")
            if eid and assignment_id not in absent_ids:
                try:
                    shift_times[assignment_id] = interval(da)
                except ValueError:
                    continue
                emp_day_assigns.setdefault(eid, []).append(da)

        groups = {}
        for a in day_assigns:
            if not isinstance(a, dict):
                continue

            project_id = a.get("projectId")
            proj = get_project_info(project_id, proj_map)
            project_name = proj.get("name", "Άγνωστο") if proj else "Άγνωστο"

            c_hex = assignment_color(a, proj)
            c_name = a.get("colorName", "Προεπιλογή")
            notes = a.get("notes", "") or ""
            _, match_opponent = placement_details.split_match_link(notes)
            _, support_roles = placement_roles.split_notes(notes)
            _, project_details = placement_details.split_notes(notes)
            _, company = placement_company.split_notes(notes)
            company = placement_company.for_blue(company, c_hex)
            _, actual_hours = placement_hours.split_notes(notes)
            _, periodic_link = periodic_visits.split_notes(notes)
            project_display = placement_details.project_label(project_name, project_details)
            if periodic_link:
                project_display += ' | ' + periodic_link['name']
            is_stadium = stadium_tracking.is_stadium_bar({
                "Project": project_name, "ProjectDisplay": project_display, "ColorHex": c_hex,
            })
            _, customer_confirmation = placement_confirmation.split_notes(notes)
            is_canc = bool(a.get("is_cancelled", False))
            c_reason = a.get("cancel_reason", "") or ""
            is_general = bool(a.get("is_general", False))

            arrival_time = a.get("arrivalTime", "") or ""
            if arrival_time:
                arrival_time = str(arrival_time)[:5]

            start_time = str(a.get("startTime", "09:00"))[:5]
            end_time = str(a.get("endTime", "17:00"))[:5]

            key = (
                f"{curr_date}_{project_id}_{start_time}_{end_time}_{c_hex}_"
                f"{is_canc}_{c_reason}_{arrival_time}_{is_general}"
                f"{placement_roles.group_suffix(support_roles)}"
                f"{placement_details.group_suffix(project_details)}"
                f"{'_company_' + company if company else ''}"
                f"{placement_hours.group_suffix(None if is_stadium or match_opponent else actual_hours)}"
                f"{periodic_visits.group_suffix(notes)}"
                f"{placement_confirmation.group_suffix(customer_confirmation)}"
            )

            if key not in groups:
                legend_val = f"{project_name} ({c_name})"
                groups[key] = {
                    "Key": key,
                    "ProjectId": project_id,
                    "Date": curr_date,
                    "Project": project_name,
                    "ProjectDisplay": project_display,
                    "ProjectDetails": project_details,
                    "Company": company,
                    "IsStadium": is_stadium,
                    "MatchOpponent": match_opponent,
                    "ActualHours": actual_hours,
                    "CustomerConfirmation": customer_confirmation,
                    "ArrivalTime": arrival_time,
                    "StartTime": start_time,
                    "EndTime": end_time,
                    "Start": _to_time_dt(start_time),
                    "End": _to_time_dt(end_time),
                    "Employees": [],
                    "EmployeeHandoffs": {},
                    "EmployeeIds": [],
                    "ScheduledEmployeeIds": [],
                    "AssignmentIds": [],
                    "ColorHex": c_hex,
                    "ColorName": c_name,
                    "Notes_List": [],
                    "Notes_Raw": "",
                    "Notes": "",
                    "SupportRoles": support_roles,
                    "is_cancelled": is_canc,
                    "cancel_reason": c_reason,
                    "LegendGroup": legend_val,
                    "RecurringId": a.get("recurring_id"),
                    "IsGeneral": is_general,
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

            if times := shift_times.get(a.get("id")):
                start, end = times
                # A nested shift can start later and still be the one that ends first.
                previous = max(
                    (other for other in emp_day_assigns[employee_id]
                     if other.get("projectId") != project_id
                     and start < shift_times[other.get("id")][1] < end),
                    key=lambda other: shift_times[other.get("id")][1],
                    default=None,
                )
                if previous:
                    previous_project = get_project_info(previous.get("projectId"), proj_map)
                    if previous_project:
                        project = previous_project.get("name", "Άγνωστο")
                        handoff_time = shift_times[previous.get("id")][1].strftime("%H:%M")
                        groups[key]["EmployeeHandoffs"][employee_id] = (project, handoff_time)
                        formatted_name = f"[ΜΕΤΑ ΑΠΟ '{project}' ▶ {formatted_name}]"

            groups[key]["Employees"].append(formatted_name)

        for g in groups.values():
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

