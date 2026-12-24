import streamlit as st
import streamlit_embeds
from datetime import datetime, date, timedelta, timezone
import uuid
import textwrap
import time
import re
import hashlib
import base64
from pathlib import Path

# --- INITIALIZATION & ΑΣΠΙΔΑ ΑΣΦΑΛΕΙΑΣ ---
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False
if "employees" not in st.session_state:
    st.session_state.employees = []
if "projects" not in st.session_state:
    st.session_state.projects = []
if "assignments" not in st.session_state:
    st.session_state.assignments = []
if "leaves" not in st.session_state:
    st.session_state.leaves = []
if "recurring_patterns" not in st.session_state:
    st.session_state.recurring_patterns = []
if "evaluations" not in st.session_state:
    st.session_state.evaluations = []

if not st.session_state.get("authenticated"):
    st.switch_page("streamlit_app.py")
    st.stop()

import config
import utils
import gantt_bar_delete
import gantt_bulk_edit
import gantt_html
import gantt_linked_visits
import gantt_live_view
import gantt_history
import gantt_controls
import gantt_filters
import gantt_notes
import gantt_search
import gantt_staff_transfer
import gantt_time_drag
import employee_directory
import placement_roles
import placement_receipt
import placement_details
import placement_company
import placement_confirmation
import placement_hours
from gantt_helpers import get_local_today, normalize_id_list, clean_conflict_leave_notes
from periodic_visits_runtime import load_periodic_visits
from ui_styles import install_stylesheet

periodic_visits = load_periodic_visits()


# Οι βοηθητικές συναρτήσεις Gantt μεταφέρθηκαν στο gantt_helpers.py.
# Κρατάμε εδώ μόνο τις κλήσεις τους, χωρίς αλλαγή λειτουργικότητας.





utils.init_data_and_sync()

total_indexed = sum(len(v) for v in st.session_state.get("assignments_by_date", {}).values())
if total_indexed != len(st.session_state.get("assignments", [])):
    utils.mark_data_changed()
    utils.init_data_and_sync()

utils.setup_shared_ui()
gantt_history.show_pending()

is_full_admin = st.session_state.get("current_user") != "TAN"
active_employee_ids = [e["id"] for e in st.session_state.employees if e.get("status", "Ενεργός") == "Ενεργός"]

if "clicked_key" not in st.session_state:
    st.session_state.clicked_key = None
if "trigger_scroll" not in st.session_state:
    st.session_state.trigger_scroll = False
if "edit_bar_select_widget" not in st.session_state:
    st.session_state.edit_bar_select_widget = ""
if "reset_edit_bar_select_next_run" not in st.session_state:
    st.session_state.reset_edit_bar_select_next_run = False
if "detector_version" not in st.session_state:
    st.session_state.detector_version = 0

# --- ΜΗΧΑΝΙΣΜΟΣ ΗΜΕΡΟΜΗΝΙΑΣ ΚΑΙ ΕΚΚΑΘΑΡΙΣΗ ΚΛΙΚ ---
if "view_week_date" not in st.session_state:
    st.session_state.view_week_date = get_local_today()


def clear_bar_selection():
    st.session_state.pop("gantt_search_target", None)
    st.session_state.pop("gantt_search_pending", None)
    st.session_state.clicked_key = None
    st.session_state.trigger_scroll = False
    st.session_state.reset_edit_bar_select_next_run = True
    st.session_state.detector_version = st.session_state.get("detector_version", 0) + 1


def select_bar_for_edit(bar_key):
    st.session_state.reset_edit_bar_select_next_run = False
    st.session_state.clicked_key = bar_key
    st.session_state.edit_bar_select_widget = bar_key
    st.session_state.trigger_scroll = True


def exit_bulk_selection():
    st.session_state.gantt_bulk_mode = False
    clear_bar_selection()


def open_search_result(day, assignment_id):
    clear_bar_selection()
    st.session_state.gantt_bulk_mode = False
    st.session_state.pop("edit_form_prefill", None)
    st.session_state.view_week_date = day
    st.session_state.date_picker = day
    if is_full_admin and st.session_state.get("gantt_presentation_mode"):
        st.session_state.gantt_presentation_mode = False
    if assignment_id is not None:
        st.session_state.gantt_search_target = (day, assignment_id)
        st.session_state.gantt_search_pending = True
    st.session_state.pop("gantt_customer_pending_only", None)


if is_full_admin and (stadium_target := st.session_state.pop("stadium_gantt_target", None)):
    st.session_state.gantt_staff_transfer_mode = False
    open_search_result(*stadium_target)

if is_full_admin and (linked_target := st.session_state.pop(gantt_linked_visits.TARGET, None)):
    st.session_state.gantt_staff_transfer_mode = False
    open_search_result(*linked_target)

gantt_linked_visits.show_pending()

if proposal := st.session_state.pop("reverse_placement", None):
    if is_full_admin and config.REVERSE_SCHEDULE_ENABLED:
        from reverse_schedule import receive
        if receive(st.session_state, proposal, "Συνεχόμενες ημέρες"):
            st.session_state.gantt_staff_transfer_mode = False
            open_search_result(proposal["first_date"], None)
            st.session_state.scroll_to_proposal = True
        else:
            st.warning("Η πρόταση δεν ισχύει πλέον. Κάνε νέα αναζήτηση.")

if (existing := st.session_state.get("qa_form_prefill") or {}).get("finder_owner"):
    if not config.REVERSE_SCHEDULE_ENABLED or existing["finder_owner"] != st.session_state.get("current_user"):
        st.session_state.pop("qa_form_prefill", None)
        st.session_state.qa_rc = st.session_state.get("qa_rc", 0) + 1


def preserve_context_notes(original_notes, edited_notes):
    """
    Κρατάει τις κρυφές πληροφορίες συμφραζομένων από τις παρατηρήσεις
    όταν γίνεται επεξεργασία μπάρας.

    Το πεδίο Παρατηρήσεις εμφανίζει καθαρισμένο κείμενο, χωρίς tags τύπου:
    [Άδεια: Όνομα] ή [Εμπλοκή: Όνομα].
    Όταν ο χρήστης προσθέτει νέα παρατήρηση ή νέο προσωπικό, αυτά τα tags
    δεν πρέπει να χάνονται από την παλιά μπάρα.
    """
    result = (edited_notes or "").strip()
    original = original_notes or ""

    preserved_tags = re.findall(r"\[(?:Άδεια|Εμπλοκή):\s*[^\]]+\]", original)
    for tag in preserved_tags:
        if tag and tag not in result:
            result = f"{result} {tag}".strip()

    return result


# Το πάνω control panel του Gantt μεταφέρθηκε στο gantt_controls.py.
# Επιστρέφει τις ίδιες τιμές που υπολογίζονταν πριν μέσα στη σελίδα.
tools_css = (Path(__file__).resolve().parents[1] / "gantt_tools.css").read_text(encoding="utf-8")
install_stylesheet("gantt", tools_css)
start_of_week, zoom_level, zoom_factor, presentation_mode, gantt_height_px = gantt_controls.render_gantt_controls(clear_bar_selection)
install_stylesheet("gantt-height", f".st-key-gantt_chart_frame {{ --gantt-chart-height: {gantt_height_px}px; }}")
delete_menu = is_full_admin and not presentation_mode and gantt_bar_delete.can_delete(st.session_state)
gantt_bar_delete.show_pending("gantt", clear_bar_selection, enabled=delete_menu)

