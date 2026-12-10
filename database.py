from concurrent.futures import ThreadPoolExecutor

import streamlit as st
from datetime import datetime, date, timedelta
import uuid
import scheduling
import config
import utils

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

def get_db_current_time():
    """
    Ανακτά την ακριβή τρέχουσα ώρα του εξυπηρετητή (Supabase server time) 
    χρησιμοποιώντας τη συνάρτηση RPC 'get_server_time' που δημιουργήσαμε στην PostgreSQL.
    """
    if not supabase:
        return datetime.utcnow().isoformat()
    try:
        res = supabase.rpc("get_server_time").execute()
        if isinstance(res.data, str) and res.data:
            return res.data
    except Exception as e:
        print(f"Error getting server time: {e}")
    return datetime.utcnow().isoformat()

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

def sync_data_incremental(*, silent=False):
    """
    Ο έξυπνος μηχανισμός Delta Updates.
    Φέρνει τις πρόσφατες αλλαγές μετά τον τελευταίο συγχρονισμό, με μικρή
    επικάλυψη για εγγραφές που ολοκλήρωσαν την αποθήκευση μετά την ανάγνωση.
    """
    # Ενεργοποίηση της "αόρατης" λειτουργίας για το Auto-Polling
    if not silent:
        inject_silent_refresh_css()

    if not supabase:
        return

    last_sync = st.session_state.get("last_sync_time", None)
    current_db_time = get_db_current_time()

    # --- FULL FETCH (Εκτελείται ΜΟΝΟ κατά την πρώτη είσοδο στην εφαρμογή) ---
    if not last_sync:
        with st.spinner("Φόρτωση δεδομένων..."):
            st.session_state.employees = utils.fetch_paginated("employees")
            st.session_state.projects = utils.fetch_paginated("projects")
            
            # ΔΙΟΡΘΩΣΗ: Πλέον χρησιμοποιούμε τον έξυπνο μεταφραστή για να μη «σκάει» με παλιές ημερομηνίες
            assigns = utils.fetch_paginated("assignments")
            for a in assigns:
                d = utils.safe_date_parse(a.get('date'))
                if d: a['date'] = d
            st.session_state.assignments = assigns
            
            leaves = utils.fetch_paginated("leaves")
            for l in leaves:
                sd = utils.safe_date_parse(l.get('startDate'))
                if sd: l['startDate'] = sd
                ed = utils.safe_date_parse(l.get('endDate'))
                if ed: l['endDate'] = ed
            st.session_state.leaves = leaves
            
            patterns = utils.fetch_paginated("recurring_patterns")
            for p in patterns:
                sd = utils.safe_date_parse(p.get('startDate'))
                if sd: p['startDate'] = sd
            st.session_state.recurring_patterns = patterns
            
            try:
                st.session_state.evaluations = utils.fetch_paginated("evaluations")
            except Exception:
                st.session_state.evaluations = []
                
            st.session_state.last_sync_time = current_db_time
            utils.mark_data_changed()
            return

    # --- INCREMENTAL SYNC (Delta Updates) ---
    try:
        # A row's updated_at can precede its transaction's commit. Re-read a
        # small window so overlapping saves do not leave a session behind.
        lower_bound = (datetime.fromisoformat(last_sync) - SYNC_OVERLAP).isoformat()
        tables_to_sync = ("employees", "projects", "assignments", "leaves", "recurring_patterns", "evaluations")
        requests = [("deleted_records", "table_name, record_id, deleted_at", "deleted_at")]
        requests.extend((table, "*", "updated_at") for table in tables_to_sync)

        def fetch_delta(request):
            table, columns, timestamp = request
            records = []
            while True:
                start = len(records)
                page = (
                    supabase.table(table).select(columns).gte(timestamp, lower_bound)
                    .order(timestamp).order("id").range(start, start + SYNC_PAGE_SIZE - 1).execute().data or []
                )
                records.extend(page)
                if len(page) < SYNC_PAGE_SIZE:
                    return records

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

            date_fields = {
                "assignments": ("date",),
                "leaves": ("startDate", "endDate"),
                "recurring_patterns": ("startDate",),
            }.get(table, ())
            for row in delta_records:
                for field in date_fields:
                    parsed = utils.safe_date_parse(row.get(field))
                    if parsed:
                        row[field] = parsed

            local_rows = st.session_state.get(table, [])
            updated = apply_delta_updates(table, local_rows, delta_records, deleted_rows.keys())
            if updated != local_rows:
                pending[table] = updated

        for table, rows in pending.items():
            st.session_state[table] = rows
        if pending:
            utils.mark_data_changed()

        st.session_state.last_sync_time = current_db_time

    except Exception as e:
        print(f"Incremental Sync Error: {e}")
        pass

