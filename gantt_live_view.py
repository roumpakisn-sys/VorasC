"""Live desktop and mobile Gantt charts and their exports."""

import hashlib
from datetime import timedelta

import streamlit as st
from st_click_detector import click_detector

import gantt_bar_delete
import gantt_bulk_edit
import gantt_daily_availability
import gantt_dee
import gantt_engine
import gantt_export
import gantt_filters
import gantt_html
import gantt_history
import gantt_linked_visits
import gantt_live_sync
import gantt_notes
import gantt_search
import gantt_staff_transfer
import gantt_time_drag
import maintenance
import placement_confirmation
import recurring_shift_details
import stadium_tracking
import utils
from gantt_helpers import assignment_color


def stadium_absences(start_of_week):
    state = st.session_state
    key = (start_of_week, state.get("local_gantt_version", 0))
    cached = state.get("gantt_stadium_absences")
    if cached is not None and cached[0] == key:
        return cached[1]

    if utils.supabase is None or not any(
        row.get("employeeId") and stadium_tracking.is_yellow_bar({
            "ColorHex": assignment_color(row, state.proj_map.get(row.get("projectId"))),
        })
        for offset in range(7)
        for row in state.assignments_by_date.get(start_of_week + timedelta(days=offset), ())
    ):
        return frozenset()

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


def _visible_week(by_day, start_of_week, visible_project_ids, search_target):
    # Keep search, duplicate checks and editing on the complete session snapshot.
    week = {}
    for offset in range(7):
        day = start_of_week + timedelta(days=offset)
        if day in by_day:
            week[day] = by_day[day]
    filtered = gantt_filters.apply_recurring_project_visibility_filter(week, visible_project_ids)
    return gantt_search.reveal_search_project(filtered, week, search_target)


def week_data(start_of_week, zoom_factor, visible_project_ids, search_target, *,
              presentation_mode=False):
    state = st.session_state
    assignments = _visible_week(state.assignments_by_date, start_of_week, visible_project_ids, search_target)
    _, groups, export_data = gantt_engine.generate_gantt_chart(
        start_of_week, zoom_factor, presentation_mode, state.get("local_gantt_version", 0),
        assignments, state.leaves, state.employees, state.projects,
        state.emp_map, state.proj_map,
        stadium_absences=stadium_absences(start_of_week),
        periodic_patterns=state.get("recurring_patterns", ()),
    )
    return assignments, groups, export_data


def render_desktop_chart(html, detector_key):
    with st.container(key="gantt_chart_frame"):
        return click_detector(html, key=detector_key)


