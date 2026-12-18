from assignment_policy import recurring_assignment
from assignment_store import (load_recurring_context, recurring_frontier, recurring_slot_id,
                              save_recurring_extension)
import ast
from datetime import date, timedelta

import streamlit as st

import config
import periodic_visits
from recurring_schedule import DAY_NAMES, recurring_dates


def auto_extend_recurring_patterns():
    """
    Αυτόματη επέκταση επαναλαμβανόμενων εργασιών.

    Οι νέες βάρδιες ελέγχονται με τους κοινούς κανόνες διαθεσιμότητας.
    """
    import utils

    if not st.session_state.get('recurring_patterns'):
        return

    max_dates = {}
    for a in st.session_state.get('assignments', []):
        if not isinstance(a, dict):
            continue

        rid = a.get('recurring_id')
        if rid:
            d = utils.safe_date_parse(a.get('date'))
            if d:
                if rid not in max_dates or d > max_dates[rid]:
                    max_dates[rid] = d

    today = date.today()

    for pat in st.session_state.get('recurring_patterns', []):
        if not isinstance(pat, dict) or periodic_visits.is_target(pat):
            continue

        rid = pat.get('id')
        if not rid:
            continue

        anchor = utils.safe_date_parse(pat.get('startDate')) if pat.get('startDate') else None
        anchor = anchor or max_dates.get(rid) or today
        latest_date = max_dates.get(rid, anchor - timedelta(days=1))

        if (latest_date - today).days <= 30:
            # The session may not yet see another user's extension, pattern edit
            # or cancellation. Check what is actually persisted before generating.
            try:
                current_pattern, remote_latest = recurring_frontier(utils.supabase, rid)
                if current_pattern is None or periodic_visits.is_target(current_pattern):
                    continue
                pat = current_pattern
                remote_day = utils.safe_date_parse(remote_latest) if remote_latest else None
                if remote_latest and remote_day is None:
                    raise ValueError("Invalid recurring frontier")
                anchor = utils.safe_date_parse(pat.get('startDate')) or remote_day or today
                latest_date = remote_day or anchor - timedelta(days=1)
            except Exception:
                st.warning("Δεν έγινε αυτόματη επέκταση: αδυναμία ελέγχου της σειράς στη βάση.")
                return
            if (latest_date - today).days > 30:
                continue
            start_ext_date = latest_date + timedelta(days=1)
            target_end_date = today + timedelta(days=365)
            end_ext_date = max(start_ext_date + timedelta(days=30), target_end_date)

            if start_ext_date > end_ext_date:
                continue

            r_type = pat.get('type')

            r_emps_raw = pat.get('employeeIds', [])
            if isinstance(r_emps_raw, str):
                try:
                    r_emps = ast.literal_eval(r_emps_raw)
                except Exception:
                    r_emps = []
            else:
                r_emps = r_emps_raw

            r_proj = pat.get('projectId')
            r_color = pat.get('colorName')
            c_hex = config.BASIC_COLORS.get(r_color, "#999999")
            r_notes = pat.get('notes', "")
            str_arrival = pat.get('arrivalTime', "")
            str_start = str(pat.get('startTime'))[:5] if pat.get('startTime') else "09:00"
            str_end = str(pat.get('endTime'))[:5] if pat.get('endTime') else "17:00"

            weekdays_raw = pat.get('weekdays', [])
            if isinstance(weekdays_raw, str):
                try:
                    selected_weekdays = ast.literal_eval(weekdays_raw)
                except Exception:
                    selected_weekdays = []
            else:
                selected_weekdays = weekdays_raw

            dates_to_assign = recurring_dates(
                r_type, anchor, start_ext_date, end_ext_date, selected_weekdays,
            )

            if not dates_to_assign:
                continue
            try:
                recurring_context = load_recurring_context(
                    utils.supabase, r_emps, min(dates_to_assign), max(dates_to_assign),
                )
            except Exception as exc:
                st.warning(f"Δεν έγινε αυτόματη επέκταση: αδυναμία ελέγχου διαθεσιμότητας ({exc}).")
                return

            new_assignments_batch = []
            for d in dates_to_assign:
                if r_type == "Επιλεγμένες Μέρες Εβδομάδας":
                    d_name = DAY_NAMES[d.weekday()]
                    emps_to_process = r_emps.get(d_name, []) if isinstance(r_emps, dict) else r_emps
                else:
                    emps_to_process = r_emps

                emps_to_process = emps_to_process if emps_to_process else [""]

                for slot, eid in enumerate(emps_to_process):
                    final_eid = eid
                    final_start = str_start
                    final_end = str_end
                    combined_notes = r_notes

                    new_assign = {
                        'id': recurring_slot_id(rid, d, slot),
                        'recurring_id': rid,
                        'employeeId': final_eid,
                        'projectId': r_proj,
                        'date': d,
                        'arrivalTime': str_arrival,
                        'startTime': final_start,
                        'endTime': final_end,
                        'colorName': r_color,
                        'colorHex': c_hex,
                        'notes': combined_notes,
                        'is_cancelled': False,
                        'cancel_reason': "",
                        'is_general': False,
                    }

                    new_assign, _ = recurring_assignment(new_assign, recurring_context, new_assignments_batch)
                    new_assignments_batch.append(new_assign)

            if not new_assignments_batch:
                continue
            try:
                saved = save_recurring_extension(utils.supabase, pat, remote_day, new_assignments_batch, recurring_context)
            except Exception:
                # A concurrent extension can legitimately win. Never append
                # speculative rows or retry the mutation after a lost response.
                st.session_state.last_sync_time = None
                try:
                    current_pattern, current_latest = recurring_frontier(utils.supabase, rid)
                    actual_day = utils.safe_date_parse(current_latest) if current_latest else None
                    if current_pattern is None or (actual_day and actual_day >= max(dates_to_assign)):
                        # Another session completed the extension; the next read
                        # will reconcile the local view, with no warning or retry.
                        return
                except Exception:
                    pass
                st.warning("Η αυτόματη επέκταση δεν επιβεβαιώθηκε. Θα ελεγχθεί ξανά από τη βάση.")
                return
            normalized = [{**row, 'date': utils.safe_date_parse(row.get('date'))} for row in saved]
            saved_ids = {str(row['id']) for row in normalized}
            st.session_state.assignments = [
                row for row in st.session_state.get('assignments', []) if str(row.get('id')) not in saved_ids
            ] + normalized
            # Rebuild derived indexes by the same confirmed-write mechanism
            # used for Gantt edits. The next series reads a fresh context.
            utils.rebuild_schedule_indexes()
            utils.mark_data_changed()
            utils.touch_app_sync_state()
            utils.log_activity("ΠΡΟΣΘΗΚΗ", "assignments", utils.format_log_details("assignments", normalized))