# --- ΦΙΛΤΡΟ ΟΡΑΤΟΤΗΤΑΣ ΕΠΑΝΑΛΑΜΒΑΝΟΜΕΝΩΝ ΕΡΓΩΝ ---
# Κρύβει/εμφανίζει μόνο τις μπάρες που προέρχονται από επαναλαμβανόμενες εργασίες.
# Δεν διαγράφει, δεν τροποποιεί και δεν σταματά καμία επαναλαμβανόμενη εργασία.
visible_recurring_project_ids = gantt_filters.render_recurring_project_visibility_filter(
    projects=st.session_state.projects,
    recurring_patterns=st.session_state.recurring_patterns,
    on_change=clear_bar_selection,
)
only_pending = placement_confirmation.render_filter(start_of_week, key="gantt_customer_pending_only")
if is_full_admin and not presentation_mode and config.REVERSE_SCHEDULE_ENABLED:
    import message_planner
    message_planner.launch(utils.supabase, utils.save_assignment_batch)
with st.container(key="gantt_tools"):
    with st.container(key="gantt_tool_row"):
        tool_count = 2 if presentation_mode else (6 if is_full_admin else 4)
        tools = st.columns(tool_count, gap="small")
        home_column = tools[-1]
        with tools[0], st.container(key="gantt_tool_search"):
            gantt_search.render_schedule_search(
                st.session_state, get_local_today(), open_search_result,
                key="desktop_search", label="Αναζήτηση σε όλο το πρόγραμμα",
            )
        if not presentation_mode:
            with tools[1], st.container(key="gantt_tool_directory"):
                st.html(
                    '<details class="gantt-directory-toggle"><summary>'
                    '<span class="gantt-directory-label">Ευρετήριο υπαλλήλων</span>'
                    '</summary></details>'
                )
            with tools[2]:
                gantt_notes.render(
                    utils.supabase, start_of_week, st.session_state.view_week_date, "gantt", editable=is_full_admin,
                )
            if is_full_admin:
                with tools[3], st.container(key="gantt_tool_transfer"):
                    transfer_mode = gantt_staff_transfer.render_mode(exit_bulk_selection)
                with tools[4], st.container(key="gantt_tool_bulk"):
                    bulk_mode = gantt_bulk_edit.render_mode(clear_bar_selection)
                with tools[5], st.container(key="gantt_tool_time_group"):
                    time_column, home_column = st.columns(2, gap="small", vertical_alignment="center")
                with time_column, st.container(key="gantt_tool_time"):
                    time_mode = gantt_time_drag.render_mode(exit_bulk_selection)
        with home_column:
            gantt_controls.render_current_week_button(clear_bar_selection)

    if not presentation_mode:
        with st.container(key="gantt_directory_panel"):
            employee_directory.render(st.session_state.employees)

if presentation_mode or not is_full_admin:
    gantt_live_view.render(
        start_of_week, zoom_factor, gantt_height_px,
        visible_recurring_project_ids, search_prefix="gantt",
        detector_key=f"gantt_detector_{st.session_state.detector_version}_{gantt_height_px}_viewer",
        desktop=True, presentation_mode=presentation_mode, only_pending=only_pending,
        email_menu=is_full_admin,
    )
    if not presentation_mode:
        st.divider()
    st.stop()

search_target = st.session_state.get("gantt_search_target")
filtered_assignments_by_date, wk_groups, export_data = gantt_live_view.week_data(
    start_of_week, zoom_factor, visible_recurring_project_ids, search_target,
)

search_bar_key = gantt_search.find_search_bar(wk_groups, search_target)
opening_search_result = st.session_state.pop("gantt_search_pending", False)
if opening_search_result and search_bar_key:
    select_bar_for_edit(search_bar_key)

time_drag_token = st.session_state.setdefault("gantt_time_drag_token", uuid.uuid4().hex) if time_mode else None
detector_key = f"gantt_detector_{st.session_state.detector_version}_{gantt_height_px}"


def handle_chart_click(event, safe_mapping, groups):
    if not event:
        return
    if transfer_mode and event.startswith(gantt_staff_transfer.DROP_PREFIX):
        try:
            result = gantt_staff_transfer.apply_drop(
                event, st.session_state, safe_mapping, groups,
                st.session_state.assignments, utils.save_assignment_batch,
            )
        except ValueError as exc:
            st.error(str(exc))
        else:
            if result:
                clear_bar_selection()
                utils.rebuild_schedule_indexes()
                st.toast({
                    "assigned": "Ο εργαζόμενος προστέθηκε στη μπάρα.",
                    "unassigned": "Ο εργαζόμενος αφαιρέθηκε από τη βάρδια.",
                    "moved": "Ο εργαζόμενος μεταφέρθηκε.",
                }[result])
                gantt_staff_transfer.rerun_chart()
    elif time_mode and event.startswith(gantt_time_drag.DROP_PREFIX):
        try:
            gantt_time_drag.open_preview(
                event, time_drag_token, safe_mapping, groups, st.session_state.assignments,
                utils.supabase, st.session_state.proj_map, utils.save_assignment_batch, clear_bar_selection,
            )
        except ValueError as exc:
            st.error(str(exc))
    elif event != st.session_state.get("last_gantt_bar_event"):
        # The detector retains its last value across reruns. Each new click has its own nonce.
        safe_id = event
        if event.startswith(gantt_html.BAR_CLICK_PREFIX):
            safe_id = event.removeprefix(gantt_html.BAR_CLICK_PREFIX).partition(":")[0]
        real_clicked_key = safe_mapping.get(safe_id)
        if not real_clicked_key:
            return

        st.session_state.last_gantt_bar_event = event
        if transfer_mode:
            gantt_staff_transfer.pick_bar(st.session_state, real_clicked_key, groups)
            return gantt_staff_transfer.rerun_chart()

        st.session_state.pop("edit_form_prefill", None)
        select_bar_for_edit(real_clicked_key)
        st.session_state.skip_remote_sync_once = True
        st.rerun()



bulk_token = None
if bulk_mode:
    seed = st.session_state.setdefault("gantt_bulk_seed", uuid.uuid4().hex)
    bulk_token = f"{seed}_{st.session_state.detector_version}_{start_of_week}_{int(only_pending)}"
    detector_key += "_bulk"

staff_drag_token = None
if transfer_mode:
    staff_drag_token = st.session_state.setdefault("gantt_staff_drag_token", uuid.uuid4().hex)
if transfer_mode or time_mode:
    detector_mode = "time_compact" if time_mode else "transfer_compact"
    detector_key = f"{detector_key}_{detector_mode}"

gantt_live_view.render(
    start_of_week, zoom_factor, gantt_height_px,
    visible_recurring_project_ids, search_prefix="gantt", detector_key=detector_key,
    desktop=True, initial_week=(filtered_assignments_by_date, wk_groups, export_data),
    opening_search=opening_search_result, on_click=handle_chart_click,
    can_refresh=lambda: transfer_mode or time_mode or not st.session_state.get("clicked_key"),
    only_pending=only_pending, email_menu=True, staff_drag_token=staff_drag_token,
    time_drag_token=time_drag_token, bulk_token=bulk_token, clear_selection=clear_bar_selection,
    linked_visits=is_full_admin and not (transfer_mode or time_mode or bulk_token),
    maintenance_review=is_full_admin,
)

if st.session_state.get("clicked_key"):
    st.markdown('<div id="is_editing_flag" style="display:none;"></div>', unsafe_allow_html=True)

# --- ΠΡΟΣΩΡΙΝΗ ΑΝΤΙΓΡΑΦΗ ΣΤΟΙΧΕΙΩΝ ΦΟΡΜΩΝ / ΕΠΙΛΟΓΗ ΗΜΕΡΟΜΗΝΙΩΝ ---
# Το πρόχειρο παραμένει μόνο στο session του χρήστη. Δεν γράφει στη Supabase.
GANTT_DATES_CONTINUOUS = "Συνεχόμενες ημέρες"
GANTT_DATES_SPECIFIC = "Συγκεκριμένες ημερομηνίες"


