from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from html import escape

import pandas as pd
import streamlit as st

import gantt_engine
from gantt_helpers import get_local_today
from stadium_calendar import CalendarFeed, READ_INTERVAL, CALENDAR_CACHE_VERSION
import stadium_fixtures as fixtures
import stadium_tracking as tracking
import utils
from ui_shell import render_aris_stadium_header


st.set_page_config(page_title="ΑΡΗΣ ΓΗΠΕΔΟ", layout="wide")
if not st.session_state.get("authenticated"):
    st.switch_page("streamlit_app.py")
    st.stop()

state = st.session_state
if state.get("current_user") == "TAN":
    st.error("Η παρακολούθηση έργου είναι διαθέσιμη στους χρήστες διαχείρισης έργων.")
    st.stop()

for key in ("employees", "projects", "assignments", "leaves", "recurring_patterns", "evaluations"):
    state.setdefault(key, [])
utils.init_data_and_sync()
utils.setup_shared_ui()

render_aris_stadium_header()

client = utils.supabase
if client is None:
    st.warning("Απαιτείται σύνδεση με τη βάση για την παρακολούθηση του έργου.")
    st.stop()

today = get_local_today()
day = st.date_input("Ημερομηνία παρουσιών και μήνας σύνοψης", today, format="DD/MM/YYYY")
month_start, next_month = tracking.month_bounds(day)
season = fixtures.season_for(day)
season_start, season_end = date(season, 7, 1), date(season + 1, 7, 1)
try:
    attendance = tracking.period_rows(
        client, "stadium_attendance", ("work_date", "assignment_id", "employee_id", "project_id"),
        "work_date", month_start, next_month,
    )
    tasks = tracking.period_rows(client, "stadium_tasks", ("work_date", "id"), "work_date", month_start, next_month)
    saved_matches = tracking.period_rows(
        client, "stadium_matches", ("match_date", "competition"), "match_date", min(season_start, today), date.max,
    )
except Exception as exc:
    if getattr(exc, "code", "") in ("PGRST205", "42P01"):
        st.warning("Η βάση δεν έχει ακόμη τους πίνακες παρακολούθησης του έργου.")
    else:
        st.error("Δεν φορτώθηκαν τα στοιχεία του έργου. Δοκίμασε ξανά.")
    st.stop()

save_notice = st.empty()
if message := state.pop("stadium_saved", ""):
    save_notice.success(message)

summary_tab, attendance_tab, matches_tab = st.tabs(["Σύνοψη", "Παρουσίες", "Αγώνες"])


@st.cache_resource(show_spinner=False)
def stadium_calendar_cache(schema_version):
    # Streamlit includes this argument in the resource key. A schema upgrade
    # must not reuse a CalendarFeed with objects from the former model.
    return CalendarFeed()


