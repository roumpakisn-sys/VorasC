"""The grouping fields shared by the Gantt and its audit history."""

from gantt_helpers import assignment_color
import periodic_visits
import placement_company
import placement_confirmation
import placement_details
import placement_hours
import placement_roles
import stadium_tracking


def bar_fields(a, curr_date, proj, *, periodic_targets=None):
    project_id = a.get("projectId")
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
    task = None
    if periodic_link and periodic_targets:
        task = periodic_visits.linked_target(periodic_link['task_id'], project_id, periodic_targets)
    display_details = placement_details.with_address(project_details, periodic_visits.task_address(task))
    project_display = placement_details.project_label(project_name, display_details)
    if periodic_link:
        project_display += ' | ' + (task['name'] if task else periodic_link['name'])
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

    visit_link = a.get("visit_link") or {}
    visit_id = visit_link.get("id")
    key = (
        f"{curr_date}_{project_id}_{start_time}_{end_time}_{c_hex}_"
        f"{is_canc}_{c_reason}_{arrival_time}_{is_general}"
        f"{placement_roles.group_suffix(support_roles)}"
        f"{placement_details.group_suffix(project_details)}"
        f"{'_company_' + company if company else ''}"
        f"{placement_hours.group_suffix(None if is_stadium or match_opponent else actual_hours)}"
        f"{periodic_visits.group_suffix(notes)}"
        f"{placement_confirmation.group_suffix(customer_confirmation)}"
        f"{'_visit_' + visit_id if visit_id else ''}"
    )
    return {
        "Key": key, "ProjectId": project_id, "Date": curr_date, "Project": project_name,
        "ProjectDisplay": project_display, "ProjectDetails": display_details, "Company": company,
        "IsStadium": is_stadium, "MatchOpponent": match_opponent, "ActualHours": actual_hours,
        "CustomerConfirmation": customer_confirmation, "ArrivalTime": arrival_time,
        "StartTime": start_time, "EndTime": end_time, "ColorHex": c_hex, "ColorName": c_name,
        "SupportRoles": support_roles, "is_cancelled": is_canc, "cancel_reason": c_reason,
        "IsGeneral": is_general, "LinkedVisit": visit_link if visit_id else None,
    }