def _form_time(value, fallback="09:00"):
    """Accept stored HH:MM values or datetime.time for st.time_input."""
    raw = str(value or fallback)[:5]
    try:
        return datetime.strptime(raw, "%H:%M").time()
    except ValueError:
        return datetime.strptime(fallback, "%H:%M").time()


def _gantt_target_dates(first_date, mode, duration, additional_dates):
    """Return explicit dates; duplicates are errors, never silent extra jobs."""
    if mode == GANTT_DATES_CONTINUOUS:
        dates = [first_date + timedelta(days=i) for i in range(int(duration))]
    else:
        dates = [first_date] + list(additional_dates)
    if None in dates:
        raise ValueError("Επίλεξε όλες τις ημερομηνίες της τοποθέτησης.")
    if not dates or len(dates) != len(set(dates)):
        raise ValueError("Υπάρχουν ίδιες ημερομηνίες. Κάθε ημερομηνία πρέπει να είναι διαφορετική.")
    return dates


def _save_placement_clipboard(payload):
    """Copy editable form values, not Supabase credentials/row identities."""
    st.session_state["gantt_placement_clipboard"] = dict(payload)
    st.toast("📋 Τα στοιχεία αντιγράφηκαν. Μπορείς να τα επικολλήσεις και στην άλλη φόρμα.", icon="📋")


def _form_prefill_date(raw, fallback):
    return utils.safe_date_parse(raw) or fallback


def _scroll_to_placement_form(heading_id):
    streamlit_embeds.render_hidden_script(
        f"""<script>
        // {uuid.uuid4()}
        setTimeout(function () {{
            const parent = window.parent;
            const heading = parent.document.getElementById({heading_id!r});
            if (!heading) return;
            const toolbar = parent.document.querySelector('.st-key-gantt_tools');
            if (toolbar) {{
                const top = parseFloat(parent.getComputedStyle(toolbar.parentElement).top) || 0;
                heading.style.scrollMarginBlockStart = (top + toolbar.offsetHeight + 8) + 'px';
            }}
            heading.scrollIntoView({{behavior: 'smooth', block: 'start'}});
        }}, 200);
        </script>""",
        kind="placement_scroll",
    )


def _form_clipboard_payload(*, first_date, mode, duration, extra_dates,
                            project_id, custom_project, employee_ids, color_name,
                            notes, is_general, use_arrival, arrival_time,
                            start_time, end_time, is_cancelled=False, cancel_reason="",
                            support_roles=None, project_details=None, actual_hours=None, periodic_task_id=None,
                            company=""):
    return {
        "first_date": first_date,
        "mode": mode,
        "duration": int(duration),
        "extra_dates": list(extra_dates),
        "project_id": project_id,
        "custom_project": custom_project,
        "employee_ids": list(employee_ids),
        "color": color_name,
        "company": company,
        "notes": notes,
        "support_roles": placement_roles.normalize(support_roles),
        "project_details": placement_details.normalize(project_details),
        "actual_hours": placement_hours.normalize(actual_hours),
        "periodic_task_id": periodic_task_id,
        "is_general": bool(is_general),
        "use_arrival": bool(use_arrival),
        "arrival_time": arrival_time.strftime("%H:%M"),
        "start_time": start_time.strftime("%H:%M"),
        "end_time": end_time.strftime("%H:%M"),
        "is_cancelled": bool(is_cancelled),
        "cancel_reason": cancel_reason or "",
    }


