"""Live desktop and mobile Gantt charts and their exports."""

import hashlib
from datetime import timedelta

import streamlit as st
from st_click_detector import click_detector

import database
import gantt_bar_delete
import gantt_engine
import gantt_excel_export
import gantt_export
import gantt_filters
import gantt_html
import gantt_history
import gantt_live_sync
import gantt_notes
import gantt_search
import placement_confirmation
import stadium_tracking
import utils
from gantt_helpers import assignment_color, get_local_today


def _refresh():
    previous_sync = st.session_state.get("last_sync_time")
    database.sync_data_incremental(silent=True)
    if st.session_state.get("last_sync_time") != previous_sync:
        utils.rebuild_schedule_indexes()


def _stadium_absences(start_of_week, assignments):
    state = st.session_state
    if utils.supabase is None or not any(
        row.get("employeeId") and stadium_tracking.is_yellow_bar({
            "ColorHex": assignment_color(row, state.proj_map.get(row.get("projectId"))),
        })
        for offset in range(7)
        for row in assignments.get(start_of_week + timedelta(days=offset), ())
    ):
        return frozenset()

    key = (start_of_week, state.get("local_gantt_version", 0))
    cached = state.get("gantt_stadium_absences")
    if cached is not None and cached[0] == key:
        return cached[1]

    try:
        rows = stadium_tracking.period_rows(
            utils.supabase, "stadium_attendance", ("work_date", "assignment_id", "employee_id", "project_id"),
            "work_date", start_of_week, start_of_week + timedelta(days=7),
        )
    except Exception as exc:
        if getattr(exc, "code", "") not in ("PGRST205", "42P01"):
            st.warning("Δεν φορτώθηκαν οι απουσίες του γηπέδου για αυτή την εβδομάδα.")
        return frozenset()

    absent = frozenset(stadium_tracking.attendance_key(row) for row in rows if row.get("did_work") is False)
    state.gantt_stadium_absences = (key, absent)
    return absent


def week_data(start_of_week, zoom_factor, visible_project_ids, search_target, *,
              presentation_mode=False):
    state = st.session_state
    assignments = gantt_filters.apply_recurring_project_visibility_filter(
        state.assignments_by_date, visible_project_ids,
    )
    assignments = gantt_search.reveal_search_project(
        assignments, state.assignments_by_date, search_target,
    )
    _, groups, export_data = gantt_engine.generate_gantt_chart(
        start_of_week, zoom_factor, presentation_mode, state.get("local_gantt_version", 0),
        assignments, state.leaves, state.employees, state.projects,
        state.emp_map, state.proj_map,
        stadium_absences=_stadium_absences(start_of_week, assignments),
    )
    return assignments, groups, export_data


def render(start_of_week, zoom_factor, height, visible_project_ids, *,
           search_prefix, detector_key, desktop=False, presentation_mode=False,
           initial_week=None, opening_search=None, on_click=None, can_refresh=None, only_pending=False, email_menu=False):
    state = st.session_state
    id_prefix = "bar_" if desktop else "mobile_bar_"
    selected_key = "clicked_key" if desktop else "mobile_clicked_key"
    search_target = state.get(f"{search_prefix}_search_target")
    if opening_search is None:
        opening_search = state.pop(f"{search_prefix}_search_pending", False)

    def build(*, first_render):
        delete_menu = on_click is not None and not presentation_mode and gantt_bar_delete.can_delete(state)
        if first_render and initial_week is not None:
            assignments, groups, export_data = initial_week
        else:
            assignments, groups, export_data = week_data(
                start_of_week, zoom_factor, visible_project_ids, search_target,
                presentation_mode=presentation_mode,
            )
        visible_groups = placement_confirmation.chart_groups(groups, only_pending)
        focus = gantt_search.find_search_bar(visible_groups, search_target)
        missing_result = first_render and opening_search and not focus
        if on_click is not None and state.get(selected_key) != focus:
            focus = None
        ids = {key: id_prefix + hashlib.md5(key.encode("utf-8")).hexdigest() for key in visible_groups}
        html = gantt_html.build_html_gantt(
            visible_groups, start_of_week, zoom_factor, ids, height,
            focused_key=focus, scroll_to_focus=first_render and opening_search, email_menu=email_menu,
            bar_click_events=desktop and on_click is not None,
            grid_click_events=desktop and on_click is not None and not presentation_mode,
            history_menu=gantt_history.can_view(state),
            delete_menu=delete_menu,
            day_notes_html=gantt_notes.chart_notes(utils.supabase, start_of_week) if not presentation_mode else None,
        )
        click_map = {value: key for key, value in ids.items()}

        visual_download = (
            gantt_excel_export.prepare_visual_gantt_download(groups, start_of_week)
            if desktop and groups else None
        )

        def draw_snapshot():
            if missing_result:
                st.info("Η τοποθέτηση έχει αλλάξει. Διάλεξε ξανά από τα αποτελέσματα.")
            clicked = click_detector(html, key=detector_key)
            handled = gantt_history.handle_click(clicked, click_map, visible_groups) or gantt_bar_delete.handle_click(
                clicked, click_map, visible_groups, view=search_prefix, enabled=delete_menu,
            )
            if not handled and on_click is not None:
                on_click(clicked, click_map)
            if desktop:
                gantt_export.render_gantt_html_export(html, start_of_week)
                gantt_excel_export.render_employee_day_excel_export(get_local_today())
                gantt_excel_export.render_visual_gantt_month_export(assignments, start_of_week)
                gantt_excel_export.render_visual_gantt_excel_export(
                    groups, start_of_week, get_download=visual_download,
                )
                gantt_export.render_gantt_export(export_data, start_of_week)

        return draw_snapshot

    gantt_live_sync.render_live_view(
        utils.supabase, build=build, refresh=_refresh, can_refresh=can_refresh,
    )
