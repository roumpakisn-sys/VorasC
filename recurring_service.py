from assignment_policy import recurring_assignment
from assignment_store import load_recurring_context
import ast
import uuid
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

    new_assignments_batch = []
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
                r_type, anchor, start_ext_date, end_ext_date, selected_weekdays, str_start, str_end,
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

            for d in dates_to_assign:
                if r_type == "Επιλεγμένες Μέρες Εβδομάδας":
                    d_name = DAY_NAMES[d.weekday()]
                    emps_to_process = r_emps.get(d_name, []) if isinstance(r_emps, dict) else r_emps
                else:
                    emps_to_process = r_emps

                emps_to_process = emps_to_process if emps_to_process else [""]

                for eid in emps_to_process:
                    final_eid = eid
                    final_start = str_start
                    final_end = str_end
                    combined_notes = r_notes

                    new_assign = {
                        'id': str(uuid.uuid4()),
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

    if new_assignments_batch:
        # Confirm persistence before extending session state. No optimistic background writes.
        if not utils.db_insert('assignments', new_assignments_batch, track=False):
            st.session_state.last_sync_time = None
            return
        st.session_state.assignments.extend(new_assignments_batch)
        for row in new_assignments_batch:
            st.session_state.setdefault('assignments_by_date', {}).setdefault(row['date'], []).append(row)
        utils.mark_data_changed()
