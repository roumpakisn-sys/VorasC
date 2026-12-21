import streamlit as st
import pandas as pd
from datetime import datetime, date, timedelta
import uuid
import calendar
import textwrap
import threading
import re
import ast
import time
import config
import scheduling

try:
    from supabase import create_client
    SUPABASE_INSTALLED = True
except ImportError:
    SUPABASE_INSTALLED = False

# --- SETUP SUPABASE ---
try:
    HAS_SECRETS = (
        "SUPABASE_URL" in st.secrets
        and (
            "SUPABASE_SERVICE_ROLE_KEY" in st.secrets
            or "SUPABASE_KEY" in st.secrets
        )
    )
except Exception:
    HAS_SECRETS = False

@st.cache_resource
def init_supabase():
    """
    Server-side Supabase client.

    Προτιμά το SUPABASE_SERVICE_ROLE_KEY για το Streamlit backend,
    ώστε η εφαρμογή να συνεχίσει να δουλεύει σωστά ακόμη και όταν
    ενεργοποιήσουμε RLS στους πίνακες.

    Το SUPABASE_SERVICE_ROLE_KEY δεν πρέπει ποτέ να μπαίνει σε JavaScript,
    HTML ή αρχείο GitHub. Μόνο στα Streamlit Secrets.
    """
    if not SUPABASE_INSTALLED or not HAS_SECRETS:
        return None

    try:
        supabase_url = st.secrets["SUPABASE_URL"]
        supabase_backend_key = st.secrets.get("SUPABASE_SERVICE_ROLE_KEY") or st.secrets.get("SUPABASE_KEY")
        return create_client(supabase_url, supabase_backend_key)
    except Exception:
        return None

supabase = init_supabase()

# --- ΣΥΣΤΗΜΑ UNDO/REDO ---
def init_undo_stack():
    if "undo_stack" not in st.session_state:
        st.session_state.undo_stack = []
    if "redo_stack" not in st.session_state:
        st.session_state.redo_stack = []

def add_transaction(actions):
    init_undo_stack()
    st.session_state.undo_stack.append(actions)
    st.session_state.redo_stack.clear()
    if len(st.session_state.undo_stack) > 30:
        st.session_state.undo_stack.pop(0)

# --- ΒΑΣΗ ΔΕΔΟΜΕΝΩΝ - HELPERS ---
def mark_data_changed():
    st.session_state.local_gantt_version = st.session_state.get('local_gantt_version', 0) + 1
    st.session_state.data_dirty = True

def touch_app_sync_state():
    """
    Ενημερώνει τον μικρό πίνακα app_sync_state μέσω Supabase RPC,
    ώστε τα άλλα ανοιχτά sessions να καταλάβουν ότι υπάρχει πραγματική αλλαγή.

    Χρησιμοποιεί τη function public.touch_app_sync_state_public().
    Είναι σιωπηλό: αν αποτύχει, δεν πρέπει να χαλάσει η βασική αποθήκευση.
    """
    if not supabase:
        return

    try:
        supabase.rpc("touch_app_sync_state_public").execute()
    except Exception as e:
        print(f"App sync state touch failed: {e}")

def fetch_paginated(table, *, strict=False):
    """Strict snapshot callers must never receive a silently truncated list."""
    if not supabase:
        if strict:
            raise RuntimeError("Database client unavailable")
        return []
    if strict:
        from sync_pagination import read_id_pages
        return read_id_pages(lambda: supabase.table(table).select("*"), 1000)
    all_rows = []
    offset = 0
    limit = 1000
    while True:
        try:
            query = supabase.table(table).select("*")
            data = query.range(offset, offset + limit - 1).execute().data
            if data:
                all_rows.extend(data)
            if not data or len(data) < limit:
                break
            offset += limit
        except Exception:
            break
    return all_rows

def serialize_dates(data):
    if isinstance(data, list):
        return [serialize_dates(item) for item in data]
    elif isinstance(data, dict):
        return {k: (v.isoformat() if isinstance(v, (datetime, date)) else v) for k, v in data.items()}
    return data

