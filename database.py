from concurrent.futures import ThreadPoolExecutor

import streamlit as st
from datetime import datetime, date, timedelta, timezone
import uuid
import scheduling
import config
import utils
from sync_pagination import read_id_pages

# Αναφορά στον έτοιμο Supabase Client από το utils
supabase = utils.supabase
_sync_reads = ThreadPoolExecutor(max_workers=7, thread_name_prefix="schedule-sync")
SYNC_OVERLAP = timedelta(minutes=1)
SYNC_PAGE_SIZE = 500

def inject_silent_refresh_css():
    """
    Εισάγει CSS κανόνες που απενεργοποιούν εντελώς τα προεπιλεγμένα 
    οπτικά εφέ φόρτωσης του Streamlit (το γκριζάρισμα και το Running...).
    Έτσι, το Auto-Polling λειτουργεί 100% αόρατα στο παρασκήνιο!
    """
    st.html(
        """
        <style>
        /* Εξαφανίζει το εικονίδιο 'Running...' πάνω δεξιά */
        [data-testid="stStatusWidget"] {
            visibility: hidden !important;
            display: none !important;
        }
        /* Αποτρέπει το γκριζάρισμα/ημιδιαφάνεια της οθόνης κατά το polling */
        [data-testid="stAppViewBlockContainer"] {
            opacity: 1 !important;
            transition: none !important;
        }
        .stApp {
            opacity: 1 !important;
        }
        /* Κρύβει τη λεπτή γραμμή φόρτωσης (loading progress bar) στην κορυφή */
        .stApp [data-testid="stDecoration"] {
            display: none !important;
        }
        </style>
        """,
    )

def to_timestamp(iso_str):
    """
    Βοηθητική συνάρτηση που μετατρέπει ασφαλώς τα ISO strings της βάσης 
    σε αριθμούς (timestamps) για να κάνουμε ακριβή σύγκριση.
    """
    if not iso_str: 
        return 0.0
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0

