from collections import Counter, defaultdict
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import stadium_tracking
import truework_report as report
import utils
from gantt_helpers import get_local_today
from ui_shell import render_page_title_with_background


st.set_page_config(page_title="TRUEWORK", layout="wide")
state = st.session_state
if not state.get("authenticated"):
    st.switch_page("streamlit_app.py")
    st.stop()
if state.get("current_user") == "TAN":
    st.error("Η αναφορά είναι διαθέσιμη στους χρήστες διαχείρισης έργων.")
    st.stop()

for key in ("employees", "projects", "assignments", "leaves", "recurring_patterns", "evaluations"):
    state.setdefault(key, [])
utils.init_data_and_sync()
utils.setup_shared_ui()
render_page_title_with_background(
    "TRUEWORK", "truework-background.webp", key="truework_title", position="72% center",
)

months = (
    "Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος",
    "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος",
)
today = get_local_today()
month_col, year_col = st.columns(2)
month = month_col.selectbox("Μήνας", range(1, 13), index=today.month - 1, format_func=lambda m: months[m - 1])
year = year_col.number_input("Έτος", min_value=1900, max_value=9998, value=today.year, step=1)
first, end = stadium_tracking.month_bounds(date(year, month, 1))

assignments = report.month_assignments(state.assignments_by_date, state.proj_map, first, end)
attendance = []
if utils.supabase is not None:
    try:
        attendance = stadium_tracking.period_rows(
            utils.supabase, "stadium_attendance", ("work_date", "assignment_id", "employee_id", "project_id"),
            "work_date", first, end,
        )
    except Exception as exc:
        if getattr(exc, "code", "") not in ("PGRST205", "42P01"):
            st.warning("Δεν φορτώθηκαν οι καταχωρίσεις παρουσιών του γηπέδου.")

employees = {str(row["id"]): row.get("name") for row in state.employees}
project_names = {str(row["id"]): row.get("name") for row in state.projects}
shifts = report.month_shifts(
    assignments, employees, state.leaves, attendance, projects=state.proj_map,
)
if not shifts:
    st.info("Δεν υπάρχουν βάρδιες TRUEWORK ή παρουσίες γηπέδου για τον επιλεγμένο μήνα.")
    st.stop()

by_project = defaultdict(list)
for shift in shifts:
    by_project[shift.project_id].append(shift)


def project_name(project_id):
    return project_names.get(project_id) or "Άγνωστο έργο"


def status_counts(rows):
    return Counter(shift.status for shift in rows)


def names(values):
    return ", ".join(sorted(values, key=str.casefold)) or "—"


def source(shift):
    return "ΑΡΗΣ ΓΗΠΕΔΟ" if shift.stadium else "Πρόγραμμα"


def hour_columns(rows):
    scheduled = sum(shift.scheduled_minutes for shift in rows)
    actual = sum(shift.actual_minutes for shift in rows)
    estimated = sum(shift.estimated_minutes for shift in rows)
    return {
        "Προγραμματισμένες ώρες": round(scheduled / 60, 2),
        "Πραγματικές καταχωρισμένες": round(actual / 60, 2),
        "Εκτίμηση από αναθέσεις": round(estimated / 60, 2),
        "Ώρες ελέγχου": round((actual + estimated) / 60, 2),
    }


projects = sorted(by_project, key=lambda pid: project_name(pid).casefold())
proforma, summary, detail = st.tabs(["Προτιμολόγιο", "Σύνοψη μήνα", "Ανά έργο"])
with proforma:
    last = end - timedelta(days=1)
    st.subheader("Προτιμολόγιο εργασιών")
    st.caption(f"Περίοδος {first:%d/%m/%Y} – {last:%d/%m/%Y} · Ανθρωποώρες")
    st.caption("Περιλαμβάνονται οι κίτρινες μπάρες και οι μπλε μπάρες υαλοπινάκων με εταιρεία TRUEWORK.")
    grouped = report.proforma_groups(shifts)
    if grouped:
        lines = []
        for project_id, address, kind in sorted(grouped, key=lambda key: (project_name(key[0]).casefold(), key[1:])):
            work = grouped[(project_id, address, kind)]
            lines.append({
                "Έργο": project_name(project_id),
                "Διεύθυνση": address or "—",
                "Είδος εργασίας": kind,
                "Πηγή ωρών": " / ".join(sorted({source(shift) for shift in work})),
                "Βάρδιες": sum(shift.has_schedule for shift in work),
                **hour_columns(work),
                "Ημερομηνίες": ", ".join(f"{day:%d/%m}" for day in sorted({shift.day for shift in work})),
            })
        active = [shift for work in grouped.values() for shift in work]
        lines.append({
            "Έργο": "Σύνολο μήνα", "Διεύθυνση": "—", "Είδος εργασίας": "—",
            "Πηγή ωρών": "—", "Βάρδιες": sum(shift.has_schedule for shift in active),
            **hour_columns(active), "Ημερομηνίες": "—",
        })
        st.dataframe(pd.DataFrame(lines), hide_index=True, width="stretch")
        st.caption("Για το γήπεδο του Άρη, οι ώρες ελέγχου προκύπτουν από τις καταχωρίσεις στο ΑΡΗΣ ΓΗΠΕΔΟ. "
                   "Για τα λοιπά έργα, συνυπολογίζονται εκτιμήσεις από τις αναθέσεις. "
                   "Ακυρωμένες και ανεπιβεβαίωτες βάρδιες φαίνονται στην ανάλυση ανά ημερομηνία.")
    else:
        st.info("Για τον μήνα αυτό υπάρχουν βάρδιες σε αναμονή επιβεβαίωσης ή ακυρωμένες βάρδιες.")

    with st.expander("Ανάλυση ανά ημερομηνία"):
        selection = st.selectbox(
            "Έργο", [None, *projects], key="truework_proforma_project",
            format_func=lambda pid: "Όλα τα έργα" if pid is None else project_name(pid),
        )
        breakdown = shifts if selection is None else by_project[selection]
        rows = []
        stadium_people = []
        for shift in breakdown:
            hours = hour_columns([shift])
            if shift.cancelled or shift.pending:
                hours["Ώρες ελέγχου"] = None
            rows.append({
                "Ημερομηνία": shift.day.strftime("%d/%m/%Y"),
                "Έργο": project_name(shift.project_id),
                "Διεύθυνση": shift.address or "—",
                "Είδος εργασίας": shift.kind,
                "Ωράριο βάρδιας": shift.schedule,
                "Κάλυψη": shift.status,
                "Προσωπικό": names(shift.workers),
                "Απουσίες": names(shift.absences),
                "Πηγή ωρών": source(shift),
                **hours,
            })
            for record in shift.attendance:
                worked = record.get("did_work", True)
                minutes = (record.get("worked_minutes") or 0) if worked else 0
                stadium_people.append({
                    "Ημερομηνία": shift.day.strftime("%d/%m/%Y"),
                    "Έργο": project_name(shift.project_id),
                    "Ωράριο βάρδιας": shift.schedule,
                    "Εργαζόμενος": record["employee_name"],
                    "Παρουσία": "Εργάστηκε" if worked else "Απουσία",
                    "Προσέλευση": str(record.get("arrival") or "—")[:5],
                    "Αποχώρηση": str(record.get("departure") or "—")[:5],
                    "Διάλειμμα (λεπτά)": record.get("break_minutes") or 0,
                    "Πραγματική διάρκεια": f"{minutes // 60:02d}:{minutes % 60:02d}",
                })
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if stadium_people:
            st.subheader("Παρουσίες από ΑΡΗΣ ΓΗΠΕΔΟ")
            st.dataframe(pd.DataFrame(stadium_people), hide_index=True, width="stretch")

