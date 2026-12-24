"""Employee lookup and editing inside the Gantt dashboard."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path
from uuid import UUID


_FIELDS = ("name", "position", "phone", "id_number", "status", "is_external_crew")
_TEXT_FIELDS = ("first_name", "last_name", "position", "phone", "id_number", "status")
_POSITIONS = ("ΕΡΓΑΤΗΣ", "ΕΠΟΠΤΗΣ", "ΟΔΗΓΟΣ")
_STATUSES = ("Ενεργός", "Ανενεργός")
_STATUS_CHANGES = {"deactivate": "Ανενεργός", "reactivate": "Ενεργός"}
_COMPONENT_KEY = "employee_directory_component"
_RESPONSE_KEY = "employee_directory_response"


class EmployeeSaveError(ValueError):
    pass


def _version(row):
    snapshot = [row.get(field) for field in (*_FIELDS, "updated_at")]
    return hashlib.sha256(json.dumps(snapshot, default=str).encode()).hexdigest()


def directory_rows(employees):
    rows = []
    for employee in employees:
        if not isinstance(employee, dict) or not employee.get("id") or not str(employee.get("name") or "").strip():
            continue
        row = {field: str(employee.get(field) or "").strip() for field in _FIELDS[:-1]}
        row["status"] = row["status"] or _STATUSES[0]
        row["is_external_crew"] = bool(employee.get("is_external_crew", False))
        rows.append(dict(row, id=str(employee["id"]), version=_version(employee)))
    return rows


def _find_employee(client, employee_id):
    rows = client.table("employees").select("*").eq("id", employee_id).limit(1).execute().data
    return next(iter(rows or ()), None)


def _values(request, before):
    draft = request.get("fields")
    if (not isinstance(draft, dict) or not all(isinstance(draft.get(field), str) for field in _TEXT_FIELDS)
            or not isinstance(draft.get("is_external_crew"), bool)):
        raise EmployeeSaveError("Έλεγξε τα στοιχεία του υπαλλήλου.")
    fields = {field: draft[field].strip() for field in _TEXT_FIELDS}
    name = " ".join((fields["first_name"], fields["last_name"])).strip()
    if not fields["first_name"] or (not fields["last_name"] and name != (before or {}).get("name")):
        raise EmployeeSaveError("Συμπλήρωσε όνομα και επώνυμο.")
    for field, options in (("position", _POSITIONS), ("status", _STATUSES)):
        if fields[field] not in options and (before is None or fields[field] != str(before.get(field) or "").strip()):
            raise EmployeeSaveError("Έλεγξε τη θέση και την κατάσταση του υπαλλήλου.")
    fields.pop("first_name")
    fields.pop("last_name")
    return dict(fields, name=name, is_external_crew=draft["is_external_crew"])


def _check_duplicates(client, employee_id, values):
    name = values["name"].casefold()
    number = values["id_number"].casefold()
    offset = 0
    page_size = 1000
    while True:
        rows = (client.table("employees").select("id,name,id_number").order("id")
                .range(offset, offset + page_size - 1).execute().data)
        for row in rows:
            if str(row["id"]) == employee_id:
                continue
            if str(row.get("name") or "").strip().casefold() == name:
                raise EmployeeSaveError("Υπάρχει ήδη υπάλληλος με αυτό το ονοματεπώνυμο.")
            if number and str(row.get("id_number") or "").strip().casefold() == number:
                raise EmployeeSaveError("Ο αριθμός ταυτότητας ανήκει ήδη σε άλλον υπάλληλο.")
        if len(rows) < page_size:
            return
        offset += page_size


def _matches(row, values):
    return row is not None and all(row.get(key) == value for key, value in values.items())


def save_employee(client, request):
    """Confirm a single write before updating local views or undo history."""
    if client is None:
        raise EmployeeSaveError("Η βάση δεν είναι διαθέσιμη. Τα στοιχεία σου παραμένουν στη φόρμα.")
    operation = request.get("operation")
    employee_id = request.get("employee_id")
    if operation not in ("add", "edit", *_STATUS_CHANGES) or not isinstance(employee_id, str) or not employee_id:
        raise EmployeeSaveError("Έλεγξε την επιλογή υπαλλήλου.")
    if operation in _STATUS_CHANGES and request.get("confirmed") is not True:
        raise EmployeeSaveError("Επιβεβαίωσε την αλλαγή κατάστασης.")
    if operation == "add":
        try:
            employee_id = str(UUID(employee_id))
        except ValueError as exc:
            raise EmployeeSaveError("Άνοιξε ξανά τη φόρμα προσθήκης.") from exc

    before = _find_employee(client, employee_id)
    if operation != "add" and before is None:
        raise EmployeeSaveError("Ο υπάλληλος δεν είναι πλέον διαθέσιμος.")
    if operation in _STATUS_CHANGES:
        # Never rewrite contact details or delete the employee and linked history.
        values = {"status": _STATUS_CHANGES[operation]}
    else:
        values = _values(request, before)
    expected = dict(values, id=employee_id)
    if _matches(before, expected):
        return before, before
    if operation != "add" and request.get("version") != _version(before):
        raise EmployeeSaveError("Τα στοιχεία έχουν αλλάξει. Άνοιξε ξανά την καρτέλα του υπαλλήλου.")
    if operation == "add" and before is not None:
        raise EmployeeSaveError("Η αρχική προσθήκη έχει ήδη αποθηκευτεί. Επίλεξε τον υπάλληλο για επεξεργασία.")

    if operation not in _STATUS_CHANGES:
        _check_duplicates(client, employee_id, values)
    if before is None:
        query = client.table("employees").insert(dict(values, id=employee_id))
    else:
        query = client.table("employees").update(values).eq("id", employee_id)
        for field in (*_FIELDS, "updated_at"):
            if field in before:
                value = before[field]
                query = query.is_(field, "null") if value is None else query.eq(field, value)
    try:
        rows = query.execute().data
        saved = next(iter(rows or ()), None)
    except Exception:
        saved = None
    if not _matches(saved, expected):
        saved = _find_employee(client, employee_id)
    if not _matches(saved, expected):
        message = ("Τα στοιχεία έχουν αλλάξει. Άνοιξε ξανά την καρτέλα του υπαλλήλου."
                   if before is not None and saved != before
                   else "Η αποθήκευση δεν επιβεβαιώθηκε. Δοκίμασε ξανά.")
        raise EmployeeSaveError(message)
    return saved, before


def _on_save():
    import streamlit as st
    import utils

    state = st.session_state
    if not state.get("authenticated") or not state.get("current_user"):
        return
    request = state.get(_COMPONENT_KEY, {}).get("save")
    if not isinstance(request, dict) or not isinstance(request.get("request_id"), str):
        return
    request_id = request["request_id"]
    if request_id == state.get("employee_directory_last_request"):
        return
    state.employee_directory_last_request = request_id
    operation = request.get("operation")
    response = {"request_id": request_id, "query": request.get("query", ""),
                "operation": operation, "inactive": request.get("inactive") is True}

    try:
        saved, before = save_employee(utils.supabase, request)
    except EmployeeSaveError as exc:
        response.update(error=str(exc), draft=request)
    except Exception:
        response.update(error="Η αποθήκευση δεν επιβεβαιώθηκε. Δοκίμασε ξανά.", draft=request)
    else:
        employee_id = str(saved["id"])
        state.employees = [row for row in state.get("employees", []) if str(row.get("id")) != employee_id] + [saved]
        if before != saved:
            action = ({"type": "insert", "table": "employees", "records": [saved]} if before is None else
                      {"type": "update", "table": "employees", "old_records": [before], "new_records": [saved]})
            utils.add_transaction([action])
            utils.touch_app_sync_state()
            action_name = {"deactivate": "ΑΠΕΝΕΡΓΟΠΟΙΗΣΗ", "reactivate": "ΕΠΑΝΕΝΕΡΓΟΠΟΙΗΣΗ"}
            utils.log_activity(action_name.get(operation, "ΠΡΟΣΘΗΚΗ" if before is None else "ΕΝΗΜΕΡΩΣΗ"),
                               "employees", saved["name"])
        if saved.get("status") == "Ανενεργός":
            state.pop("rf_result", None)
        utils.mark_data_changed()
        utils.rebuild_schedule_indexes()
        state.skip_remote_sync_once = True
        if operation == "deactivate":
            message = f"{saved['name']} · Αφαιρέθηκε από τους ενεργούς. Το ιστορικό διατηρήθηκε."
        elif operation == "reactivate":
            message = f"{saved['name']} · Επανήλθε στο ευρετήριο και στις διαθέσιμες επιλογές."
        else:
            message = "Τα στοιχεία αποθηκεύτηκαν."
        response.update(employee_id=employee_id, message=message)
    state[_RESPONSE_KEY] = response


def _component():
    source = Path(__file__)
    files = tuple(source.with_suffix(ext) for ext in (".html", ".css", ".js"))
    return _register(files, tuple(f.stat().st_mtime_ns for f in files))


@lru_cache(maxsize=1)
def _register(files, stamps):
    import streamlit as st

    html, css, js = (file.read_text(encoding="utf-8") for file in files)
    version = hashlib.sha256("\0".join((html, css, js)).encode()).hexdigest()[:16]
    return st.components.v2.component(
        f"staff_employee_directory_{version}", html=html, css=css, js=js,
    )


def render(employees):
    import streamlit as st

    _component()(
        key=_COMPONENT_KEY,
        data={
            "employees": directory_rows(employees),
            "positions": _POSITIONS,
            "statuses": _STATUSES,
            "response": st.session_state.pop(_RESPONSE_KEY, None),
        },
        on_save_change=_on_save,
    )