# --- ΦΟΡΜΕΣ ΠΡΟΣΘΗΚΗΣ ΚΑΙ ΕΠΕΞΕΡΓΑΣΙΑΣ ΜΠΑΡΑΣ ---
if not presentation_mode:
    st.divider()
    if is_full_admin:
        col_add, col_edit = st.columns(2)

        with col_add, st.container(key="gantt_new_placement"):
            st.html("""
                <header class="gantt-placement-heading" id="gantt-new-placement">
                    <span class="gantt-placement-icon" aria-hidden="true">+</span>
                    <h3>Νέα Τοποθέτηση</h3>
                </header>
            """)
            if "qa_rc" not in st.session_state:
                st.session_state.qa_rc = 0
            qa_rc = st.session_state.qa_rc
            qa_prefill = st.session_state.get("qa_form_prefill") or {}
            if qa_prefill.get("finder_owner"):
                if st.session_state.pop("scroll_to_proposal", False):
                    _scroll_to_placement_form("gantt-new-placement")
                st.info(f"Πρόταση χωρίς αποθήκευση · Κενό {qa_prefill['finder_gap']} λεπτά · "
                        f"Όριο {qa_prefill['finder_limit']/60:g} ώρες. Έλεγξε τα στοιχεία πριν την καταχώρηση.")
                if st.button("Καθαρισμός πρότασης", key="clear_reverse_placement"):
                    st.session_state.pop("qa_form_prefill", None)
                    st.session_state.qa_rc += 1
                    st.rerun()
            # Keep validation for a pre-existing draft when upgrading an open session.
            text_draft = qa_prefill.get("from_text", False)
            if text_draft:
                st.caption("Πρόχειρο από κείμενο. Έλεγξε τα πεδία και τα ονόματα πριν την καταχώρηση.")
                if qa_prefill["warnings"]:
                    st.warning(" ".join(qa_prefill["warnings"]))

            clipboard = st.session_state.get("gantt_placement_clipboard")
            if st.button(
                "📥 Επικόλληση όλων των στοιχείων",
                key="qa_paste_from_clipboard",
                disabled=not clipboard,
                width="stretch",
                help="Συμπληρώνει τη φόρμα, χωρίς να καταχωρεί εργασίες.",
            ):
                st.session_state["qa_form_prefill"] = dict(clipboard)
                st.session_state["qa_date_mode"] = clipboard.get("mode", GANTT_DATES_CONTINUOUS)
                st.session_state["qa_specific_count"] = max(2, len(clipboard.get("extra_dates", [])) + 1)
                st.session_state.qa_rc += 1
                st.rerun()

            qa_date_mode = st.radio(
                "Τρόπος επιλογής ημερών νέας τοποθέτησης",
                [GANTT_DATES_CONTINUOUS, GANTT_DATES_SPECIFIC],
                horizontal=True,
                key="qa_date_mode",
            )
            qa_specific_count = 1
            if qa_date_mode == GANTT_DATES_SPECIFIC:
                qa_specific_count = st.number_input(
                    "Πόσες συγκεκριμένες ημερομηνίες;",
                    min_value=2, max_value=20, value=2, step=1,
                    key="qa_specific_count",
                )
                st.caption("Συμπλήρωσε την πρώτη ημερομηνία και τις επιπλέον, ακόμη κι αν δεν είναι συνεχόμενες.")

            import project_defaults

            with st.container(key="gantt_quick_add", border=True):
                st.html('<h4 class="gantt-placement-section">Ημερομηνίες</h4>')
                add_date = st.date_input(
                    "Πρώτη ημερομηνία",
                    value=_form_prefill_date(qa_prefill.get("first_date"), None),
                    key=f"qa_date_{qa_rc}",
                )
                duration_days = 1
                extra_add_dates = []
                if qa_date_mode == GANTT_DATES_CONTINUOUS:
                    duration_days = st.number_input(
                        "Διάρκεια (Συνεχόμενες Ημέρες)",
                        min_value=1, max_value=365,
                        value=max(1, min(365, int(qa_prefill.get("duration", 1)))),
                        step=1, key=f"qa_dur_{qa_rc}",
                    )
                else:
                    saved_extra = qa_prefill.get("extra_dates", [])
                    for i in range(int(qa_specific_count) - 1):
                        initial_day = _form_prefill_date(saved_extra[i], None) if i < len(saved_extra) else None
                        extra_add_dates.append(
                            st.date_input(
                                f"{i + 2}η ημερομηνία", value=initial_day,
                                key=f"qa_specific_{qa_rc}_{i}",
                            )
                        )

                st.html('<h4 class="gantt-placement-section">Έργο</h4>')
                project_ids = [p["id"] for p in st.session_state.projects]
                preferred_project_id = qa_prefill.get("project_id")
                proj_choice = st.selectbox(
                    "Επιλογή Έργου (Από Λίστα)",
                    options=project_ids,
                    format_func=utils.get_project_name,
                    index=(project_ids.index(preferred_project_id) if preferred_project_id in project_ids
                           else None if text_draft or (qa_prefill.get("finder_owner") and qa_prefill.get("custom_project")) else 0),
                    key=f"qa_proj_{qa_rc}",
                )
                custom_proj_name = st.text_input(
                    "Ή πληκτρολογήστε Νέο Έργο (Αν συμπληρωθεί, αγνοεί την παραπάνω λίστα)",
                    value=str(qa_prefill.get("custom_project") or ""),
                    key=f"qa_cproj_{qa_rc}",
                )
                chosen_project = next((p for p in st.session_state.projects if p["id"] == proj_choice), None)
                defaults = project_defaults.prefill(chosen_project, config.BASIC_COLORS) if not (
                    qa_prefill or custom_proj_name.strip()
                ) else {}
                fields_key = project_defaults.form_revision(
                    st.session_state, qa_rc, proj_choice if not custom_proj_name.strip() else None, bool(defaults),
                )
                placement_prefill = qa_prefill or defaults
                add_periodic_task = periodic_visits.inputs(
                    key=f"qa_periodic_{qa_rc}", project_id=proj_choice,
                    default=qa_prefill.get("periodic_task_id"),
                )
                add_project_details = placement_details.inputs(
                    key=f"qa_details_{fields_key}", defaults=placement_prefill.get("project_details"),
                    linked_address=periodic_visits.placement_address(
                        add_periodic_task, proj_choice, st.session_state.get("recurring_patterns", []),
                    ),
                )
                st.html('<h4 class="gantt-placement-section">Προσωπικό και ρόλοι</h4>')
                crew_slot = st.container()

                add_support_roles = placement_roles.inputs(
                    key=f"qa_roles_{qa_rc}", defaults=qa_prefill.get("support_roles")
                )
                add_actual_hours = placement_hours.inputs(
                    key=f"qa_actual_hours_{qa_rc}", default=qa_prefill.get("actual_hours")
                )

                c_color, c_notes = st.columns(2)
                with c_color:
                    color_choice = st.selectbox(
                        "Χρώμα Μπάρας", options=list(config.BASIC_COLORS.keys()),
                        index=(list(config.BASIC_COLORS.keys()).index(placement_prefill["color"])
                               if placement_prefill.get("color") in config.BASIC_COLORS else 0),
                        key=f"qa_color_{fields_key}",
                    )
                with c_notes:
                    add_notes = st.text_input(
                        "Παρατηρήσεις (Προαιρετικό)",
                        value=str(placement_prefill.get("notes") or ""),
                        key=f"qa_notes_{fields_key}",
                    )

                add_company_choice = placement_company.inputs(
                    key=f"qa_company_{qa_rc}", allow_periodic_default=True,
                    default=qa_prefill.get("company", placement_company.FROM_PERIODIC_TASK),
                )
                add_company = placement_company.for_placement(
                    add_company_choice, config.BASIC_COLORS[color_choice], add_periodic_task,
                    st.session_state.get("recurring_patterns", []),
                )
                is_general = st.checkbox(
                    "Γενικός", value=bool(qa_prefill.get("is_general", False)),
                    key=f"qa_general_{qa_rc}",
                )

                st.html('<h4 class="gantt-placement-section">Ωράριο</h4>')
                c_arr, c_start, c_end = st.columns(3)
                with c_arr:
                    use_arr = st.checkbox(
                        "Προσέλευση;", value=bool(qa_prefill.get("use_arrival", False)),
                        key=f"chk_arr_{qa_rc}",
                    )
                    t_arrival = st.time_input(
                        "Ώρα Προσέλευσης", value=_form_time(qa_prefill.get("arrival_time"), "08:00"),
                        key=f"qa_arrival_{qa_rc}",
                    )
                with c_start:
                    t_start = st.time_input(
                        "Έναρξη", value=(None if text_draft and not qa_prefill.get("start_time")
                                         else _form_time(placement_prefill.get("start_time"), "09:00")),
                        key=f"qa_start_{fields_key}",
                    )
                with c_end:
                    t_end = st.time_input(
                        "Λήξη", value=(None if text_draft and not qa_prefill.get("end_time")
                                       else _form_time(placement_prefill.get("end_time"), "17:00")),
                        key=f"qa_end_{fields_key}",
                    )

                profile = project_defaults.profile(chosen_project) if defaults else {}
                suggested_ids = ()
                with crew_slot:
                    if profile.get("employee_ids"):
                        try:
                            dates = (_gantt_target_dates(add_date, qa_date_mode, duration_days, extra_add_dates)
                                     if add_date is not None else [])
                        except ValueError:
                            dates = []
                        emp_choices, suggested_ids = project_defaults.crew_picker(
                            utils.supabase, profile, active_employee_ids, dates, t_start, t_end,
                            f"qa_emps_{fields_key}", utils.get_employee_name,
                        )
                    else:
                        emp_choices = st.multiselect(
                            "Προσωπικό (Προαιρετικό - Μόνο Ενεργοί)", options=active_employee_ids,
                            default=[eid for eid in qa_prefill.get("employee_ids", []) if eid in active_employee_ids],
                            format_func=utils.get_employee_name, key=f"qa_emps_{fields_key}",
                        )
                add_confirmation = placement_confirmation.inputs(key=f"qa_customer_{qa_rc}")
                c_add_save, c_add_copy = st.columns(2)
                with c_add_save:
                    submit_new = st.button("✅ Καταχώρηση", width="stretch", key=f"qa_submit_{qa_rc}")
                with c_add_copy:
                    copy_new = st.button("📋 Αντιγραφή στοιχείων", width="stretch", key=f"qa_copy_{qa_rc}")
                add_spacing_key = f"desktop_add_{qa_rc}"
                spacing_review = st.session_state.get("periodic_spacing_review")
                add_spacing_override = False
                if spacing_review and spacing_review[0] == add_spacing_key:
                    st.warning("\n\n".join(spacing_review[1]))
                    add_spacing_override = st.button("Αποθήκευση με απόκλιση", key=add_spacing_key + "_save")

                times_ready = t_start is not None and t_end is not None
                if copy_new and not times_ready:
                    st.error("Συμπλήρωσε τις ώρες έναρξης και λήξης.")
                elif copy_new:
                    _save_placement_clipboard(_form_clipboard_payload(
                        first_date=add_date, mode=qa_date_mode,
                        duration=duration_days, extra_dates=extra_add_dates,
                        project_id=proj_choice, custom_project=custom_proj_name,
                        employee_ids=emp_choices, color_name=color_choice,
                        notes=add_notes, is_general=is_general,
                        support_roles=add_support_roles,
                        project_details=add_project_details,
                        actual_hours=add_actual_hours,
                        periodic_task_id=add_periodic_task, company=add_company_choice,
                        use_arrival=use_arr, arrival_time=t_arrival,
                        start_time=t_start, end_time=t_end,
                    ))

                save_requested = submit_new or add_spacing_override
                if save_requested:
                    placement_receipt.clear("desktop")
                    if add_date is None:
                        st.error("Επίλεξε την πρώτη ημερομηνία πριν από την καταχώρηση.")
                    elif not times_ready:
                        st.error("Συμπλήρωσε τις ώρες έναρξης και λήξης.")

                if save_requested and add_date is not None and times_ready:
                    str_arrival = t_arrival.strftime("%H:%M") if use_arr else ""
                    str_start = t_start.strftime("%H:%M")
                    str_end = t_end.strftime("%H:%M")

                    try:
                        new_target_dates = _gantt_target_dates(
                            add_date, qa_date_mode, duration_days, extra_add_dates
                        )
                    except ValueError as exc:
                        st.error(str(exc))
                        new_target_dates = []

                    if not proj_choice and not custom_proj_name.strip():
                        st.error("Επίλεξε έργο από τη λίστα ή πληκτρολόγησε νέο έργο.")
                    elif str_start >= str_end:
                        st.error("Η ώρα λήξης πρέπει να είναι μετά την ώρα έναρξης.")
                    elif not new_target_dates:
                        pass  # Η επιλογή ημερομηνιών απέτυχε: δεν γίνεται αποθήκευση.
                    else:
                        emps_to_process = emp_choices if emp_choices else [""]
                        new_assigns = []
                        pending_new_project = None

                        if custom_proj_name.strip():
                            c_name = custom_proj_name.strip()
                            existing_p = next(
                                (p for p in st.session_state.projects if p["name"].strip().lower() == c_name.lower()),
                                None,
                            )
                            if existing_p:
                                final_proj_id = existing_p["id"]
                            else:
                                final_proj_id = str(uuid.uuid4())
                                new_p = {"id": final_proj_id, "name": c_name, "color": config.BASIC_COLORS[color_choice]}
                                pending_new_project = new_p
                        else:
                            final_proj_id = proj_choice

                        try:
                            visit_links = periodic_visits.links_for_dates(
                                add_periodic_task, final_proj_id,
                                st.session_state.get("recurring_patterns", []), new_target_dates,
                            )
                        except ValueError as exc:
                            st.error(str(exc))
                            st.stop()
                        add_project_details = placement_details.with_address(
                            add_project_details, periodic_visits.placement_address(
                                add_periodic_task, final_proj_id, st.session_state.get("recurring_patterns", []),
                            ),
                        )
                        for current_assign_date in new_target_dates:
                            valid_assignments = []

                            valid_assignments = [
                                {"eid": eid, "start": str_start, "end": str_end, "msg": "",
                                 "emp_name": utils.get_employee_name(eid) if eid else ""}
                                for eid in emps_to_process
                            ]

                            for va in valid_assignments:
                                if va["msg"] == "Allowed Overlap":
                                    st.toast(
                                        f"ℹ️ Επιτράπηκε επικάλυψη ωραρίου για τον/την {va['emp_name']} στις {current_assign_date.strftime('%d/%m')}.",
                                        icon="ℹ️",
                                    )

                                c_notes = add_notes
                                if va["msg"] and va["msg"] != "Allowed Overlap":
                                    c_notes = f"{add_notes} {va['msg']}".strip()

                                new_assign = {
                                    "id": str(uuid.uuid4()),
                                    "employeeId": va["eid"],
                                    "projectId": final_proj_id,
                                    "date": current_assign_date,
                                    "arrivalTime": str_arrival,
                                    "startTime": va["start"],
                                    "endTime": va["end"],
                                    "colorName": color_choice,
                                    "colorHex": config.BASIC_COLORS[color_choice],
                                    "notes": periodic_visits.combine_notes(
                                        placement_hours.combine_notes(
                                            placement_details.combine_notes(
                                                placement_roles.combine_notes(c_notes, add_support_roles), add_project_details
                                            ), add_actual_hours
                                        ), visit_links[current_assign_date]
                                    ),
                                    "is_cancelled": False,
                                    "cancel_reason": "",
                                    "recurring_id": None,
                                    "is_general": bool(is_general),
                                }
                                new_assign["notes"] = placement_confirmation.combine_notes(new_assign["notes"], add_confirmation)
                                new_assign["notes"] = placement_company.combine_notes(new_assign["notes"], add_company)
                                new_assigns.append(new_assign)

                        periodic_visits.confirm_spacing([], new_assigns, add_spacing_key, override=add_spacing_override)
                        validation = {}
                        if qa_prefill.get("finder_owner"):
                            from functools import partial
                            from reverse_schedule import validate_draft
                            validation["extra_validation"] = partial(validate_draft, utils.supabase, qa_prefill)
                        elif suggested_ids:
                            from functools import partial
                            validation["extra_validation"] = partial(project_defaults.verify_suggested, suggested_ids)
                        saved = utils.save_assignment_batch([], new_assigns, project=pending_new_project, **validation)
                        if saved is not None:
                            project_name = pending_new_project["name"] if pending_new_project else utils.get_project_name(final_proj_id)
                            placement_receipt.remember("desktop", project_name, saved)
                            utils.mark_data_changed()

                            st.session_state.qa_rc += 1
                            st.session_state.pop("qa_form_prefill", None)
                            clear_bar_selection()
                            st.session_state.skip_remote_sync_once = True
                            st.rerun()
                        else:
                            st.error("Δεν έγινε αποθήκευση στη βάση. Δοκιμάστε ξανά ή πατήστε Άμεση Ανανέωση πριν ξανακαταχωρήσετε.")

            placement_receipt.render("desktop", open_search_result)

        with col_edit, st.container(key="gantt_edit_placement"):
            st.html("""
                <header class="gantt-placement-heading" id="gantt-edit-placement">
                    <span class="gantt-placement-icon" aria-hidden="true">✎</span>
                    <h3>Επεξεργασία Μπάρας της Εβδομάδας</h3>
                </header>
            """)

            if st.session_state.get("trigger_scroll"):
                _scroll_to_placement_form("gantt-edit-placement")
                st.session_state.trigger_scroll = False

            if not wk_groups:
                st.info("Δεν υπάρχουν μπάρες για επεξεργασία αυτή την εβδομάδα.")
            else:
                group_keys = list(wk_groups.keys())
                group_keys.sort(key=lambda k: (wk_groups[k]["Date"], wk_groups[k]["StartTime"]))

                if st.session_state.get("reset_edit_bar_select_next_run"):
                    st.session_state.edit_bar_select_widget = ""
                    st.session_state.reset_edit_bar_select_next_run = False

                options_for_select = [""] + group_keys
                if st.session_state.edit_bar_select_widget not in options_for_select:
                    st.session_state.edit_bar_select_widget = ""

                selected_key = st.selectbox(
                    "Επιλέξτε Μπάρα (Ημέρα & Έργο)",
                    options=options_for_select,
                    key="edit_bar_select_widget",
                    format_func=lambda x: "Επιλέξτε..." if x == "" else f"{wk_groups[x]['Date'].strftime('%d/%m')} - {wk_groups[x].get('ProjectDisplay', wk_groups[x]['Project'])} ({wk_groups[x]['StartTime']}-{wk_groups[x]['EndTime']})",
                )

                if selected_key == "" and st.session_state.clicked_key is not None:
                    clear_bar_selection()
                    st.rerun()

                if selected_key != "" and selected_key != st.session_state.clicked_key:
                    st.session_state.clicked_key = selected_key
                    st.session_state.trigger_scroll = True
                    st.session_state.skip_remote_sync_once = True
                    st.session_state.pop("edit_form_prefill", None)
                    st.rerun()

                if selected_key != "":
                    target_group = wk_groups[selected_key]
                    edit_clip = st.session_state.get("gantt_placement_clipboard")
                    if st.button(
                        "📥 Επικόλληση όλων των στοιχείων",
                        key="edit_paste_from_clipboard", disabled=not edit_clip,
                        width="stretch",
                        help="Συμπληρώνει τη φόρμα επεξεργασίας χωρίς αποθήκευση.",
                    ):
                        st.session_state["edit_form_prefill"] = dict(edit_clip)
                        st.session_state["edit_form_revision"] = st.session_state.get("edit_form_revision", 0) + 1
                        st.rerun()
                    edit_prefill = st.session_state.get("edit_form_prefill") or {}
                    # Η επεξεργασία μπάρας αφορά αποκλειστικά μία ημερομηνία.
                    edit_form_revision = st.session_state.get("edit_form_revision", 0)
                    edit_key = hashlib.sha1(selected_key.encode("utf-8")).hexdigest()[:12]
                    edit_key = f"{edit_key}_{edit_form_revision}"
                    placement_confirmation.render_confirm_button(
                        target_group, utils.save_assignment_batch, clear_bar_selection,
                        key=f"confirm_customer_{edit_key}",
                    )
                    st.html('<h4 class="gantt-placement-section">⚡ Γρήγορη Μετακίνηση</h4>')
                    move_spacing_key = f"desktop_move_{edit_key}"
                    move_spacing_override = periodic_visits.spacing_review_control(move_spacing_key, in_form=False)
                    qm_c1, qm_c2, qm_c3, qm_c4 = st.columns(4)
                    move_m_day = qm_c1.button("⬅️ -1 Μέρα", width="stretch")
                    move_p_day = qm_c2.button("➡️ +1 Μέρα", width="stretch")
                    move_m_hour = qm_c3.button("🔼 -1 Ώρα", width="stretch")
                    move_p_hour = qm_c4.button("🔽 +1 Ώρα", width="stretch")

                    if any([move_m_day, move_p_day, move_m_hour, move_p_hour]):
                        delta_days = -1 if move_m_day else (1 if move_p_day else 0)
                        delta_hours = -1 if move_m_hour else (1 if move_p_hour else 0)
                        has_error = False
                        new_assigns, old_assigns = [], []

                        for a_id in target_group["AssignmentIds"]:
                            orig_a = next((a for a in st.session_state.assignments if a["id"] == a_id), None)
                            if not orig_a:
                                continue

                            new_a = dict(orig_a)
                            if delta_days != 0:
                                new_a["date"] = orig_a["date"] + timedelta(days=delta_days)
                            if delta_hours != 0:
                                dummy_date = datetime(2000, 1, 1)
                                s_dt = datetime.combine(dummy_date, datetime.strptime(str(orig_a["startTime"])[:5], "%H:%M").time())
                                e_dt = datetime.combine(dummy_date, datetime.strptime(str(orig_a["endTime"])[:5], "%H:%M").time())
                                new_s_dt = s_dt + timedelta(hours=delta_hours)
                                new_e_dt = e_dt + timedelta(hours=delta_hours)
                                if new_s_dt.date() != dummy_date.date() or new_e_dt.date() != dummy_date.date():
                                    st.error("Η αλλαγή ώρας ξεπερνάει τα όρια της ημέρας.")
                                    has_error = True
                                    break
                                new_a["startTime"] = new_s_dt.strftime("%H:%M")
                                new_a["endTime"] = new_e_dt.strftime("%H:%M")
                                if orig_a.get("arrivalTime"):
                                    arr_dt = datetime.combine(dummy_date, datetime.strptime(str(orig_a["arrivalTime"])[:5], "%H:%M").time())
                                    new_arr_dt = arr_dt + timedelta(hours=delta_hours)
                                    if new_arr_dt.date() != dummy_date.date():
                                        st.error("Η αλλαγή ώρας προσέλευσης ξεπερνάει τα όρια της ημέρας.")
                                        has_error = True
                                        break
                                    new_a["arrivalTime"] = new_arr_dt.strftime("%H:%M")

                            old_assigns.append(orig_a)
                            new_assigns.append(new_a)

                        if not has_error and old_assigns:
                            periodic_visits.confirm_spacing(
                                old_assigns, new_assigns, move_spacing_key, override=move_spacing_override,
                            )
                            moved = utils.save_assignment_batch(old_assigns, new_assigns)
                            if moved is None:
                                st.stop()
                            clear_bar_selection()
                            if delta_hours and moved:
                                st.session_state.pop("edit_form_prefill", None)
                                st.session_state.gantt_search_target = (target_group["Date"], str(moved[0]["id"]))
                                st.session_state.gantt_search_pending = True
                            st.rerun()

                    with st.form(f"quick_edit_{edit_key}"):
                        st.html('<h4 class="gantt-placement-section">Ημερομηνία και έργο</h4>')
                        edit_date = st.date_input(
                            "Αλλαγή Ημερομηνίας",
                            value=_form_prefill_date(edit_prefill.get("first_date"), target_group["Date"]),
                            key=f"edit_date_{edit_key}",
                        )
                        proj_ids = [p["id"] for p in st.session_state.projects]
                        default_proj_idx = proj_ids.index(target_group["ProjectId"]) if target_group["ProjectId"] in proj_ids else 0
                        edit_proj = st.selectbox(
                            "Αλλαγή Έργου (Από Λίστα)",
                            options=proj_ids,
                            index=(
                                proj_ids.index(edit_prefill["project_id"])
                                if edit_prefill.get("project_id") in proj_ids else default_proj_idx
                            ),
                            format_func=utils.get_project_name,
                            key=f"edit_proj_{edit_key}",
                        )
                        edit_custom_proj_name = st.text_input(
                            "Ή πληκτρολογήστε Νέο Έργο (προαιρετικό)",
                            value=str(edit_prefill.get("custom_project") or ""),
                            key=f"edit_custom_project_{edit_key}",
                        )

                        _, target_project_details = placement_details.split_notes(
                            target_group.get("Notes_Raw") or target_group.get("Notes", "")
                        )
                        target_project_details = target_group.get("ProjectDetails", target_project_details)
                        target_visit_link = periodic_visits.split_notes(target_group.get("Notes_Raw", ""))[1]
                        target_periodic_task = target_visit_link['task_id'] if target_visit_link else None
                        edit_periodic_task = periodic_visits.inputs(
                            key=f"edit_periodic_{edit_key}", project_id=edit_proj,
                            default=edit_prefill.get("periodic_task_id", target_periodic_task),
                        )
                        edit_project_details = placement_details.inputs(
                            key=f"edit_details_{edit_key}",
                            defaults=(edit_prefill.get("project_details") if edit_prefill else target_project_details),
                            linked_address=periodic_visits.placement_address(
                                edit_periodic_task, edit_proj, st.session_state.get("recurring_patterns", []),
                            ),
                        )

                        # Μόνο οι πραγματικά τοποθετημένοι υπάλληλοι μπαίνουν ως προεπιλογή.
                        # Όσοι αναφέρονται μέσα σε notes τύπου [Άδεια: ...] / [Εμπλοκή: ...]
                        # μπαίνουν μόνο ως διαθέσιμες επιλογές, όχι ως ήδη επιλεγμένοι.
                        valid_emp_ids = normalize_id_list(
                            target_group.get("ScheduledEmployeeIds", target_group["EmployeeIds"])
                        )
                        note_emp_ids = []

                        for note in target_group.get("Notes_List", []):
                            matches = re.findall(r"\[(?:Άδεια|Εμπλοκή):\s*(.*?)\]", note)
                            for match in matches:
                                name_to_find = match.strip()
                                for emp in st.session_state.employees:
                                    if emp["name"].strip() == name_to_find:
                                        if emp["id"] not in note_emp_ids:
                                            note_emp_ids.append(emp["id"])
                                        break

                        edit_options = normalize_id_list(active_employee_ids + valid_emp_ids + note_emp_ids)
                        pasted_emp_ids = [
                            eid for eid in edit_prefill.get("employee_ids", []) if eid in edit_options
                        ]
                        st.html('<h4 class="gantt-placement-section">Προσωπικό και ρόλοι</h4>')
                        edit_emps = st.multiselect(
                            "Αλλαγή Προσωπικού (Προαιρετικό)",
                            options=edit_options,
                            default=(pasted_emp_ids if edit_prefill else valid_emp_ids),
                            format_func=utils.get_employee_name,
                            key=f"edit_emps_{edit_key}",
                        )

                        target_free_notes, target_support_roles = placement_roles.split_notes(
                            target_group.get("Notes", "")
                        )
                        target_support_roles = target_group.get("SupportRoles", target_support_roles)
                        target_free_notes, _ = placement_details.split_notes(target_free_notes)
                        target_free_notes, _ = placement_hours.split_notes(target_free_notes)
                        target_free_notes, _ = periodic_visits.split_notes(target_free_notes)
                        target_actual_hours = target_group.get("ActualHours")
                        edit_actual_hours = placement_hours.inputs(
                            key=f"edit_actual_hours_{edit_key}",
                            default=(edit_prefill.get("actual_hours") if edit_prefill else target_actual_hours),
                        )
                        edit_support_roles = placement_roles.inputs(
                            key=f"edit_roles_{edit_key}",
                            defaults=(edit_prefill.get("support_roles") if edit_prefill else target_support_roles),
                        )

                        st.html('<h4 class="gantt-placement-section">Χρώμα, παρατηρήσεις και εταιρεία</h4>')
                        e_color_col, e_notes_col = st.columns(2)
                        with e_color_col:
                            default_color_idx = list(config.BASIC_COLORS.keys()).index(target_group["ColorName"]) if target_group["ColorName"] in config.BASIC_COLORS else 0
                            edit_color = st.selectbox(
                                "Αλλαγή Χρώματος", options=list(config.BASIC_COLORS.keys()),
                                index=(list(config.BASIC_COLORS.keys()).index(edit_prefill["color"])
                                       if edit_prefill.get("color") in config.BASIC_COLORS else default_color_idx),
                                key=f"edit_color_{edit_key}",
                            )
                        with e_notes_col:
                            target_clean_note = clean_conflict_leave_notes(target_free_notes)
                            edit_notes = st.text_input(
                                "Παρατηρήσεις (Προαιρετικό)",
                                value=str(edit_prefill.get("notes", target_clean_note)),
                                key=f"edit_notes_{edit_key}",
                            )

                        target_company = target_group.get("Company", "")
                        edit_company_choice = placement_company.inputs(
                            key=f"edit_company_{edit_key}", allow_periodic_default=True,
                            default=edit_prefill.get("company", target_company),
                        )
                        edit_company = placement_company.for_placement(
                            edit_company_choice, config.BASIC_COLORS[edit_color], edit_periodic_task,
                            st.session_state.get("recurring_patterns", []),
                        )
                        st.html('<h4 class="gantt-placement-section">Ωράριο</h4>')
                        e_arr, e_start, e_end = st.columns(3)
                        existing_arr = target_group.get("ArrivalTime", "")
                        with e_arr:
                            use_arr_edit = st.checkbox(
                                "Με Προσέλευση", value=bool(edit_prefill.get("use_arrival", bool(existing_arr))),
                                key=f"edit_use_arr_{edit_key}",
                            )
                            def_arr = _form_time(existing_arr or target_group["StartTime"])
                            new_t_arrival = st.time_input(
                                "Ώρα Προσ.", value=_form_time(edit_prefill.get("arrival_time"), def_arr.strftime("%H:%M")),
                                key=f"edit_arrival_{edit_key}",
                            )
                        with e_start:
                            new_t_start = st.time_input(
                                "Νέα Έναρξη", value=_form_time(edit_prefill.get("start_time"), target_group["StartTime"]),
                                key=f"edit_start_{edit_key}",
                            )
                        with e_end:
                            new_t_end = st.time_input(
                                "Νέα Λήξη", value=_form_time(edit_prefill.get("end_time"), target_group["EndTime"]),
                                key=f"edit_end_{edit_key}",
                            )

                        st.markdown("---")
                        e_is_general = st.checkbox(
                            "Γενικός",
                            value=bool(edit_prefill.get("is_general", target_group.get("IsGeneral", False))),
                            key=f"edit_is_general_{edit_key}",
                        )

                        st.html('<h4 class="gantt-placement-section">🛑 Ακύρωση / Διαγραφή Βάρδιας (Διαγράμμιση)</h4>')
                        c_canc1, c_canc2 = st.columns([1, 2])
                        with c_canc1:
                            e_is_cancelled = st.checkbox(
                                "Επισήμανση ως Ακυρωμένη",
                                value=bool(edit_prefill.get("is_cancelled", target_group.get("is_cancelled", False))),
                                key=f"edit_is_cancelled_{edit_key}",
                            )
                        with c_canc2:
                            e_cancel_reason = st.text_input(
                                "Λόγος Ακύρωσης (Συμπληρώστε αν ακυρώνετε)",
                                value=str(edit_prefill.get("cancel_reason", target_group.get("cancel_reason", "")) or ""),
                                key=f"edit_cancel_reason_{edit_key}",
                            )

                        st.html('<h4 class="gantt-placement-section">Επιβεβαίωση πελάτη</h4>')
                        target_confirmation = target_group.get("CustomerConfirmation")
                        edit_confirmation = placement_confirmation.inputs(
                            key=f"edit_customer_{edit_key}", default=target_confirmation,
                        )
                        if e_is_cancelled:
                            edit_confirmation = None

                        col_btn1, col_btn2, col_btn3 = st.columns(3)
                        with col_btn1:
                            save_edit = st.form_submit_button("💾 Αποθήκευση", width="stretch")
                        with col_btn2:
                            del_edit = st.form_submit_button("🗑️ Οριστική Διαγραφή", width="stretch")
                        with col_btn3:
                            copy_edit = st.form_submit_button("📋 Αντιγραφή στοιχείων", width="stretch")
                        edit_spacing_key = f"desktop_edit_{edit_key}"
                        edit_spacing_override = periodic_visits.spacing_review_control(edit_spacing_key)

                        if copy_edit:
                            _save_placement_clipboard(_form_clipboard_payload(
                                first_date=edit_date, mode=GANTT_DATES_CONTINUOUS,
                                duration=1, extra_dates=[],
                                project_id=edit_proj, custom_project=edit_custom_proj_name,
                                employee_ids=edit_emps, color_name=edit_color,
                                notes=edit_notes, is_general=e_is_general,
                                support_roles=edit_support_roles,
                                project_details=edit_project_details,
                                actual_hours=edit_actual_hours,
                                periodic_task_id=edit_periodic_task, company=edit_company_choice,
                                use_arrival=use_arr_edit, arrival_time=new_t_arrival,
                                start_time=new_t_start, end_time=new_t_end,
                                is_cancelled=e_is_cancelled, cancel_reason=e_cancel_reason,
                            ))

                        if del_edit:
                            old_assigns = [a for a in st.session_state.assignments if a["id"] in target_group["AssignmentIds"]]
                            if utils.db_delete_in("assignments", "id", target_group["AssignmentIds"], deleted_records=old_assigns):
                                st.session_state.assignments = [a for a in st.session_state.assignments if a["id"] not in target_group["AssignmentIds"]]
                                clear_bar_selection()
                                st.rerun()

                        if save_edit or edit_spacing_override:
                            str_arrival = new_t_arrival.strftime("%H:%M") if use_arr_edit else ""
                            str_start = new_t_start.strftime("%H:%M")
                            str_end = new_t_end.strftime("%H:%M")
                            edit_target_dates = [edit_date]

                            was_overnight = target_group["EndTime"] < target_group["StartTime"]
                            if str_start == str_end or (str_start > str_end and not was_overnight):
                                st.error("Η ώρα λήξης πρέπει να είναι μετά την ώρα έναρξης.")
                                st.stop()
                            # Resolve project before calculating anything; don't create it until
                            # all dates/employees have passed the blocking validation.
                            pending_new_project = None
                            if edit_custom_proj_name.strip():
                                c_name = edit_custom_proj_name.strip()
                                existing_p = next(
                                    (p for p in st.session_state.projects
                                     if p["name"].strip().lower() == c_name.lower()), None
                                )
                                if existing_p:
                                    final_edit_proj_id = existing_p["id"]
                                else:
                                    final_edit_proj_id = str(uuid.uuid4())
                                    pending_new_project = {
                                        "id": final_edit_proj_id, "name": c_name,
                                        "color": config.BASIC_COLORS[edit_color]
                                    }
                            else:
                                final_edit_proj_id = edit_proj

                            selected_emp_ids = normalize_id_list(edit_emps)
                            original_emp_ids = normalize_id_list(valid_emp_ids)
                            normalized_cancel_reason = e_cancel_reason if e_is_cancelled else ""
                            target_cancel_reason = (
                                target_group.get("cancel_reason", "")
                                if target_group.get("is_cancelled", False) else ""
                            )
                            # A merged bar can have distinct notes and metadata per worker.
                            same_non_time_fields = (
                                len(edit_target_dates) == 1
                                and not edit_custom_proj_name.strip()
                                and edit_date == target_group["Date"]
                                and final_edit_proj_id == target_group["ProjectId"]
                                and edit_color == target_group["ColorName"]
                                and edit_company == target_company
                                and edit_notes == target_clean_note
                                and placement_roles.normalize(edit_support_roles) == placement_roles.normalize(target_support_roles)
                                and placement_details.normalize(edit_project_details) == placement_details.normalize(target_project_details)
                                and edit_actual_hours == target_actual_hours
                                and edit_periodic_task == target_periodic_task
                                and edit_confirmation == target_confirmation
                                and bool(e_is_cancelled) == bool(target_group.get("is_cancelled", False))
                                and normalized_cancel_reason == target_cancel_reason
                                and bool(e_is_general) == bool(target_group.get("IsGeneral", False))
                                and selected_emp_ids == original_emp_ids
                            )
                            arrival_changed = str_arrival != str(target_group.get("ArrivalTime") or "")[:5]
                            if (same_non_time_fields and not arrival_changed
                                    and str_start == str(target_group["StartTime"])[:5]
                                    and str_end == str(target_group["EndTime"])[:5]):
                                clear_bar_selection()
                                st.rerun()

                            original_ids = list(target_group["AssignmentIds"])
                            old_assigns = [
                                dict(a) for a in st.session_state.assignments
                                if a.get("id") in original_ids
                            ]
                            if not old_assigns or len(old_assigns) != len(original_ids):
                                st.error("Η αρχική μπάρα έχει αλλάξει. Κάνε ανανέωση πριν από αποθήκευση.")
                                st.stop()

                            if same_non_time_fields:
                                times = {"startTime": str_start, "endTime": str_end}
                                if arrival_changed:
                                    times["arrivalTime"] = str_arrival
                                new_assigns = [{**row, **times} for row in old_assigns]
                                periodic_visits.confirm_spacing(
                                    old_assigns, new_assigns, edit_spacing_key, override=edit_spacing_override,
                                )
                                saved = utils.save_assignment_batch(old_assigns, new_assigns, keep_worker_ids=True)
                                if saved is None:
                                    st.stop()
                                st.session_state.pop("edit_form_prefill", None)
                                st.session_state.skip_remote_sync_once = True
                                clear_bar_selection()
                                st.session_state.gantt_search_target = (edit_date, str(saved[0]["id"]))
                                st.session_state.gantt_search_pending = True
                                st.rerun()

                            worker_hours = {}
                            if target_group.get("IsStadium") and edit_actual_hours == target_actual_hours:
                                worker_hours = {
                                    a.get("employeeId"): placement_hours.split_notes(a.get("notes"))[1]
                                    for a in old_assigns
                                }
                            target_recurring_id = target_group.get("RecurringId")
                            try:
                                visit_links = periodic_visits.links_for_dates(
                                    edit_periodic_task, final_edit_proj_id,
                                    st.session_state.get("recurring_patterns", []), edit_target_dates, target_visit_link,
                                )
                            except ValueError as exc:
                                st.error(str(exc))
                                st.stop()
                            edit_project_details = placement_details.with_address(
                                edit_project_details, periodic_visits.placement_address(
                                    edit_periodic_task, final_edit_proj_id, st.session_state.get("recurring_patterns", []),
                                ),
                            )
                            new_assigns = []
                            has_blocking_error = False
                            emps_to_process = selected_emp_ids if selected_emp_ids else [""]
                            for current_edit_date in edit_target_dates:
                                for eid in emps_to_process:
                                    adj_start, adj_end, msg = str_start, str_end, ""
                                    c_notes = preserve_context_notes(
                                        target_group.get("Notes", ""), edit_notes
                                    )
                                    if msg and msg != "Allowed Overlap":
                                        c_notes = f"{c_notes} {msg}".strip()

                                    new_assignment = {
                                        "id": str(uuid.uuid4()),
                                        "employeeId": eid,
                                        "projectId": final_edit_proj_id,
                                        "date": current_edit_date,
                                        "arrivalTime": str_arrival,
                                        "startTime": adj_start,
                                        "endTime": adj_end,
                                        "colorName": edit_color,
                                        "colorHex": config.BASIC_COLORS[edit_color],
                                        "notes": periodic_visits.combine_notes(
                                            placement_hours.combine_notes(
                                                placement_details.combine_notes(
                                                    placement_roles.combine_notes(c_notes, edit_support_roles), edit_project_details
                                                ), worker_hours.get(eid, edit_actual_hours)
                                            ), visit_links[current_edit_date]
                                        ),
                                        "is_cancelled": e_is_cancelled,
                                        "cancel_reason": normalized_cancel_reason,
                                        # Additional dates are independent placements, not
                                        # changes to the recurring series/template.
                                        "recurring_id": (
                                            target_recurring_id if current_edit_date == edit_date else None
                                        ),
                                        "is_general": bool(e_is_general),
                                    }
                                    if current_edit_date == edit_date and target_group.get("LinkedVisit"):
                                        new_assignment["visit_link"] = target_group["LinkedVisit"]
                                    new_assignment["notes"] = placement_confirmation.combine_notes(
                                        new_assignment["notes"], edit_confirmation,
                                    )
                                    new_assignment["notes"] = placement_company.combine_notes(
                                        new_assignment["notes"], edit_company,
                                    )
                                    if (target_group.get("MatchOpponent") and current_edit_date == target_group["Date"]
                                            and final_edit_proj_id == target_group["ProjectId"]):
                                        new_assignment["notes"] = placement_details.with_match_link(
                                            new_assignment["notes"], target_group["MatchOpponent"],
                                        )
                                    new_assigns.append(new_assignment)
                                if has_blocking_error:
                                    break

                            if has_blocking_error:
                                st.stop()
                            if not utils.supabase:
                                st.error("Απαιτείται σύνδεση στη Supabase για ασφαλή αποθήκευση.")
                                st.stop()

                            periodic_visits.confirm_spacing(
                                old_assigns, new_assigns, edit_spacing_key, override=edit_spacing_override,
                            )
                            saved = utils.save_assignment_batch(
                                old_assigns, new_assigns, project=pending_new_project,
                                keep_worker_ids=True,
                            )
                            if saved is None:
                                st.stop()
                            new_assigns = saved
                            st.session_state.pop("edit_form_prefill", None)
                            # Local data already has the confirmed replacement rows.
                            # Do not force a full employees/projects/assignments reload.
                            st.session_state.skip_remote_sync_once = True
                            st.success(f"Αποθηκεύτηκαν {len(new_assigns)} τοποθετήσεις σε {len(edit_target_dates)} ημερομηνίες.")
                            clear_bar_selection()
                            st.rerun()