def render(start_of_week, zoom_factor, height, visible_project_ids, *,
           search_prefix, detector_key, desktop=False, presentation_mode=False,
           initial_week=None, opening_search=None, on_click=None, can_refresh=None, only_pending=False,
           email_menu=False, staff_drag_token=None, time_drag_token=None, bulk_token=None, clear_selection=None,
           linked_visits=False, maintenance_review=False):
    state = st.session_state
    dee_menu = desktop and email_menu
    id_prefix = "bar_" if desktop else "mobile_bar_"
    selected_key = "clicked_key" if desktop else "mobile_clicked_key"
    if opening_search is None:
        opening_search = state.pop(f"{search_prefix}_search_pending", False)

    def build(*, first_render):
        search_target = state.get(f"{search_prefix}_search_target")
        delete_menu = on_click is not None and not presentation_mode and gantt_bar_delete.can_delete(state)
        daily_availability = desktop and delete_menu and utils.supabase is not None
        if first_render and initial_week is not None:
            _, groups, export_data = initial_week
        else:
            _, groups, export_data = week_data(
                start_of_week, zoom_factor, visible_project_ids, search_target,
                presentation_mode=presentation_mode,
            )
        # Keep the read-only review in the same live snapshot as the chart.
        # It covers the full loaded programme, even when the week/filter hides
        # a finding, and is rebuilt on data changes rather than every tick.
        review = (maintenance.session_review(state)
                  if maintenance_review and not presentation_mode else None)
        visible_groups = placement_confirmation.chart_groups(groups, only_pending)
        focus = gantt_search.find_search_bar(visible_groups, search_target)
        missing_result = first_render and opening_search and not focus
        if on_click is not None and state.get(selected_key) != focus:
            focus = None
        if bulk_token:
            ids = gantt_bulk_edit.bar_ids(visible_groups, state.assignments, bulk_token)
            state.gantt_bulk_visible = frozenset(ids.values())
        else:
            ids = {key: id_prefix + hashlib.md5(key.encode("utf-8")).hexdigest() for key in visible_groups}
        absences = stadium_absences(start_of_week)
        day_notes = gantt_notes.chart_notes(utils.supabase, start_of_week) if not presentation_mode else None
        drag_data = gantt_time_drag.drag_metadata(visible_groups, state.assignments) if time_drag_token else None
        shift_details = recurring_shift_details.bar_preview_details(
            visible_groups, state.get("assignments_by_date", {}), start_of_week, state.get("recurring_patterns", ()),
            state.get("proj_map", {}),
        )

        def chart_html(focused, *, scroll_to_focus=False):
            return gantt_html.build_html_gantt(
                visible_groups, start_of_week, zoom_factor, ids, height,
                focused_key=focused, scroll_to_focus=scroll_to_focus, email_menu=email_menu,
                bar_click_events=desktop and on_click is not None,
                history_menu=gantt_history.can_view(state), delete_menu=delete_menu, dee_menu=dee_menu,
                stadium_absences=absences, day_notes_html=day_notes, linked_menu=linked_visits and delete_menu,
                staff_drag_token=staff_drag_token, time_drag_token=time_drag_token, time_drag_data=drag_data,
                daily_availability=daily_availability,
                shift_details=shift_details,
            )

        def transfer_focus():
            return state.get(gantt_staff_transfer.TARGET) or state.get(gantt_staff_transfer.SOURCE)

        if staff_drag_token:
            focus = transfer_focus()
        html = chart_html(focus, scroll_to_focus=first_render and opening_search)
        click_map = {value: key for key, value in ids.items()}
        toolbar = gantt_bulk_edit.controls(bulk_token) if bulk_token else ""

        def draw_snapshot():
            nonlocal html, focus
            if staff_drag_token and (selected := transfer_focus()) != focus:
                focus = selected
                html = chart_html(focus)
            if missing_result:
                st.info("Η τοποθέτηση έχει αλλάξει. Διάλεξε ξανά από τα αποτελέσματα.")
            if review is not None:
                maintenance.draw_review(review)
            if desktop:
                clicked = render_desktop_chart(toolbar + html, detector_key)
            else:
                clicked = click_detector(html, key=detector_key)
            handled = (
                gantt_daily_availability.handle_click(clicked, start_of_week, enabled=daily_availability)
                or gantt_dee.handle_click(clicked, click_map, visible_groups, enabled=dee_menu)
                or gantt_history.handle_click(clicked, click_map, visible_groups)
                or gantt_linked_visits.handle_click(clicked, click_map, visible_groups,
                                                   enabled=linked_visits and delete_menu)
                or gantt_bar_delete.handle_click(
                    clicked, click_map, visible_groups, view=search_prefix, enabled=delete_menu,
                )
            )
            if not handled and bulk_token:
                gantt_bulk_edit.handle_event(
                    clicked, bulk_token, click_map, visible_groups, utils.save_assignment_batch, clear_selection,
                )
            elif not handled and on_click is not None:
                on_click(clicked, click_map, groups)
            if desktop:
                export_html = gantt_time_drag.without_controls(html) if time_drag_token else html
                gantt_export.render_gantt_exports(export_html, export_data, start_of_week)
                synced = gantt_live_sync._parse_timestamp(state.get("last_sync_time"))
                if utils.supabase is not None and synced and not presentation_mode:
                    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
                    try:
                        stamp = synced.astimezone(ZoneInfo("Europe/Athens")).strftime("%d/%m %H:%M:%S")
                    except ZoneInfoNotFoundError:
                        stamp = synced.strftime("%d/%m %H:%M:%S %z")
                    st.caption(f"Τελευταίος επιτυχής συγχρονισμός προγράμματος · {stamp}")
            if staff_drag_token:
                def reset_transfer():
                    clear_selection()
                    utils.rebuild_schedule_indexes()

                gantt_staff_transfer.render_transfer(
                    groups, state.assignments, state.employees, utils.save_assignment_batch, reset_transfer,
                )

        return draw_snapshot

    def refresh():
        if gantt_live_sync.refresh_schedule():
            state.pop("gantt_stadium_absences", None)
            state.pop(gantt_notes.CACHE_KEY, None)

    gantt_live_sync.render_live_view(
        utils.supabase, build=build, refresh=refresh, can_refresh=can_refresh,
        local_revision=(lambda: state.get("local_gantt_version", 0)) if staff_drag_token else None,
    )