def _duration(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _on_date(rows, field="work_date"):
    return [row for row in rows if str(row[field]) == day.isoformat()]


@st.fragment(run_every=READ_INTERVAL)
def render_summary():
    schedules, _ = stadium_calendar_cache(CALENDAR_CACHE_VERSION).get()
    month_matches = fixtures.match_rows(saved_matches, schedules, month_start, next_month)
    result = tracking.summary(attendance, tasks, month_matches, day)
    daily = result["daily"]
    total_people, total_hours, total_tasks, workdays = st.columns(4)
    total_people.metric("Εργαζόμενοι μήνα", len(result["workers"]))
    total_hours.metric("Ώρες εργασίας", _duration(sum(row[3] for row in daily)))
    total_tasks.metric("Ολοκληρωμένες εργασίες", sum(row[4] for row in daily))
    workdays.metric("Ημέρες εργασίας", sum(row[3] > 0 for row in daily))

    month_view, day_view = st.columns([3, 2])
    with month_view:
        st.subheader(f"Ημερήσια εικόνα · {day:%m/%Y}")
        st.dataframe(pd.DataFrame([
            (f"{work_day:%d/%m/%Y}", "★" if match else "", people, _duration(minutes), completed)
            for work_day, match, people, minutes, completed in daily
        ], columns=["Ημερομηνία", "Αγώνας", "Εργαζόμενοι", "Ώρες", "Εργασίες"]), hide_index=True, width="stretch")
    with day_view:
        st.subheader(f"Ομάδα ημέρας · {day:%d/%m/%Y}")
        st.dataframe(pd.DataFrame([
            (name, _duration(minutes)) for name, minutes in result["selected"]
        ], columns=["Εργαζόμενος", "Ώρες ημέρας"]), hide_index=True, width="stretch")
        st.subheader("Ομάδα μήνα")
        st.dataframe(pd.DataFrame([
            (name, days, _duration(minutes)) for name, days, minutes in result["workers"]
        ], columns=["Εργαζόμενος", "Ημέρες παρουσίας", "Ώρες μήνα"]), hide_index=True, width="stretch")


def save_attendance(entries, work_day):
    try:
        saved = client.rpc("record_stadium_attendance", {"p_entries": entries}).execute().data
        if saved != len(entries):
            st.error("Η βάση δεν επιβεβαίωσε την καταχώριση. Ανανέωσε πριν δοκιμάσεις ξανά.")
            return
    except Exception as exc:
        if "Stale" in str(exc):
            st.warning("Η μπάρα ή οι παρουσίες άλλαξαν. Ανανέωσε τη σελίδα και διάλεξε ξανά τη βάρδια.")
        else:
            st.error("Η αποθήκευση παρουσιών δεν επιβεβαιώθηκε. Ανανέωσε πριν δοκιμάσεις ξανά.")
        return

    utils.mark_data_changed()
    utils.touch_app_sync_state()
    worked = sum(entry["did_work"] for entry in entries)
    absent = saved - worked
    details = f"{worked} παρουσίες και {absent} απουσίες"
    utils.log_activity("ΚΑΤΑΧΩΡΙΣΗ ΠΑΡΟΥΣΙΩΝ", "stadium_attendance", f"{work_day:%d/%m/%Y} · {details}")
    state.stadium_saved = f"Αποθηκεύτηκαν {details}."
    st.rerun()


def gantt_groups_for_day(work_day, scheduled):
    if not scheduled:
        return {}
    _, groups, _ = gantt_engine.generate_gantt_chart(
        work_day - timedelta(days=work_day.weekday()), 1.0, False, state.get("local_gantt_version", 0),
        {work_day: scheduled}, state.leaves, state.employees, state.projects, state.emp_map, state.proj_map,
    )
    return groups


def bars_for_day(work_day, scheduled, *, include_unstaffed=False):
    return tracking.stadium_bars(
        gantt_groups_for_day(work_day, scheduled), work_day, include_unstaffed=include_unstaffed,
    )


def render_attendance(work_day, day_records, *, initial_bar=None):
    scheduled = state.assignments_by_date.get(work_day, [])
    bars = {bar["Key"]: bar for bar in bars_for_day(work_day, scheduled, include_unstaffed=True)}
    by_id = {row["id"]: row for row in scheduled if row.get("employeeId") and not row.get("is_cancelled")}
    widget_scope = f"{work_day}_{initial_bar}" if initial_bar is not None else "day"
    if bars:
        picker_key = f"stadium_attendance_bar_{widget_scope}"
        selection_key = f"{picker_key}_selection"
        remembered = state.get(selection_key, state.get(picker_key, initial_bar))
        state[selection_key] = remembered if remembered in bars else None
        # Streamlit rebuilds the widget when the names in its labels change.
        state[picker_key] = state[selection_key]

        def remember_bar():
            state[selection_key] = state[picker_key]

        def bar_label(key):
            bar = bars[key]
            employee_ids = [eid for eid in bar["EmployeeIds"] if eid] or bar["ScheduledEmployeeIds"]
            names = ", ".join(state.emp_map.get(eid, {}).get("name", "Άγνωστος") for eid in employee_ids if eid)
            return f"{bar['StartTime']}–{bar['EndTime']} · {bar['ProjectDisplay']} · {names or 'Χωρίς προσωπικό'}"

        selected = st.selectbox(
            "Μπάρα από το Gantt", bars,
            index=None,
            placeholder="Επίλεξε έργο και ωράριο",
            key=picker_key,
            format_func=bar_label,
            on_change=remember_bar,
        )
        if selected is not None:
            bar = bars[selected]
            render_attendance_staff(bar, scheduled, widget_scope, in_dialog=initial_bar is not None)
            roster = [by_id[key] for key in bar["AssignmentIds"] if key in by_id]
            render_attendance_form(roster, work_day, day_records, widget_scope)
    else:
        st.info("Δεν βρέθηκαν για αυτή την ημέρα κίτρινες μπάρες με τίτλο που περιέχει ΓΗΠΕΔΟ, ΑΡΗΣ ή ΑΓΩΝΑΣ.")

    saved = [row for row in day_records if row.get("did_work", True)]
    if saved:
        st.subheader("Καταχωρισμένες παρουσίες")
        st.dataframe(pd.DataFrame([
            (row["employee_name"], row["arrival"][:5], row["departure"][:5], row["break_minutes"],
             _duration(row["worked_minutes"]), row["area"], row["notes"]) for row in saved
        ], columns=["Εργαζόμενος", "Προσέλευση", "Αποχώρηση", "Διάλειμμα (λ.)", "Ώρες", "Χώρος", "Παρατηρήσεις"]),
            hide_index=True, width="stretch")
    absent = [row["employee_name"] for row in day_records if not row.get("did_work", True)]
    if absent:
        st.caption("Απουσίες βαρδιών · " + ", ".join(dict.fromkeys(absent)))


def render_attendance_staff(bar, scheduled, widget_scope, *, in_dialog):
    scope = sha256(repr((widget_scope, bar["Key"])).encode()).hexdigest()[:20]
    notice_key = f"stadium_staff_added_{scope}"
    if name := state.pop(notice_key, None):
        st.success(f"Το όνομα «{name}» προστέθηκε στη μπάρα. Συμπλήρωσε και αποθήκευσε την παρουσία.")

    assigned = set(bar["ScheduledEmployeeIds"])
    available = {
        eid: employee.get("name") or eid for eid, employee in state.emp_map.items()
        if eid not in assigned and employee.get("status", "Ενεργός") == "Ενεργός"
    }
    if not available:
        return

    with st.expander("Προσθήκη εργαζομένου στη μπάρα"):
        with st.form(f"stadium_add_staff_{scope}"):
            employee_id = st.selectbox(
                "Εργαζόμενος", sorted(available, key=lambda eid: available[eid].casefold()),
                index=None, format_func=available.__getitem__,
            )
            submitted = st.form_submit_button("Προσθήκη στη μπάρα")
        if not submitted:
            return
        if employee_id is None:
            st.warning("Επίλεξε εργαζόμενο.")
            return
        try:
            before, after = tracking.plan_attendance_staff(scheduled, bar, employee_id)
        except ValueError as exc:
            st.warning(str(exc))
            return
        if utils.save_assignment_batch(before, after) is None:
            return
        state[notice_key] = available[employee_id]
        if in_dialog:
            utils.rebuild_schedule_indexes()
            st.rerun(scope="fragment")
        st.rerun()


def render_attendance_form(roster, work_day, day_records, widget_scope):
    previous = {tracking.attendance_key(row): row for row in day_records}
    people = []
    for assignment in roster:
        employee = assignment["employeeId"]
        previous_row = previous.get(tracking.assignment_attendance_key(assignment), {})
        name = state.emp_map.get(employee, {}).get("name") or previous_row.get("employee_name") or employee
        people.append((assignment, name, previous_row))
    if not people:
        return

    versions = [(a["id"], a.get("updated_at"), p.get("updated_at")) for a, _, p in people]
    form_key = "stadium_" + sha256(repr((work_day, versions, widget_scope)).encode()).hexdigest()[:20]
    with st.form(form_key):
        st.caption("Έλεγξε το ωράριο της μπάρας και σημείωσε όσους δεν εργάστηκαν.")
        values = []
        for index, (assignment, name, row) in enumerate(people):
            prefix = f"{form_key}_{index}"
            name_col, absent_col = st.columns([3, 2])
            name_col.markdown(f"**{name}**")
            absent = absent_col.checkbox("Δεν εργάστηκε", value=not row.get("did_work", True), key=f"{prefix}_absent")
            start_col, end_col, pause_col, area_col = st.columns([2, 2, 2, 3])
            default_in, default_out = tracking.attendance_time_defaults(assignment, row)
            clock_in = start_col.time_input("Προσέλευση", default_in, step=60, key=f"{prefix}_in")
            clock_out = end_col.time_input("Αποχώρηση", default_out, step=60, key=f"{prefix}_out")
            pause = pause_col.number_input("Διάλειμμα (λεπτά)", 0, 1439, value=row.get("break_minutes", 0),
                                          key=f"{prefix}_pause")
            area = area_col.text_input("Χώρος / τμήμα", row.get("area", ""), key=f"{prefix}_area")
            notes = st.text_input("Παρατηρήσεις", row.get("notes", ""), key=f"{prefix}_notes")
            values.append((assignment, name, clock_in, clock_out, pause, area, notes, row, not absent))
        if st.form_submit_button("Αποθήκευση παρουσιών", type="primary"):
            entries = []
            try:
                for assignment, name, clock_in, clock_out, pause, area, notes, row, did_work in values:
                    if did_work and (clock_in is None or clock_out is None):
                        raise ValueError(f"{name} · Συμπλήρωσε προσέλευση και αποχώρηση.")
                    entries.append(tracking.attendance_payload(
                        assignment, name, clock_in, clock_out, pause, area, notes, row, did_work=did_work,
                    ))
            except ValueError as exc:
                st.warning(str(exc))
                return
            save_attendance(entries, work_day)


def save_matches(rows):
    try:
        client.table("stadium_matches").upsert(
            rows, on_conflict="match_date,competition", ignore_duplicates=True,
        ).execute()
    except Exception:
        st.error("Δεν επιβεβαιώθηκε η αποθήκευση των αγώνων.")
        return
    state.stadium_saved = "Οι ημερομηνίες αγώνων αποθηκεύτηκαν."
    st.rerun()


def deleted_match_shift_ids(ids):
    rows = client.table("deleted_records").select("record_id").eq(
        "table_name", "assignments",
    ).in_("record_id", ids).execute().data
    return {str(row["record_id"]) for row in rows}


def available_match_shift_ids(match_day):
    occupied = {str(row["id"]) for row in state.assignments}
    generation = 0
    while True:
        ids = tracking.match_shift_ids(match_day, generation)
        if occupied.isdisjoint(ids) and not deleted_match_shift_ids(ids):
            return ids
        generation += 1


def create_match_shifts(match_day, kickoff, opponent):
    try:
        shifts, (match_project, pre_match_project) = tracking.build_match_shifts(
            match_day, kickoff, opponent, state.projects,
        )
    except ValueError as exc:
        st.warning(str(exc))
        return

    scheduled = state.assignments_by_date.get(match_day, [])
    if bars_for_day(match_day, scheduled, include_unstaffed=True):
        st.warning("Υπάρχει ήδη βάρδια για την ημέρα του αγώνα.")
        return

    try:
        for shift, assignment_id in zip(shifts, available_match_shift_ids(match_day)):
            shift["id"] = assignment_id
        if pre_match_project:
            # The reusable pre-match project is shared by all match dates.
            client.table("projects").upsert(
                pre_match_project, on_conflict="id", ignore_duplicates=True,
            ).execute()
            state.projects.append(pre_match_project)
    except Exception:
        st.error("Δεν ολοκληρώθηκε η προετοιμασία των βαρδιών. Δοκίμασε ξανά.")
        return

    if utils.save_assignment_batch([], shifts, project=match_project) is not None:
        state.stadium_saved = "Δημιουργήθηκαν δύο βάρδιες για τον αγώνα."
        st.rerun()


@st.dialog("Στοιχεία αγώνα")
def complete_match_details(match_day, match):
    st.caption(f"{match_day:%d/%m/%Y}")
    with st.form("stadium_match_shift_details"):
        opponent = match.get("opponent") or st.text_input("Αντίπαλη ομάδα")
        kickoff = match.get("kickoff")
        if not kickoff:
            match_time = st.time_input("Ώρα έναρξης αγώνα", value=None, step=60)
            kickoff = match_time.strftime("%H:%M") if match_time is not None else ""
        if st.form_submit_button("Δημιούργησε βάρδια", type="primary"):
            create_match_shifts(match_day, kickoff, opponent)


@st.dialog("Παρουσίες αγώνα", width="large")
def open_match_attendance(match_day, day_records, bar_key):
    st.caption(f"{match_day:%d/%m/%Y}")
    render_attendance(match_day, day_records, initial_bar=bar_key)


def render_match_list(rows, readiness, attendance_by_day, section):
    with st.container(key=f"stadium_match_list_{section}"):
        for index, row in enumerate(rows):
            match_day = date.fromisoformat(row["match_date"]) if row["match_date"] else None
            opponent = escape(row.get("opponent") or "Αντίπαλος προς ανακοίνωση")
            competition = escape(row["competition"])
            if row.get("manual_home_date"):
                competition += " · Χειροκίνητη ημερομηνία (προς επιβεβαίωση)"
            if match_day is None:
                if match_round := row.get("round"):
                    competition += f" · {escape(match_round)}"
                schedule = "<span>Ημερομηνία και ώρα προς ανακοίνωση</span>"
                if row.get("conflicting_dates"):
                    alternatives = " / ".join(date.fromisoformat(value).strftime("%d/%m/%Y")
                                              for value in row["conflicting_dates"])
                    schedule = f"<span>Ημερομηνία προς επιβεβαίωση ({escape(alternatives)})</span>"
            else:
                if row.get("conflicting_times"):
                    times = escape(" / ".join(row["conflicting_times"]))
                    kickoff = f"Ώρα προς επιβεβαίωση ({times})"
                else:
                    kickoff = escape(row.get("kickoff") or "Ώρα προς ανακοίνωση")
                schedule = f'<time datetime="{match_day.isoformat()}">{match_day:%d/%m/%Y}</time><span>{kickoff}</span>'

            with st.container(key=f"stadium_match_row_{section}_{index}"):
                details, actions = (
                    st.columns([3, 2], gap="small", vertical_alignment="center")
                    if match_day else (st, None)
                )
                details.html(f"""
                    <div class="stadium-match-details">
                        <div class="stadium-match-when">{schedule}</div>
                        <div class="stadium-match-teams">
                            <strong>ΑΡΗΣ – {opponent}</strong>
                            <span class="stadium-match-competition">{competition}</span>
                        </div>
                    </div>
                """)
                if match_day is None:
                    continue
                if row.get("conflicting_times"):
                    actions.caption("Αντικρουόμενες επίσημες ώρες — η βάρδια δεν αλλάζει μέχρι επιβεβαίωση.")
                if row.get("other_reported_times") or row.get("other_reported_dates"):
                    alternate = [*row.get("other_reported_times", ()), *(
                        date.fromisoformat(value).strftime("%d/%m/%Y")
                        for value in row.get("other_reported_dates", ()))]
                    actions.warning("Η ώρα/ημερομηνία της ανακοίνωσης ΕΠΟ διαφέρει από άλλο "
                                    f"επίσημο πρόγραμμα ({' / '.join(alternate)}). Ελέγξτε πριν τη βάρδια.")
                if row.get("shift_time_mismatch"):
                    actions.warning(f"Η υπάρχουσα βάρδια είναι {row['shift_time_mismatch']}. "
                                    "Έλεγξε το νέο ωράριο.")
                if match_day not in readiness:
                    actions.caption("Ετοιμότητα προς επιβεβαίωση")
                    continue
                status, bar = readiness[match_day]
                button_key = f"stadium_readiness_{section}_{match_day}_{row['competition']}_{index}"
                attendance_status = status in (tracking.MATCH_PENDING, tracking.MATCH_COMPLETE)
                help_text = "Άνοιγμα παρουσιών της βάρδιας" if attendance_status else "Άνοιγμα στο Gantt"
                if actions.button(status, key=button_key, width="stretch", help=help_text):
                    if attendance_status:
                        open_match_attendance(match_day, attendance_by_day.get(row["match_date"], []), bar["Key"])
                    else:
                        assignment_id = str(bar["AssignmentIds"][0]) if bar else None
                        state.stadium_gantt_target = (match_day, assignment_id)
                        st.switch_page("pages/1_Gantt_Dashboard.py")
                if (status == tracking.MATCH_NO_SHIFT and not any(row.get(field) for field in
                        ("conflicting_times", "other_reported_times", "other_reported_dates"))) and actions.button(
                    "Δημιούργησε βάρδια", key=f"{button_key}_create", width="stretch", type="primary",
                ):
                    if row.get("kickoff") and row.get("opponent"):
                        create_match_shifts(match_day, row["kickoff"], row["opponent"])
                    else:
                        complete_match_details(match_day, row)


def sync_match_shift_hours(scheduled, groups_by_day, schedules, sources_failed):
    official = {kind: schedule for kind, schedule in schedules.items() if kind not in sources_failed}
    published = fixtures.match_rows([], official, today, date.max)
    windows = tracking.published_shift_hours(row for row in published if row["competition"] == "Πρωτάθλημα")
    if not windows:
        return set()

    occupied = {str(row["id"]) for row in state.assignments}
    fixtures_per_day = Counter(row["match_date"] for row in published)
    updated_days = set()
    for (match_day, title), hours in windows.items():
        try:
            bar = tracking.find_match_bar(
                match_day, title, groups_by_day.get(match_day, {}).values(), occupied, deleted_match_shift_ids,
                single_fixture=fixtures_per_day[match_day.isoformat()] == 1,
            )
        except Exception:
            st.warning(f"Δεν επιβεβαιώθηκε το ωράριο της βάρδιας στις {match_day:%d/%m/%Y}.")
            continue
        if bar is None:
            continue

        before, after = tracking.reschedule_match_bar(bar, scheduled[match_day], hours, match_title=title)
        if not after:
            continue
        if utils.save_assignment_batch(before, after) is None:
            st.warning(f"Εκκρεμεί το νέο ωράριο για {bar['Project']} στις {match_day:%d/%m/%Y} · {'–'.join(hours)}")
            continue

        updated_days.add(match_day)
        if (bar["StartTime"], bar["EndTime"]) != hours:
            st.success(f"{bar['Project']} · {match_day:%d/%m/%Y} · Νέο ωράριο {'–'.join(hours)}")

    return updated_days


def render_matches(schedules, sources_failed, *, sync_shifts):
    st.html("""
        <style>
        [class*="st-key-stadium_match_row_"] {
            padding: 0.4rem 0.25rem 0.65rem;
            border-bottom: 1px solid var(--aris-line, #e4cb74);
        }
        .stadium-match-details {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 0.3rem 1rem;
            color: var(--aris-ink, #513900);
            overflow-wrap: anywhere;
        }
        .stadium-match-when {
            display: flex;
            flex: 0 1 10.5rem;
            flex-wrap: wrap;
            align-items: baseline;
            gap: 0.15rem 0.5rem;
            font-size: 0.88rem;
            font-variant-numeric: tabular-nums;
        }
        .stadium-match-when time { font-weight: 700; }
        .stadium-match-teams {
            display: grid;
            flex: 1 1 10rem;
            gap: 0.15rem;
        }
        .stadium-match-competition { font-size: 0.8rem; }
        @media (max-width: 700px) {
            [class*="st-key-stadium_match_row_"] [data-testid="stHorizontalBlock"] {
                flex-direction: column;
            }
            [class*="st-key-stadium_match_row_"] [data-testid="stColumn"] {
                width: 100%; flex: 1 1 auto;
            }
        }
        </style>
    """)
    st.caption("Εντός έδρας στο Κλεάνθης Βικελίδης · Επίσημα προγράμματα ΠΑΕ ΑΡΗΣ και ΕΠΟ "
               "· Έλεγχος ανά 15΄")
    if sources_failed:
        st.warning(
            f"Προσωρινή αδυναμία ενημέρωσης ({', '.join(sources_failed)}). "
            "Εμφανίζονται οι τελευταίες διαθέσιμες ημερομηνίες."
        )
    current_day = get_local_today()
    upcoming = fixtures.match_rows(saved_matches, schedules, current_day, date.max)
    season_matches = fixtures.match_rows(saved_matches, schedules, season_start, season_end)
    match_days = {date.fromisoformat(row["match_date"]) for row in (*upcoming, *season_matches)}
    scheduled = {match_day: state.assignments_by_date.get(match_day, []) for match_day in match_days}
    groups_by_day = {match_day: gantt_groups_for_day(match_day, rows) for match_day, rows in scheduled.items()}
    updated_days = sync_match_shift_hours(scheduled, groups_by_day, schedules, sources_failed) if sync_shifts else set()
    if updated_days:
        utils.rebuild_schedule_indexes()
        for match_day in updated_days:
            scheduled[match_day] = state.assignments_by_date.get(match_day, [])
            groups_by_day[match_day] = gantt_groups_for_day(match_day, scheduled[match_day])
    bars = {
        match_day: tracking.stadium_bars(groups, match_day, include_unstaffed=True)
        for match_day, groups in groups_by_day.items()
    }
    # Refresh the cards without writing staffing in the background. If a
    # published kickoff differs from a linked bar, make the difference visible.
    occupied = {str(row["id"]) for row in state.assignments}
    per_day = Counter(row["match_date"] for row in upcoming)
    mismatch_by_match = {}
    for row in (*upcoming, *season_matches):
        if not row.get("kickoff") or not row.get("opponent") or not row.get("match_date"):
            continue
        match_day, title = tracking.match_shift_key(row)
        if match_day < current_day or not bars.get(match_day):
            continue
        match_key = (match_day, title, row["competition"], row["kickoff"])
        if match_key in mismatch_by_match:
            if mismatch_by_match[match_key]:
                row["shift_time_mismatch"] = mismatch_by_match[match_key]
            continue
        mismatch_by_match[match_key] = ""
        try:
            expected = tracking.match_shift_hours(match_day, row["kickoff"])
            bar = tracking.find_match_bar(match_day, title, groups_by_day[match_day].values(),
                                          occupied, deleted_match_shift_ids,
                                          single_fixture=per_day[row["match_date"]] == 1)
        except Exception:
            continue
        if bar and (bar["StartTime"], bar["EndTime"]) != expected:
            row["shift_time_mismatch"] = mismatch_by_match[match_key] = f"{bar['StartTime']}–{bar['EndTime']}"
    extra_days = {
        match_day for match_day, groups in bars.items()
        if not month_start <= match_day < next_month and groups and all(bar["HasAssignedEmployee"] for bar in groups)
    }
    attendance_by_day = {}
    for row in attendance:
        attendance_by_day.setdefault(str(row["work_date"]), []).append(row)

    unverified_days = set()
    if extra_days:
        try:
            extra_attendance = tracking.period_rows(
                client, "stadium_attendance", ("work_date", "assignment_id", "employee_id", "project_id"),
                "work_date", min(extra_days), max(extra_days) + timedelta(days=1),
            )
        except Exception:
            st.warning("Δεν φορτώθηκαν οι παρουσίες ορισμένων αγώνων.")
            unverified_days = extra_days
        else:
            extra_dates = {d.isoformat() for d in extra_days}
            for row in extra_attendance:
                work_date = str(row["work_date"])
                if work_date in extra_dates:
                    attendance_by_day.setdefault(work_date, []).append(row)

    readiness = {}
    for match_day, groups in bars.items():
        if match_day not in unverified_days:
            recorded = {tracking.attendance_key(row) for row in attendance_by_day.get(match_day.isoformat(), ())}
            readiness[match_day] = tracking.match_readiness(groups, scheduled[match_day], recorded)

    current_season = fixtures.season_for(current_day)
    upcoming += fixtures.pending_match_rows({
        kind: schedule for kind, schedule in schedules.items() if schedule.season >= current_season
    })
    season_matches += fixtures.pending_match_rows({
        kind: schedule for kind, schedule in schedules.items() if schedule.season == season
    })

    st.subheader("Επόμενοι αγώνες")
    if upcoming:
        render_match_list(upcoming, readiness, attendance_by_day, "upcoming")
    else:
        st.info("Δεν υπάρχουν διαθέσιμα στοιχεία για επόμενους αγώνες στο γήπεδο.")

    st.subheader(f"Αγώνες σεζόν · {season}–{season + 1}")
    if season_matches:
        render_match_list(season_matches, readiness, attendance_by_day, "season")
    else:
        st.info("Δεν υπάρχουν καταχωρισμένοι αγώνες γι’ αυτή τη σεζόν.")

    fallback = [
        kind for kind in tracking.COMPETITIONS
        if kind not in schedules or schedules[kind].season != fixtures.season_for(day)
    ]
    if fallback:
        with st.expander("Χειροκίνητη καταχώριση εντός έδρας αγώνα (εφεδρεία)"):
            with st.form("stadium_match"):
                competition = st.selectbox("Διοργάνωση για την επιλεγμένη ημερομηνία", fallback)
                if st.form_submit_button("Καταχώριση αγώνα"):
                    save_matches([{"match_date": day.isoformat(), "competition": competition}])


def render_match_panel():
    initial_render = True

    @st.fragment(run_every=READ_INTERVAL)
    def panel():
        nonlocal initial_render
        refresh = st.button("Ανανέωση από ΕΠΟ και ΠΑΕ ΑΡΗΣ")
        schedules, sources_failed = stadium_calendar_cache(CALENDAR_CACHE_VERSION).get(refresh=refresh)
        sync_shifts = initial_render or refresh
        initial_render = False
        render_matches(schedules, sources_failed, sync_shifts=sync_shifts)

    panel()


with matches_tab:
    render_match_panel()
with summary_tab:
    render_summary()
with attendance_tab:
    render_attendance(day, _on_date(attendance))