def safe_date_parse(d_val):
    if isinstance(d_val, date) and not isinstance(d_val, datetime):
        return d_val
    if isinstance(d_val, datetime):
        return d_val.date()
    if isinstance(d_val, str):
        s = d_val.split("T")[0][:10]
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            try:
                return date.fromisoformat(s)
            except ValueError:
                pass
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                continue
    return None

def format_log_details(table_name, records):
    if not records: return "Καμία εγγραφή"
    if isinstance(records, dict): records = [records]
    if isinstance(records, str): return records
    lines = []
    for r in records:
        if not isinstance(r, dict): continue
        if table_name == 'employees':
            lines.append(f"{r.get('name', 'Άγνωστος')}")
        elif table_name == 'projects':
            lines.append(f"'{r.get('name', 'Άγνωστο Έργο')}'")
        elif table_name == 'assignments':
            emp_id = r.get('employeeId')
            emp_name = "Χαμηλό / Χωρίς Προσωπικό"
            if emp_id and 'employees' in st.session_state:
                e_info = next((e for e in st.session_state.get('employees', []) if e.get('id') == emp_id), None)
                if e_info: emp_name = e_info.get('name', emp_name)
            proj_id = r.get('projectId')
            proj_name = "Άγνωστο Έργο"
            if proj_id and 'projects' in st.session_state:
                p_info = next((p for p in st.session_state.get('projects', []) if p.get('id') == proj_id), None)
                if p_info: proj_name = p_info.get('name', proj_name)
            d = r.get('date', "")
            if isinstance(d, date): d = d.strftime('%d/%m/%Y')
            elif isinstance(d, str) and "T" in d: d = d.split("T")[0]
            lines.append(f"Βάρδια: {emp_name} στο '{proj_name}' ({d})")
        elif table_name == 'leaves':
            emp_id = r.get('employeeId')
            emp_name = next((e.get('name', 'Άγνωστος') for e in st.session_state.get('employees', []) if e.get('id') == emp_id), "Άγνωστος")
            sd = r.get('startDate', "")
            ed = r.get('endDate', "")
            if isinstance(sd, date): sd = sd.strftime('%d/%m/%Y')
            if isinstance(ed, date): ed = ed.strftime('%d/%m/%Y')
            sub_id = r.get('substituteId')
            sub_str = f" [Αντικατ: {next((e.get('name', 'Άγνωστος') for e in st.session_state.get('employees', []) if e.get('id') == sub_id), 'Άγνωστος')}]" if sub_id else ""
            lines.append(f"Άδεια: {emp_name} ({sd} - {ed}){sub_str}")
        elif table_name == 'evaluations':
            emp_id = r.get('employeeId')
            emp_name = next((e.get('name', 'Άγνωστος') for e in st.session_state.get('employees', []) if e.get('id') == emp_id), "Άγνωστος")
            lines.append(f"Αξιολόγηση: {emp_name} ({r.get('month')}/{r.get('year')})")
        elif table_name == 'recurring_patterns':
            lines.append(f"Επαναλαμβανόμενη σειρά: {r['type']}" if r.get('type') else "Στοιχεία σειράς")
        else:
            lines.append("Εγγραφή")
    if not lines: return "Λεπτομέρειες μη διαθέσιμες"
    if len(lines) > 5:
        return " | ".join(lines[:5]) + f" ...και άλλες {len(lines)-5} εγγραφές"
    return " | ".join(lines)

def parse_old_log_details(table_name, details_str):
    if table_name == 'assignments':
        from audit_display import readable_assignment_activity

        details_str = readable_assignment_activity(details_str)
    if not isinstance(details_str, str): return details_str
    if not (details_str.startswith("[{") or details_str.startswith("{")): return details_str
    try:
        clean_str = re.sub(r"datetime\.date\((\d+),\s*(\d+),\s*(\d+)\)", r" \3/\2/\1", details_str)
        parsed_data = ast.literal_eval(clean_str)
        return format_log_details(table_name, parsed_data)
    except:
        return details_str