with summary:
    st.caption("Η κάλυψη προκύπτει από τις αναθέσεις και τις διαθέσιμες παρουσίες. "
               "Οι απουσίες εμφανίζονται όταν συνδέονται με συγκεκριμένη βάρδια.")
    counts = status_counts(shifts)
    project_count, shift_count, absence_count, vacancy_count = st.columns(4)
    project_count.metric("Έργα", len(by_project))
    shift_count.metric("Βάρδιες προγράμματος", sum(shift.has_schedule for shift in shifts))
    absence_count.metric("Βάρδιες με απουσίες", sum(shift.has_schedule and bool(shift.absences) for shift in shifts))
    vacancy_count.metric("Ακάλυπτες ή μερικώς ακάλυπτες", counts[report.UNSTAFFED] + counts[report.PARTIAL])
    rows = []
    for project_id in projects:
        project_shifts = by_project[project_id]
        status = status_counts(project_shifts)
        rows.append({
            "Έργο": project_name(project_id),
            "Βάρδιες": sum(shift.has_schedule for shift in project_shifts),
            "Με προσωπικό": status[report.COVERED],
            "Με απουσίες": sum(shift.has_schedule and bool(shift.absences) for shift in project_shifts),
            "Εκκρεμούν παρουσίες": status[report.ATTENDANCE_PENDING],
            "Μερικώς ακάλυπτες": status[report.PARTIAL],
            "Ακάλυπτες": status[report.UNSTAFFED],
            "Ακυρωμένες": status[report.CANCELLED],
            "Αναμένουν πελάτη": status[report.PENDING],
            "Παρουσίες χωρίς σύνδεση": sum(len(shift.attendance) for shift in project_shifts if not shift.has_schedule),
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

with detail:
    project_col, filter_col = st.columns([3, 2])
    project_id = project_col.selectbox("Έργο", projects, format_func=project_name)
    view = filter_col.selectbox("Εμφάνιση", ("Όλες οι βάρδιες", "Με απουσίες", "Ακάλυπτες ή μερικώς ακάλυπτες"))
    selected_shifts = by_project[project_id]
    if view == "Με απουσίες":
        selected_shifts = [shift for shift in selected_shifts if shift.absences]
    elif view == "Ακάλυπτες ή μερικώς ακάλυπτες":
        selected_shifts = [shift for shift in selected_shifts if shift.status in (report.UNSTAFFED, report.PARTIAL)]

    if selected_shifts:
        st.dataframe(pd.DataFrame([{
            "Ημερομηνία": shift.day.strftime("%d/%m/%Y"),
            "Ωράριο": shift.schedule,
            "Προσέλευση": shift.arrival or "—",
            "Διεύθυνση": shift.address or "—",
            "Κάλυψη": shift.status,
            "Προσωπικό": names(shift.workers),
            "Απουσίες": names(shift.absences),
            "Πηγή ωρών": source(shift),
            "Πραγματικές καταχωρισμένες": round(shift.actual_minutes / 60, 2),
            "Αντικαταστάσεις": names(shift.replacements),
            "Κενές θέσεις": shift.vacancies,
            "Αιτία ακύρωσης": shift.cancel_reason or "—",
        } for shift in selected_shifts]), hide_index=True, width="stretch")
    else:
        st.info("Δεν υπάρχουν βάρδιες που να ταιριάζουν στο φίλτρο.")
