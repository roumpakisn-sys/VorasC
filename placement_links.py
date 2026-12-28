"""Plan linked visits using the existing atomic assignment save."""

from datetime import datetime, timezone
from uuid import uuid4

from availability_rules import as_day, mins
import periodic_visits
import placement_company
import placement_details
import placement_roles


LABELS = {
    "repeat": "Επανάληψη εργασίας",
    "supplement": "Συμπληρωματική εργασία",
    "transfer": "Μεταφορά ακυρωμένης εργασίας",
}
MOVE_LABEL = "Μεταφορά εργασίας"


def source_available(group, kind):
    link = group.get("LinkedVisit") or {}
    if kind == "move":
        return not group.get("is_cancelled") and not link.get("transfer_to")
    if kind == "transfer":
        return bool(group.get("is_cancelled")) and not link.get("transfer_to")
    return kind in LABELS


def rows_for_group(group, assignments):
    ids = set(group["AssignmentIds"])
    rows = [dict(row) for row in assignments if row.get("id") in ids]
    reference = {
        "date": group["Date"].isoformat(), "start": group["StartTime"], "end": group["EndTime"],
        "project": group["ProjectId"], "cancel_reason": group.get("cancel_reason") or "",
    }
    if not ids or len(ids) != len(rows) or any(
        _reference(row) != reference
        or bool(row.get("is_cancelled")) != bool(group.get("is_cancelled"))
        or (row.get("visit_link") or None) != group.get("LinkedVisit")
        for row in rows
    ):
        raise ValueError("Η αρχική μπάρα έχει αλλάξει. Επίλεξέ την ξανά.")
    return [{**row, "visit_link": row.get("visit_link")} for row in rows]


def _reference(row):
    return {
        "date": as_day(row["date"]).isoformat(),
        "start": str(row["startTime"])[:5], "end": str(row["endTime"])[:5],
        "project": row["projectId"], "cancel_reason": row.get("cancel_reason") or "",
    }


def plan(before, group, kind, day, start, end, arrival, employees, description, owner):
    if kind not in LABELS or not source_available(group, kind):
        raise ValueError("Η μπάρα έχει ήδη μεταφερθεί ή έχει αλλάξει.")
    if start == end:
        raise ValueError("Η ώρα λήξης πρέπει να διαφέρει από την ώρα έναρξης.")
    source = before[0]
    original = _reference(source)
    if kind == "transfer" and (day.isoformat(), start, end) == (
        original["date"], original["start"], original["end"],
    ):
        raise ValueError("Επίλεξε νέα ημερομηνία ή νέο ωράριο για τη μεταφορά.")
    source_link = dict(group.get("LinkedVisit") or {})
    source_link.setdefault("id", str(uuid4()))
    source_link.setdefault("chain", source_link["id"])
    child_id = str(uuid4())
    child = {
        "id": child_id, "chain": source_link["chain"], "parent": source_link["id"], "kind": kind,
        "origin": original, "by": owner, "at": datetime.now(timezone.utc).isoformat(),
    }
    if kind == "transfer":
        source_link["transfer_to"] = child_id
        source_link["transfer_date"] = day.isoformat()

    notes = placement_roles.combine_notes(description, group.get("SupportRoles"))
    notes = placement_details.combine_notes(notes, group.get("ProjectDetails"))
    notes = placement_company.combine_notes(notes, group.get("Company"))
    if kind == "transfer":
        _, periodic = periodic_visits.split_notes(source.get("notes"))
        notes = periodic_visits.combine_notes(notes, periodic)

    template = {
        "projectId": group["ProjectId"], "date": day,
        "startTime": start, "endTime": end, "arrivalTime": arrival,
        "colorName": group["ColorName"], "colorHex": group["ColorHex"],
        "is_general": group.get("IsGeneral", False), "notes": notes,
        "is_cancelled": False, "cancel_reason": "", "recurring_id": None,
        "visit_link": child,
    }
    new_rows = [{**template, "id": str(uuid4()), "employeeId": employee}
                for employee in (employees or [""])]
    return [{**row, "visit_link": source_link} for row in before] + new_rows, new_rows[0]["id"]


def plan_move(before, group, day, start, end, arrival):
    """Move the existing bar using the same rows and retaining worker details."""
    if not source_available(group, "move") or not before:
        raise ValueError("Επίλεξε ενεργή μπάρα για μεταφορά.")
    start_minute, end_minute = mins(start), mins(end)
    if (day is None or start_minute is None or end_minute is None
            or start_minute == end_minute
            or (end_minute < start_minute and group["StartTime"] <= group["EndTime"])):
        raise ValueError("Επίλεξε έγκυρη ημερομηνία και ώρα λήξης μετά την έναρξη.")
    if (day, start, end, arrival) == (
        group["Date"], group["StartTime"], group["EndTime"], group.get("ArrivalTime") or "",
    ):
        raise ValueError("Επίλεξε νέα ημερομηνία ή νέο ωράριο για τη μεταφορά.")
    return [dict(row, date=day, startTime=start, endTime=end, arrivalTime=arrival) for row in before]


def badge(link):
    if not link:
        return ""
    if next_day := as_day(link.get("transfer_date")):
        return f"Μεταφέρθηκε για {next_day:%d/%m}"
    day = as_day((link.get("origin") or {}).get("date"))
    if day and link.get("kind") == "transfer":
        return f"Μεταφέρθηκε από {day:%d/%m}"
    return LABELS.get(link.get("kind"), "")


def related_visits(assignments, chain):
    representatives = {}
    for row in assignments:
        link = row.get("visit_link") or {}
        if link.get("chain") == chain:
            representatives.setdefault(link["id"], row)
    return sorted(representatives.values(), key=lambda row: (as_day(row["date"]), str(row["startTime"]), row["id"]))