def log_activity(action_type, table_name, details_raw, max_length=2000):
    if not supabase or table_name == 'activity_logs': return
    user = st.session_state.get("current_user", "Άγνωστος")
    try:
        from zoneinfo import ZoneInfo
        now_gr = datetime.now(ZoneInfo("Europe/Athens")).isoformat()
    except:
        now_gr = (datetime.utcnow() + timedelta(hours=3)).isoformat()

    log_entry = {
        "id": str(uuid.uuid4()),
        "timestamp": now_gr,
        "username": user,
        "action_type": action_type,
        "table_name": table_name,
        "details": str(details_raw)[:max_length]
    }
    try:
        res = supabase.table("activity_logs").insert(log_entry).execute()
        if res.data:
            st.session_state.global_db_ts = res.data[0]['timestamp']
    except Exception as e:
        print(f"Log Error: {e}")

# ==========================================
# ΕΝΣΩΜΑΤΩΣΗ ΛΟΓΙΚΗΣ ΣΥΓΧΡΟΝΙΣΜΟΥ (ΑΠΟΦΥΓΗ CIRCULAR IMPORTS)
# ==========================================

def inject_silent_refresh_css():
    st.markdown(
        """
        <style>
        /* 1. Εξαφάνιση του προεπιλεγμένου εικονιδίου 'Running...' */
        [data-testid="stStatusWidget"] { 
            visibility: hidden !important; 
            display: none !important; 
        }

        /* 2. Κλείδωμα της διαφάνειας στο 100% για να μην "θολώνει" (αφαίρεση του veil effect) */
        [data-testid="stAppViewContainer"], 
        [data-testid="stMainBlockContainer"],
        [data-testid="stAppViewBlockContainer"],
        .stApp, .stApp > div {
            opacity: 1 !important;
            filter: none !important;
            transition: none !important;
        }

        /* 3. Κρύβουμε την κόκκινη/πολύχρωμη γραμμή φόρτωσης στην κορυφή */
        [data-testid="stDecoration"] { 
            display: none !important; 
        }
        </style>
        """,
        unsafe_allow_html=True
    )

def to_timestamp(iso_str):
    if not iso_str: return 0.0
    try: return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except Exception: return 0.0

def get_db_current_time():
    # Keep one authoritative clock implementation.
    import database
    return database.get_db_current_time()

def apply_delta_updates(table_name, local_list, delta_records, deleted_ids):
    if deleted_ids:
        local_list = [r for r in local_list if str(r.get('id')) not in deleted_ids]
    updated_ids = {str(r['id']) for r in delta_records}
    local_list = [r for r in local_list if str(r.get('id')) not in updated_ids]
    local_list.extend(delta_records)
    return local_list

def track_deletion(table_name, record_id):
    if not supabase: return
    deletion_log = {"table_name": table_name, "record_id": str(record_id)}
    try: supabase.table("deleted_records").insert(deletion_log).execute()
    except Exception: pass

def sync_data_incremental():
    """
    Wrapper συγχρονισμού.

    Το επίσημο ενεργό sync βρίσκεται στο database.py.
    Κρατάμε αυτή τη συνάρτηση μόνο για συμβατότητα, ώστε αν κάποιο αρχείο
    καλέσει utils.sync_data_incremental(), να χρησιμοποιεί τον ίδιο μηχανισμό
    και να μην υπάρχουν δύο διαφορετικοί «εγκέφαλοι» συγχρονισμού.
    """
    import database
    return database.sync_data_incremental()

# ==========================================
# ΣΥΝΕΧΕΙΑ ΛΕΙΤΟΥΡΓΙΩΝ ΒΑΣΗΣ
# ==========================================