def _confirmed_timestamp(value):
    """Only trust a timezone-bearing timestamp returned by the database."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def get_db_current_time():
    """Use the database clock, never a local fallback as a sync cursor."""
    if not supabase:
        return None
    try:
        stamp = _confirmed_timestamp(supabase.rpc("get_server_time").execute().data)
        if stamp is not None:
            return stamp.isoformat()
        print("Error getting server time: invalid database timestamp")
    except Exception as exc:
        print(f"Error getting server time: {type(exc).__name__}")
    return None


def apply_delta_updates(table_name, local_list, delta_records, deleted_ids):
    """
    Pure Logic: Εφαρμόζει τις μερικές αλλαγές (εισαγωγές, ενημερώσεις, διαγραφές)
    στην τοπική λίστα που βρίσκεται αποθηκευμένη στο Session State του χρήστη.
    """
    # 1. Αφαίρεση των εγγραφών που έχουν διαγραφεί από άλλον χρήστη
    if deleted_ids:
        local_list = [r for r in local_list if str(r.get('id')) not in deleted_ids]
    
    # 2. Αντικατάσταση των παλιών εγγραφών με τις νέες/ενημερωμένες
    updated_ids = {str(r['id']) for r in delta_records}
    local_list = [r for r in local_list if str(r.get('id')) not in updated_ids]
    local_list.extend(delta_records)
    
    return local_list

def track_deletion(table_name, record_id):
    """
    Καταγράφει τη διαγραφή μιας εγγραφής στον πίνακα 'deleted_records' της Supabase.
    ΣΗΜΑΝΤΙΚΟ: ΔΕΝ στέλνουμε τοπική ώρα (Python). Αφήνουμε τη Supabase να προσθέσει
    ΑΥΤΟΜΑΤΑ τη δική της ακριβή ώρα της βάσης για να μην έχουμε Clock Skew!
    """
    if not supabase:
        return
    deletion_log = {
        "table_name": table_name,
        "record_id": str(record_id)
    }
    try:
        supabase.table("deleted_records").insert(deletion_log).execute()
    except Exception as e:
        print(f"Error logging deletion: {e}")

TABLES_TO_SYNC = ("employees", "projects", "assignments", "leaves", "recurring_patterns", "evaluations")
DATE_FIELDS = {
    "assignments": ("date",),
    "leaves": ("startDate", "endDate"),
    "recurring_patterns": ("startDate",),
}


def _normalize_rows(table, rows):
    for row in rows:
        for field in DATE_FIELDS.get(table, ()):
            parsed = utils.safe_date_parse(row.get(field))
            if parsed:
                row[field] = parsed
    return rows


def sync_data_incremental(*, silent=False, force_full=False, lookback=None):
    """Publish a complete snapshot and advance the cursor only on success.

    A failed read or unconfirmed clock leaves the previous session intact.
    Manual lookback is an input to the read, not a mutation of its saved cursor.
    """
    if not silent:
        inject_silent_refresh_css()

    if not supabase:
        return False

    last_sync = _confirmed_timestamp(st.session_state.get("last_sync_time"))
    current_db_time = get_db_current_time()
    confirmed_time = _confirmed_timestamp(current_db_time)
    if confirmed_time is None:
        return False

    full = force_full or last_sync is None or last_sync > confirmed_time
    try:
        # A previous release could store an unconfirmed local time. Rebuild if
        # the cursor is invalid or ahead of the actual database clock.
        if full:
            with st.spinner("Φόρτωση δεδομένων..."):
                # Share the bounded delta pool. Pages within a table remain sequential.
                def fetch_table(table):
                    return _normalize_rows(table, utils.fetch_paginated(table, strict=True))

                pending = dict(zip(TABLES_TO_SYNC, _sync_reads.map(fetch_table, TABLES_TO_SYNC)))
                # No table is published until every page of every table succeeded.
                for table, rows in pending.items():
                    st.session_state[table] = rows
                st.session_state.last_sync_time = current_db_time
                utils.mark_data_changed()
            return True

        # A row's updated_at can precede its transaction's commit. Re-read a
        # small window so overlapping saves do not leave a session behind.
        lower_bound = last_sync - SYNC_OVERLAP
        if lookback is not None:
            lower_bound = min(lower_bound, confirmed_time - lookback)
        lower_bound = lower_bound.isoformat()
        tables_to_sync = TABLES_TO_SYNC
        requests = [("deleted_records", "id, table_name, record_id, deleted_at", "deleted_at")]
        requests.extend((table, "*", "updated_at") for table in tables_to_sync)

        def fetch_delta(request):
            table, columns, timestamp = request
            # A concurrent deletion (or a row changing its update timestamp)
            # must not shift later rows out of the next page. Keep the time
            # overlap, but page by the immutable primary key instead.
            return read_id_pages(
                lambda: supabase.table(table).select(columns).gte(timestamp, lower_bound),
                SYNC_PAGE_SIZE,
            )

        # Deletions and updates share the same cursor and can be fetched together.
        # Only the script thread applies the results, after all reads succeed.
        deltas = _sync_reads.map(fetch_delta, requests)
        deleted_by_table = {}
        for deletion in next(deltas):
            deleted_at = to_timestamp(deletion.get("deleted_at"))
            by_id = deleted_by_table.setdefault(deletion["table_name"], {})
            row_id = str(deletion["record_id"])
            by_id[row_id] = max(deleted_at, by_id.get(row_id, 0))

        pending = {}
        for table, delta_records in zip(tables_to_sync, deltas):
            deleted_rows = deleted_by_table.get(table, {})
            if not delta_records and not deleted_rows:
                continue

            if deleted_rows:
                # A concurrent read can return the row just before it was deleted.
                # A newer row with the same ID is valid, for example after Undo.
                delta_records = [
                    row for row in delta_records
                    if deleted_rows.get(str(row["id"]), 0) <= 0
                    or to_timestamp(row.get("updated_at")) > deleted_rows[str(row["id"])]
                ]

            _normalize_rows(table, delta_records)

            local_rows = st.session_state.get(table, [])
            updated = apply_delta_updates(table, local_rows, delta_records, deleted_rows.keys())
            if updated != local_rows:
                pending[table] = updated

        for table, rows in pending.items():
            st.session_state[table] = rows
        if pending:
            utils.mark_data_changed()

        st.session_state.last_sync_time = current_db_time
        return True

    except Exception as exc:
        # Do not log request content, employee data or credentials.
        kind = "Full Sync Error" if full else "Incremental Sync Error"
        print(f"{kind}: {type(exc).__name__}")
        return False