def save_assignment_batch(before, proposed, project=None, keep_worker_ids=False, *,
                          extra_validation=None, delete_bars=False, history_group=None):
    """Update session and undo history only after the atomic write is confirmed."""
    from assignment_audit import format_bar_activity
    from assignment_store import AssignmentSaveError, preserve_ids, save_changes, undo_actions
    from gantt_helpers import assignment_absence_names, record_assignment_absence
    if keep_worker_ids:
        proposed = preserve_ids(before, proposed)
        original_notes = {str(row['id']): row.get('notes') for row in before}
        for row in proposed:
            for name in sorted(assignment_absence_names(original_notes.get(str(row['id'])))):
                row['notes'] = record_assignment_absence(row.get('notes'), name)
    try:
        options = {'extra_validation': extra_validation} if extra_validation is not None else {}
        if delete_bars:
            options['delete_bars'] = True
        result = save_changes(supabase, before, proposed, project=project, **options)
    except AssignmentSaveError as exc:
        st.error(str(exc))
        st.session_state.last_sync_time = None
        return None
    saved = [{**row, 'date': safe_date_parse(row.get('date'))} for row in result['rows']]
    replaced = {str(r['id']) for r in before} | {str(r['id']) for r in saved}
    st.session_state.assignments = [r for r in st.session_state.get('assignments', [])
                                    if str(r.get('id')) not in replaced] + saved
    if project:
        st.session_state.projects.append(project)
    actions = undo_actions(before, saved)
    if project:
        actions.insert(0, {'type': 'insert', 'table': 'projects', 'records': [project]})
    if history_group is None:
        add_transaction(actions)
    else:
        history_group.extend(actions)
    mark_data_changed()
    touch_app_sync_state()
    details = format_bar_activity(
        before, saved, st.session_state.get('employees', []), st.session_state.get('projects', [])
    )
    log_activity('ΑΠΟΘΗΚΕΥΣΗ GANTT', 'assignments', details, max_length=None)
    # Rebuild derived indexes on the next rerun from confirmed rows.
    st.session_state.skip_remote_sync_once = True
    return saved


def db_insert_bulk_background(
    table, data, log_action="ΜΑΖΙΚΗ ΠΡΟΣΘΗΚΗ", log_details="", *, title, recurring_id,
):
    from background_saves import BackgroundSave, JOBS_KEY

    if not data:
        return
    client = supabase
    rows = [dict(row) for row in data]
    job = BackgroundSave(title, recurring_id, len(rows))
    st.session_state.setdefault(JOBS_KEY, {})[job.id] = job
    username = st.session_state.get("current_user", "Σύστημα (Παρασκήνιο)")

    if not client:
        job.record(unconfirmed=rows)
        job.finish()
        return

    def _thread_task():
        chunk_size = 500
        for offset in range(0, len(rows), chunk_size):
            chunk = rows[offset:offset + chunk_size]
            try:
                client.table(table).insert(serialize_dates(chunk)).execute()
            except Exception as e:
                job.record(unconfirmed=chunk)
                print(f"Bulk insert error: {e}")
            else:
                job.record(saved=len(chunk))

        # Publish the outcome before updating sync metadata and audit history.
        job.finish()
        saved = job.snapshot().saved
        if not saved:
            return

        touch_app_sync_state()
        if saved == len(rows):
            details = log_details or f"Προστέθηκαν {saved} εγγραφές"
        else:
            details = f"Αποθηκεύτηκαν {saved} από {len(rows)} βάρδιες."
        try:
            client.table("activity_logs").insert({
                "id": str(uuid.uuid4()),
                "timestamp": datetime.utcnow().isoformat() + "Z",
                "username": username,
                "action_type": log_action,
                "table_name": table,
                "details": details,
            }).execute()
        except Exception as e:
            print(f"Bulk insert audit error: {e}")

    try:
        threading.Thread(target=_thread_task, daemon=True).start()
    except RuntimeError as e:
        job.record(unconfirmed=rows)
        job.finish()
        print(f"Bulk insert could not start: {e}")


def _confirmed_ids(response, rows):
    saved = getattr(response, "data", None)
    if not isinstance(saved, list) or not rows or len(saved) != len(rows):
        return False
    expected = {str(r["id"]) for r in rows if r.get("id") is not None}
    return len(expected) == len(rows) and expected == {
        str(r["id"]) for r in saved if isinstance(r, dict) and r.get("id") is not None
    }


def _unconfirmed_write():
    # A timeout can follow a commit. Reload before the next action, never retry a write here.
    st.session_state.last_sync_time = None
    st.session_state.pop("skip_remote_sync_once", None)
    st.session_state.pop("verified_sync_snapshot_for_user", None)
    st.error("Η αλλαγή δεν επιβεβαιώθηκε από τη βάση. Κάνε ανανέωση και έλεγξε τις εγγραφές πριν ξαναδοκιμάσεις.")
    return False


def db_insert(table, data, track=True):
    if not supabase:
        return _unconfirmed_write()
    records = data if isinstance(data, list) else [data]
    try:
        payload = serialize_dates(data)
        if table in ("employees", "projects", "assignments", "leaves", "recurring_patterns", "evaluations"):
            # Undo/Redo can insert an old copy. The database must stamp it as a new change.
            for record in payload if isinstance(payload, list) else (payload,):
                record.pop("updated_at", None)
        response = supabase.table(table).insert(payload).execute()
    except Exception:
        return _unconfirmed_write()
    if not _confirmed_ids(response, records):
        return _unconfirmed_write()
    mark_data_changed()
    if track:
        add_transaction([{'type': 'insert', 'table': table, 'records': records}])
    touch_app_sync_state()
    log_activity("ΠΡΟΣΘΗΚΗ", table, format_log_details(table, data))
    return True


def db_delete(table, column, value, deleted_records=None, track=True):
    return db_delete_in(table, column, [value], deleted_records, track)


def db_delete_in(table, column, values, deleted_records=None, track=True):
    if not values:
        return True
    if not supabase:
        return _unconfirmed_write()
    expected = {str(v) for v in values}
    if column != "id" or len(expected) != len(values):
        return _unconfirmed_write()
    if deleted_records is not None and {str(r["id"]) for r in deleted_records} != expected:
        return _unconfirmed_write()

    confirmed = []
    for offset in range(0, len(values), 100):
        chunk = values[offset:offset + 100]
        try:
            query = supabase.table(table).delete()
            result = (query.eq(column, chunk[0]) if len(chunk) == 1 else query.in_(column, chunk)).execute()
        except Exception:
            break
        rows = getattr(result, "data", None)
        requested = {str(value) for value in chunk}
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and str(row.get("id")) in requested for row in rows
        ):
            break
        # A concurrent deletion can mean fewer rows. Only journal actual deletions.
        for row in rows:
            confirmed.append(row)
            track_deletion(table, row["id"])
        if not _confirmed_ids(result, [{"id": value} for value in chunk]):
            break

    if confirmed:
        mark_data_changed()
        if track:
            add_transaction([{'type': 'delete', 'table': table, 'records': confirmed}])
        touch_app_sync_state()
        action = "ΔΙΑΓΡΑΦΗ" if len(values) == 1 else "ΜΑΖΙΚΗ ΔΙΑΓΡΑΦΗ"
        log_activity(action, table, format_log_details(table, confirmed))
    if len(confirmed) != len(values) or {str(r["id"]) for r in confirmed} != expected:
        if confirmed:
            st.warning(f"Επιβεβαιώθηκε η διαγραφή {len(confirmed)} από {len(values)} εγγραφές.")
        return _unconfirmed_write()
    return True


def db_update(table, id_val, new_data, old_data=None, track=True, *, confirm=False):
    if not supabase:
        return _unconfirmed_write()
    if track and not old_data:
        table_data = st.session_state.get(table, [])
        old_data = next((r for r in table_data if r.get('id') == id_val), None)
    if table == 'assignments' and old_data and not new_data.get('employeeId'):
        pending_leave = st.session_state.get('pending_leave') or {}
        employee_id = old_data.get('employeeId')
        if employee_id and pending_leave.get('owner') == st.session_state.get('current_user') and any(
            row.get('id') == id_val and row.get('employeeId') == employee_id
            for row in st.session_state.get('leave_conflicts') or ()
        ):
            from gantt_helpers import record_assignment_absence
            new_data['notes'] = record_assignment_absence(new_data.get('notes'), get_employee_name(employee_id))
    try:
        result = supabase.table(table).update(serialize_dates(new_data)).eq('id', id_val).execute()
    except Exception:
        return _unconfirmed_write()
    if confirm and not _confirmed_ids(result, [{"id": id_val}]):
        return _unconfirmed_write()
    mark_data_changed()
    if track and old_data:
        add_transaction([{'type': 'update', 'table': table, 'old_records': [old_data], 'new_records': [new_data]}])
    touch_app_sync_state()
    log_activity("ΕΝΗΜΕΡΩΣΗ", table, format_log_details(table, new_data))
    return True


def _replay_history(source, destination, *, undo):
    if not source:
        return False
    transaction = source[-1]
    for act in (reversed(transaction) if undo else transaction):
        table = act["table"]
        if act["type"] == "update":
            for row in act["old_records" if undo else "new_records"]:
                if not db_update(table, row["id"], row, track=False, confirm=True):
                    return False
        elif act["type"] == ("insert" if undo else "delete"):
            ids = [row["id"] for row in act["records"]]
            if not db_delete_in(table, "id", ids, track=False):
                return False
        elif not db_insert(table, act["records"], track=False):
            return False
    destination.append(source.pop())
    return True


def perform_undo():
    return _replay_history(st.session_state.undo_stack, st.session_state.redo_stack, undo=True)


def perform_redo():
    return _replay_history(st.session_state.redo_stack, st.session_state.undo_stack, undo=False)


def get_employee_name(emp_id):
    if not emp_id: return "Χωρίς Προσωπικό"
    emp = st.session_state.get('emp_map', {}).get(emp_id)
    return emp.get('name', 'Άγνωστος') if emp else "Άγνωστος"

def get_project_name(proj_id):
    proj = st.session_state.get('proj_map', {}).get(proj_id)
    return proj.get('name', 'Άγνωστο Έργο') if proj else "Άγνωστο Έργο"

def get_project_info(proj_id):
    return st.session_state.get('proj_map', {}).get(proj_id)

def auto_extend_recurring_patterns():
    """
    Wrapper για την αυτόματη επέκταση επαναλαμβανόμενων εργασιών.

    Η πραγματική υλοποίηση βρίσκεται στο recurring_service.py.
    """
    from recurring_service import auto_extend_recurring_patterns as _auto_extend_recurring_patterns
    return _auto_extend_recurring_patterns()

def cleanup_duplicates():
    """
    Παλαιό σημείο εισόδου: μόνο ανάγνωση και επισήμανση πιθανών διπλοτύπων.

    Η πραγματική υλοποίηση βρίσκεται στο maintenance.py.
    """
    from maintenance import cleanup_duplicates as _cleanup_duplicates
    return _cleanup_duplicates()


def cleanup_projects():
    """
    Παλαιό σημείο εισόδου: μόνο ανάγνωση και επισήμανση ομώνυμων έργων.

    Η πραγματική υλοποίηση βρίσκεται στο maintenance.py.
    """
    from maintenance import cleanup_projects as _cleanup_projects
    return _cleanup_projects()

def init_data_and_sync():
    from background_saves import JOBS_KEY

    init_undo_stack()

    if supabase and (jobs := st.session_state.get(JOBS_KEY)):
        unconfirmed_ids = {
            row["id"]
            for job in jobs.values()
            for row in job.snapshot().unconfirmed
        }
        if unconfirmed_ids:
            assignments = st.session_state.get("assignments", [])
            # Remove optimistic rows rejected by the writer. Keep rows already read from the database.
            remaining = [
                row for row in assignments
                if not isinstance(row, dict) or row.get("updated_at") or row.get("id") not in unconfirmed_ids
            ]
            if len(remaining) != len(assignments):
                st.session_state.assignments = remaining
                mark_data_changed()

    # Verify a complete snapshot for each signed-in user, including sessions
    # already open when this release replaces the old best-effort full fetch.
    current_user = st.session_state.get("current_user")
    needs_full = bool(supabase and current_user and
                      st.session_state.get("verified_sync_snapshot_for_user") != current_user)
    skip_remote_sync = bool(st.session_state.pop("skip_remote_sync_once", False))
    sync_failed = False
    if needs_full or not skip_remote_sync:
        try:
            import database
            if needs_full:
                synced = database.sync_data_incremental(force_full=True)
                if synced:
                    st.session_state.verified_sync_snapshot_for_user = current_user
                    st.session_state.full_sync_done_for_user = current_user
            else:
                synced = database.sync_data_incremental()
            sync_failed = synced is False
        except Exception as exc:
            print(f"Αποτροπή κρασαρίσματος από το Database Sync: {type(exc).__name__}")
            sync_failed = True

    if supabase and sync_failed:
        if needs_full:
            # Never operate on a partial initial load or another user's snapshot.
            st.error("Δεν ολοκληρώθηκε η φόρτωση του προγράμματος. Δοκιμάστε ξανά.")
            if st.button("Επανάληψη φόρτωσης", key="retry_full_schedule_sync"):
                st.rerun()
            st.stop()
        st.warning("Η σύνδεση διακόπηκε προσωρινά. Εμφανίζεται το τελευταίο διαθέσιμο πρόγραμμα.")

    if 'view_week_date' not in st.session_state:
        st.session_state.view_week_date = date.today()

    indexes_ready = all(
        key in st.session_state for key in ("emp_map", "proj_map", "assignments_by_date", "leaves_by_emp")
    )
    if not indexes_ready or st.session_state.get("data_dirty", True):
        valid_assignments = []
        for a in st.session_state.get('assignments', []):
            if isinstance(a, dict):
                parsed_d = safe_date_parse(a.get('date'))
                if parsed_d:
                    a['date'] = parsed_d
                    valid_assignments.append(a)
        st.session_state.assignments = valid_assignments

        valid_leaves = []
        for l in st.session_state.get('leaves', []):
            if isinstance(l, dict):
                sd = safe_date_parse(l.get('startDate'))
                ed = safe_date_parse(l.get('endDate'))
                if sd: l['startDate'] = sd
                if ed: l['endDate'] = ed
                valid_leaves.append(l)
        st.session_state.leaves = valid_leaves

        # Navigation/sync must not delete assignments or merge project IDs.
        # Management can review possible duplicates without changing the snapshot.
        rebuild_schedule_indexes()
        st.session_state.data_dirty = sync_failed

    if not sync_failed and ("last_auto_extend_check" not in st.session_state or
                            time.time() - st.session_state.last_auto_extend_check > 3600):
        auto_extend_recurring_patterns()
        st.session_state.last_auto_extend_check = time.time()

def rebuild_schedule_indexes():
    st.session_state.emp_map = {e['id']: e for e in st.session_state.get('employees', []) if isinstance(e, dict) and 'id' in e}
    st.session_state.proj_map = {p['id']: p for p in st.session_state.get('projects', []) if isinstance(p, dict) and 'id' in p}

    assign_date_map = {}
    for a in st.session_state.get('assignments', []):
        d = a.get('date')
        if d:
            if d not in assign_date_map: assign_date_map[d] = []
            assign_date_map[d].append(a)
    st.session_state.assignments_by_date = assign_date_map

    leaves_by_emp = {}
    for l in st.session_state.get('leaves', []):
        eid = l.get('employeeId')
        if eid:
            if eid not in leaves_by_emp: leaves_by_emp[eid] = []
            leaves_by_emp[eid].append(l)
    st.session_state.leaves_by_emp = leaves_by_emp


def setup_shared_ui(show_menu=False, menu_options=None):
    """
    Wrapper για το κοινό sidebar/shared UI.

    Η πραγματική υλοποίηση βρίσκεται στο ui_shell.py.
    Κρατάμε αυτή τη συνάρτηση για συμβατότητα, ώστε όλα τα υπάρχοντα pages
    που καλούν utils.setup_shared_ui() να συνεχίσουν να δουλεύουν χωρίς αλλαγή.
    """
    from ui_shell import setup_shared_ui as _setup_shared_ui
    return _setup_shared_ui(show_menu=show_menu, menu_options=menu_options)

