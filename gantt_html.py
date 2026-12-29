import base64
import html as html_utils
import json
from datetime import datetime, timedelta

import streamlit as st

import config
import utils
from availability_rules import fetch_rules, matches, rule_window


BAR_CLICK_PREFIX = "gantt_bar_click:"


def get_local_today():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Europe/Athens")).date()
    except Exception:
        return (datetime.utcnow() + timedelta(hours=3)).date()


def build_html_gantt(wk_groups, start_of_week, zoom_factor, key_to_safe_id, gantt_height_px,
                     *, focused_key=None, scroll_to_focus=False, staff_drag_token=None, email_menu=False,
                     time_drag_token=None, time_drag_data=None, bar_click_events=False, history_menu=False, dee_menu=False,
                     delete_menu=False, day_notes_html=None, stadium_absences=(), linked_menu=False,
                     daily_availability=False, shift_details=None):
    import gantt_bar_delete
    import gantt_daily_availability
    import gantt_dee
    import gantt_email
    import gantt_history
    import gantt_linked_visits
    import gantt_preview_background
    import placement_company
    import placement_confirmation
    import placement_hours
    import placement_links
    import stadium_tracking
    from greek_holidays import official_holiday_name

    def _bar_preview_html(group, day_label, employee_names, status):
        project = group.get("ProjectDisplay") or group["Project"]
        schedule = f"{group['StartTime']}–{group['EndTime']}"
        if group.get("ArrivalTime"):
            schedule += f" · Προσέλευση {group['ArrivalTime']}"

        shifts = (shift_details or {}).get(group.get("Key"))
        details = [
            *(shifts.preview if shifts else ()),
            ("Προσωπικό", ", ".join(employee_names) or "Χωρίς προσωπικό"),
            ("Επόπτης", (group.get("SupportRoles") or {}).get("supervisor")),
            ("Κατάσταση", status),
            ("Σημειώσεις", group.get("Notes")),
        ]
        rows = "".join(
            f"<dt>{label}</dt><dd>{html_utils.escape(str(value))}</dd>"
            for label, value in details if value
        )
        return (
            "<template class='gantt-preview-template'>"
            "<div class='gantt-preview-header'>"
            "<span class='gantt-preview-calendar' aria-hidden='true'></span>"
            f"<div><strong class='gantt-preview-project'>{html_utils.escape(project)}</strong>"
            f"<div class='gantt-preview-date'>{html_utils.escape(day_label)}"
            f" · <b>{html_utils.escape(schedule)}</b></div></div></div>"
            f"<dl>{rows}</dl></template>"
        )

    shift_icons = {
        "Πρωινή": ("<path d='M6.8 15a5.2 5.2 0 0 1 10.4 0z'/>"
                   "<path d='M3 15h18M7 19h10M12 3.5v3M4.6 7.3l2.1 2.1m12.7-2.1-2.1 2.1'/>"),
        "Μεσημεριανή": ("<circle cx='12' cy='12' r='4.3'/>"
                        "<path d='M12 2.8v2.5m0 13.4v2.5M2.8 12h2.5m13.4 0h2.5"
                        "M5.5 5.5l1.8 1.8m9.4 9.4 1.8 1.8m0-13-1.8 1.8m-9.4 9.4-1.8 1.8'/>"),
        "Βραδινή": ("<path d='M12.6 3.4a7 7 0 0 0 8 10.4 8.7 8.7 0 1 1-8-10.4z'/>"
                    "<path d='M18.5 3.7v5.2m-2.6-2.6h5.2'/>"),
    }

    def _shift_strip(shifts):
        if not shifts:
            return ""

        def badge(label, same=False):
            number = str(label.number) if label.number is not None else ""
            note = f"={number}" if same else number
            note_html = f"<span class='gantt-shift-note'>{note}</span>" if note else ""
            return (f"<span class='gantt-shift-badge' data-kind='{html_utils.escape(label.kind, quote=True)}'>"
                    f"<span class='gantt-shift-icon'><svg viewBox='0 0 24 24' focusable='false'>"
                    f"{shift_icons[label.kind]}</svg></span>{note_html}</span>")

        own = "".join(badge(label) for label in shifts.own)
        if shifts.same_inside:
            own += "<span class='gantt-shift-note'>=</span>"
        same = "".join(badge(label, same=True) for label in shifts.same)
        kind = html_utils.escape(shifts.own[0].kind, quote=True)
        return (f"<span class='gantt-shift-strip' data-position='edge' aria-hidden='true'>"
                f"{own}{same}<span class='gantt-shift-edge' data-kind='{kind}'></span></span>")

    def _staff_preview_html(full_name, day_label, shifts):
        projects = []
        for shift in shifts:
            project = utils.get_project_name(shift["project_id"])
            schedule = f"{shift['start']}–{shift['end']}" if shift["start"] and shift["end"] else "Ώρες προς έλεγχο"
            projects.append(
                f"<li><span>{html_utils.escape(project)}</span>"
                f"<strong>{html_utils.escape(schedule)}</strong></li>"
            )
        content = (
            f"<ul class='gantt-staff-projects'>{''.join(projects)}</ul>"
            if projects else "<p class='gantt-staff-projects-empty'>Χωρίς προγραμματισμένα έργα.</p>"
        )
        return (
            "<template class='gantt-preview-template'>"
            f"<strong class='gantt-preview-project'>{html_utils.escape(full_name)}</strong>"
            f"<span class='gantt-preview-date'>{html_utils.escape(day_label)}</span>"
            f"{content}</template>"
        )

    timeline_width_px = int(2400 * zoom_factor)
    day_names_gr = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
    week_days = [start_of_week + timedelta(days=index) for index in range(7)]
    week_holidays = {day: name for day in week_days if (name := official_holiday_name(day))}

    # Ψηλότερες μπάρες + μικρότερα κενά
    BAR_HEIGHT_PX = 44
    LANE_STEP_PX = 46
    ROW_PAD_TOP_PX = 6
    ROW_PAD_BOTTOM_PX = 6
    STACKED_BAR_WIDTH = 54

    emp_short_names = {}
    employee_details_by_id = {}
    external_crews = []
    # Always load real persisted rules; an unavailable table must never be treated as all-available.
    availability_rules, availability_error = fetch_rules(utils.supabase)
    rules_ready = not availability_error
    daily_availability = daily_availability and rules_ready
    daily_rules = {
        (str(rule.get("employee_id")), str(rule.get("rule_date"))[:10]): rule
        for rule in availability_rules if isinstance(rule, dict) and gantt_daily_availability.whole_day_rule(rule)
    }
    if not rules_ready:
        st.warning(
            "Δεν είναι δυνατός ο έλεγχος δηλωμένης διαθεσιμότητας: "
            + availability_error
            + " Οι λίστες «ΔΙΑΘΕΣΙΜΟΙ» δεν εμφανίζονται μέχρι να αποκατασταθεί η σύνδεση."
        )
    for emp in st.session_state.employees:
        eid = emp["id"]
        employee_details_by_id[eid] = emp
        full_name = emp["name"]
        parts = full_name.split()
        emp_short_names[eid] = f"{parts[-1]} {parts[0][0]}." if len(parts) > 1 else full_name
        if emp.get("status", "Ενεργός") == "Ενεργός" and emp.get("is_external_crew", False):
            external_crews.append(emp)

    def drag_worker(eid, label_html, *, from_list=False, full_name=None, preview=""):
        preview_attrs = " data-gantt-staff-preview tabindex='0'" if preview else ""
        if not staff_drag_token:
            return f"<span{preview_attrs}>{label_html}{preview}</span>" if preview else label_html
        origin = " data-staff-origin='availability'" if from_list else ""
        action = "Σύρε για ανάθεση" if from_list else "Σύρε το όνομα στη μπάρα προορισμού"
        title = html_utils.escape(f"{full_name} · {action}" if full_name else action, quote=True)
        title_attr = "" if preview else f" title='{title}'"
        return (
            f"<span class='gantt-transfer-worker' draggable='true'{origin} "
            f"data-employee='{html_utils.escape(str(eid), quote=True)}'{title_attr}{preview_attrs}>"
            f"{label_html}{preview}</span>"
        )

    def handoff_label(label_html, handoff, *, is_previous=False):
        if is_previous:
            label_html = (
                "<span class='gantt-handoff-source' title='Επικάλυψη βαρδιών · προηγούμενο έργο'>"
                f"{label_html}</span>"
            )
        if not handoff:
            return label_html
        project, end_time = handoff
        details = html_utils.escape(f"Μετά από {project} · {end_time}", quote=True)
        return (
            "<span class='gantt-handoff-name'>"
            f"<span class='gantt-handoff-person'>{label_html}</span>"
            f"<span class='gantt-handoff-marker' title='{details}'>↪"
            f"<span class='gantt-handoff-clock'>{html_utils.escape(end_time)}</span></span></span>"
        )

    html = ""

    html += (
        "<div id='gantt-master-container' class='gantt-chart' "
        f"data-staff-drag-token='{html_utils.escape(staff_drag_token or '', quote=True)}' "
        f"style='height: {gantt_height_px}px; --gantt-timeline-width: {timeline_width_px}px; "
        f"--gantt-row-pad-top: {ROW_PAD_TOP_PX}px; --gantt-row-pad-bottom: {ROW_PAD_BOTTOM_PX}px;'>"
    )

    if staff_drag_token:
        html += """
        <style>
            #gantt-master-container .gantt-transfer-worker {
                --gantt-context-color: #fda4af;
                pointer-events: auto;
                cursor: grab;
                display: inline-block;
                vertical-align: middle;
                box-sizing: border-box;
                max-width: 100%;
                overflow-wrap: anywhere;
                padding: 1px 5px;
                border-radius: 8px;
                background: #1e293b;
                box-shadow: inset 0 0 0 1px #64748b, 0 1px 2px rgb(15 23 42 / 22%);
                transition: background-color 120ms ease, box-shadow 120ms ease;
            }
            #gantt-master-container .gantt-transfer-worker::before {
                content: "";
                display: inline-block;
                width: 8px;
                height: 12px;
                margin-right: 4px;
                vertical-align: text-bottom;
                background: radial-gradient(circle, #bae6fd 1px, transparent 1.25px) 0 0 / 4px 4px;
            }
            #gantt-master-container .gantt-transfer-worker[data-staff-origin] { color: #f8fafc; }
            #gantt-master-container [data-staff-transfer-bar] .gantt-bar-content {
                display: flex;
                flex-direction: column;
                align-self: stretch;
                min-height: 0;
                gap: 1px;
                padding: 1px 3px;
                -webkit-line-clamp: unset;
            }
            #gantt-master-container .gantt-transfer-project,
            #gantt-master-container .gantt-transfer-schedule {
                flex: 0 0 auto;
                line-height: 11px;
                overflow: hidden;
                white-space: nowrap;
                text-overflow: ellipsis;
            }
            #gantt-master-container .gantt-transfer-roster {
                flex: 1 1 auto;
                min-height: 0;
                display: flex;
                flex-wrap: wrap;
                justify-content: center;
                align-content: flex-start;
                gap: 2px;
                overflow-y: auto;
                overscroll-behavior-y: contain;
                pointer-events: auto;
            }
            #gantt-master-container .gantt-transfer-roster::-webkit-scrollbar { width: 4px; }
            #gantt-master-container .gantt-transfer-roster::-webkit-scrollbar-thumb {
                background: #334155;
                border-radius: 3px;
            }
            #gantt-master-container .gantt-transfer-roster::-webkit-scrollbar-track {
                background: rgba(255, 255, 255, 0.55);
            }
            @supports not selector(::-webkit-scrollbar) {
                #gantt-master-container .gantt-transfer-roster { scrollbar-width: thin; }
            }
            #gantt-master-container [data-gantt-stacked][data-staff-transfer-bar] .gantt-bar-content {
                padding: 0 1px;
                gap: 0;
            }
            #gantt-master-container [data-gantt-stacked] .gantt-transfer-project {
                font-size: 9px;
                line-height: 10px;
            }
            #gantt-master-container [data-gantt-stacked] .gantt-transfer-schedule { display: none; }
            #gantt-master-container [data-gantt-stacked] .gantt-transfer-roster .gantt-transfer-worker {
                padding: 0 1px;
                font-size: 9px;
                line-height: 10px;
                text-overflow: clip;
            }
            #gantt-master-container [data-gantt-stacked] .gantt-transfer-roster .gantt-transfer-worker::before {
                display: none;
            }
            #gantt-master-container .gantt-transfer-roster:focus-visible {
                outline: 1px solid #fff;
                outline-offset: -1px;
            }
            #gantt-master-container .gantt-transfer-roster .gantt-transfer-worker {
                color: #f8fafc;
                padding: 0 4px;
                overflow: hidden;
                white-space: nowrap;
                text-overflow: ellipsis;
                line-height: 12px;
            }
            #gantt-master-container .gantt-transfer-roster .gantt-transfer-worker::before {
                height: 9px;
                vertical-align: baseline;
            }
            #gantt-master-container .gantt-transfer-worker:hover,
            #gantt-master-container .gantt-transfer-worker.gantt-drag-origin {
                background: #164e63;
                box-shadow: inset 0 0 0 1px #7dd3fc, 0 1px 2px rgb(15 23 42 / 22%);
            }
            #gantt-master-container .mygantt-bar.gantt-drop-hover {
                outline: 2px solid #2563eb !important;
                outline-offset: 2px !important;
                box-shadow: inset 0 0 0 2px #fff, 0 0 0 5px rgb(96 165 250 / 34%) !important;
                z-index: 40 !important;
            }
            #gantt-master-container [data-staff-unassign-target].gantt-drop-hover {
                outline: 2px solid #b45309;
                outline-offset: -2px;
                background-color: #fffbeb !important;
            }
            #gantt-master-container [data-staff-unassign-target].gantt-drop-hover::after {
                content: "Αφαίρεση από τη βάρδια";
                position: absolute;
                bottom: 6px;
                right: 8px;
                padding: 3px 7px;
                border-radius: 5px;
                background: #92400e;
                color: #fff;
                font-size: 11px;
                font-weight: 700;
                pointer-events: none;
            }
            @media (prefers-reduced-motion: reduce) {
                #gantt-master-container .gantt-transfer-worker { transition: none; }
            }
        </style>
        """

    companies = placement_company.COMPANIES.keys() & {group.get("Company") for group in wk_groups.values()}
    if companies:
        html += "<style>" + "".join(
            f".gantt-company-logo[data-company='{company}']::before"
            f"{{background-image:url('{placement_company.logo_url(company)}');}}"
            for company in sorted(companies)
        ) + "</style>"

    if wk_groups:
        preview_image = gantt_preview_background.background_url()
        html += f"<style>.gantt-preview-card{{--gantt-preview-image:url('{preview_image}');}}</style>"
    if week_holidays:
        holiday_icon = gantt_preview_background.background_url("gantt-holiday-icon.webp")
        html += f"<style>.gantt-day-holiday-icon{{background-image:url('{holiday_icon}');}}</style>"

    html += """
    <style>
      :root[data-staff-theme="dark"] {
          --gantt-surface: #0f172a;
          --gantt-alternate: #131e31;
          --gantt-today: #1b2c46;
          --gantt-header: #1e293b;
          --gantt-edge: #475569;
          --gantt-line: #334155;
          --gantt-grid: #314158;
          --gantt-tick: #64748b;
          --gantt-major-grid: #415470;
          --gantt-frame: #475569;
          --gantt-day-chip: #293d59;
          --gantt-day-accent: #bfdbfe;
          --gantt-text: #e2e8f0;
          --gantt-heading: #f8fafc;
          --gantt-leave: #fca5a5;
          --gantt-available: #86efac;
          --gantt-later: #7dd3fc;
          --gantt-restricted: #c4b5fd;
          --gantt-unavailable: #fcd34d;
          --gantt-menu-bg: #1e293b;
          --gantt-menu-active: #334b6d;
          --gantt-menu-focus: #93c5fd;
          --gantt-preview-overlay-start: rgb(15 23 42 / 89%);
          --gantt-preview-overlay-end: rgb(15 23 42 / 77%);
          --gantt-preview-text-shadow: 0 1px 2px rgb(3 7 18 / 85%);
      }
      .gantt-chart {
          overflow:auto; min-height:360px; width:100%; max-width:100%; position:relative;
          border:4px solid var(--gantt-frame, #ccd9e9); border-radius:12px;
          background:var(--gantt-surface, #fff); user-select:none; cursor:grab;
          box-shadow:0 10px 24px rgb(15 23 42 / 16%);
          font-family:var(--staff-ui-font, "Segoe UI", Tahoma, Geneva, Verdana, sans-serif);
      }
      @media (prefers-reduced-motion: no-preference) {
          .gantt-chart[data-gantt-animate] { animation:gantt-chart-appear 120ms ease-out; }
          @keyframes gantt-chart-appear {
              from { opacity:.96; }
              to { opacity:1; }
          }
      }
      .gantt-calendar-heading, .gantt-calendar-row { display:flex; min-width:max-content; }
      .gantt-calendar-heading {
          position:sticky; top:0; z-index:100;
          border-bottom:3px solid var(--gantt-frame, #ccd9e9);
          background:var(--gantt-header, #edf3fa);
      }
      .gantt-calendar-row {
          border-bottom:2px solid var(--gantt-line, #dfe7f1);
          background:var(--gantt-row-bg);
      }
      .gantt-calendar-side {
          flex:0 0 230px; width:230px; min-width:230px; box-sizing:border-box;
          position:sticky; left:0; padding:10px;
          border-right:3px solid var(--gantt-frame, #ccd9e9);
      }
      .gantt-calendar-heading .gantt-calendar-side {
          z-index:101; display:flex; align-items:center; justify-content:center;
          background:var(--gantt-header, #edf3fa);
          color:var(--gantt-heading, #1e293b); font-size:14px; font-weight:750;
      }
      .gantt-calendar-row .gantt-calendar-side { z-index:50; background:var(--gantt-row-bg); }
      .gantt-timeline-header, .gantt-timeline-row {
          position:relative; width:var(--gantt-timeline-width); min-width:var(--gantt-timeline-width);
      }
      .gantt-timeline-header { height:45px; background:var(--gantt-header, #edf3fa); }
      .gantt-hour {
          position:absolute; height:100%; display:flex; align-items:center; padding-inline-start:5px;
          border-inline-start:1px solid var(--gantt-tick, #a4b8d0); white-space:nowrap;
          color:var(--gantt-text, #475569); font-size:12px; font-weight:650; font-variant-numeric:tabular-nums;
      }
      .gantt-hour[data-major-hour] { color:var(--gantt-heading, #1e293b); font-weight:750; }
      .gantt-timeline-row {
          padding-top:var(--gantt-row-pad-top); padding-bottom:var(--gantt-row-pad-bottom);
          background-image:linear-gradient(to right, var(--gantt-major-grid, #cddbea) 1px, transparent 1px),
                           linear-gradient(to right, var(--gantt-grid, #e1e9f2) 1px, transparent 1px);
          background-size:20% 100%, 5% 100%;
      }
      .gantt-day-heading {
          display:flex; align-items:baseline; gap:0.45rem; margin-bottom:8px;
          color:var(--gantt-heading, #1e293b); font-size:14px; font-weight:750;
      }
      .gantt-day-heading time {
          border-radius:5px; padding:0 0.35rem; background:var(--gantt-day-chip, #e9f0fa);
          color:var(--gantt-day-accent, #24466f); font-size:12px; font-variant-numeric:tabular-nums;
      }
      :is(.gantt-availability-switch, .gantt-daily-availability) {
          appearance:none; box-shadow:none; outline:none; -webkit-tap-highlight-color:transparent;
      }
      :is(.gantt-availability-switch, .gantt-daily-availability):focus-visible {
          outline:2px solid var(--gantt-day-accent, #24466f); outline-offset:2px;
      }
      .gantt-availability-switch {
          position:relative; flex:0 0 28px; height:20px; align-self:center; margin-inline-start:auto;
          padding:0; border:0; border-radius:5px; background:none; cursor:pointer;
      }
      .gantt-availability-switch::before, .gantt-availability-switch::after {
          content:''; position:absolute; border-radius:999px;
      }
      .gantt-availability-switch::before {
          inset:4px 1px; border:1px solid var(--gantt-line, #cbd5e1);
          background:var(--gantt-header, #f1f5f9);
      }
      .gantt-availability-switch::after {
          inset:7px auto auto 5px; width:6px; height:6px; background:var(--gantt-text, #475569);
      }
      .gantt-availability-switch[aria-checked='true']::before {
          border-color:var(--gantt-day-accent, #24466f); background:var(--gantt-day-chip, #e9f0fa);
      }
      .gantt-availability-switch[aria-checked='true']::after {
          transform:translateX(12px); background:var(--gantt-day-accent, #24466f);
      }
      .gantt-availability-switch:hover::before, .gantt-availability-switch:focus-visible::before {
          border-color:var(--gantt-day-accent, #24466f);
      }
      .gantt-calendar-row[data-today] .gantt-day-heading {
          border-inline-start:3px solid var(--gantt-day-accent, #3b6ea8); padding-inline-start:6px;
      }
      .gantt-day-holiday {
          display:flex; align-items:center; gap:5px; width:fit-content; max-width:100%;
          box-sizing:border-box; margin:0 0 7px;
          padding:2px 6px; border-radius:5px; font-size:11px; font-weight:700; line-height:1.35;
          color:var(--gantt-leave, #b91c1c);
          background:color-mix(in srgb, currentColor 12%, transparent);
      }
      .gantt-day-holiday-icon {
          flex:0 0 18px; height:18px; border-radius:4px;
          background-color:#080808; background-position:center; background-repeat:no-repeat;
          background-size:125% auto;
      }
      .gantt-staff-list { color:var(--gantt-staff-ink); margin-bottom:6px; font-size:11px; }
      .gantt-staff-list:last-child { margin-bottom:0; }
      .gantt-daily-availability {
          width:21px; height:18px; padding:0; vertical-align:middle; cursor:pointer;
          border:1px solid var(--gantt-line, #cbd5e1); border-radius:5px;
          background:var(--gantt-menu-bg, #fff); color:var(--gantt-text, #334155);
          font:700 12px/1 system-ui;
      }
      .gantt-daily-availability:hover {
          background:var(--gantt-header, #f1f5f9);
      }
      [data-gantt-daily-reason] { font-size:9px; font-weight:normal; overflow-wrap:anywhere; }
      .gantt-staff-leaves { --gantt-staff-ink:var(--gantt-leave, #b91c1c); }
      .gantt-staff-available { --gantt-staff-ink:var(--gantt-available, #166534); }
      .gantt-staff-later { --gantt-staff-ink:var(--gantt-later, #075985); }
      .gantt-staff-restricted { --gantt-staff-ink:var(--gantt-restricted, #6d28d9); }
      .gantt-staff-unavailable { --gantt-staff-ink:var(--gantt-unavailable, #92400e); }
      #gantt-master-container::-webkit-scrollbar { width:12px; height:12px; }
      #gantt-master-container::-webkit-scrollbar-track { background:var(--gantt-header, #f1f5f9); border-radius:8px; }
      #gantt-master-container::-webkit-scrollbar-thumb {
          background:#94a3b8; border-radius:8px; border:3px solid var(--gantt-header, #f1f5f9);
      }
      #gantt-master-container::-webkit-scrollbar-thumb:hover { background:#64748b; }
      .gantt-day-notes { margin:0 0 8px; }
      .gantt-day-notes > ul { margin:0; padding:0; list-style:none; display:grid; gap:4px; }
      .gantt-day-note {
          --gantt-day-note-accent:var(--gantt-unavailable, #92400e);
          border:1px solid var(--gantt-line, #e2e8f0);
          border-inline-start:3px solid var(--gantt-day-note-accent);
          border-radius:6px; padding:4px 6px;
          background:var(--gantt-menu-bg, #fff); color:var(--gantt-text, #334155);
          font-size:11px; line-height:1.35; overflow-wrap:anywhere;
      }
      .gantt-day-note[data-kind='appointment'] { --gantt-day-note-accent:var(--gantt-later, #075985); }
      .gantt-day-note-heading {
          display:flex; flex-wrap:wrap; justify-content:space-between; gap:0 4px;
          color:var(--gantt-day-note-accent);
      }
      .gantt-day-note-heading time { font-weight:700; font-variant-numeric:tabular-nums; }
      .gantt-day-note-text { white-space:pre-wrap; }
      .gantt-day-note-person { font-weight:600; }
      .mygantt-bar {
          background-image:
              linear-gradient(rgb(15 23 42 / 34%), rgb(15 23 42 / 34%)),
              repeating-linear-gradient(135deg, rgb(15 23 42 / 25%) 0 1px, transparent 1px 5px);
          background-position:left center, right 4px bottom 4px;
          background-size:4px 100%, 20px 12px;
          background-repeat:no-repeat;
          background-clip:padding-box;
      }
      .mygantt-bar[data-gantt-stacked] { background-size:3px 100%, 0 0; }
      .mygantt-bar:hover {
          z-index:30 !important; outline:2px solid #1e293b !important;
      }
      .gantt-bar-content {
          flex:1 1 auto; min-width:0; max-height:100%; overflow:hidden;
          box-sizing:border-box; padding:0 3px; line-height:1.15;
          pointer-events:none; display:-webkit-box; -webkit-line-clamp:3; -webkit-box-orient:vertical;
          overflow-wrap:anywhere;
      }
      .gantt-shift-strip {
          --gantt-shift-size:26px;
          position:absolute; inset-block-start:2px; inset-inline-start:var(--gantt-shift-left, 5px);
          max-inline-size:calc(100% - var(--gantt-shift-left, 5px) - 2px);
          display:flex; align-items:center; gap:2px; overflow:hidden; white-space:nowrap;
          pointer-events:none; z-index:1;
      }
      .gantt-shift-strip[data-position='edge'] {
          inset-block:0; inset-inline-start:0; inline-size:3px;
      }
      .gantt-shift-edge, .gantt-shift-strip[data-position='edge'] > :not(.gantt-shift-edge),
      .gantt-shift-strip[data-primary-only] > :is(.gantt-shift-badge, .gantt-shift-note):not(:first-child) {
          display:none;
      }
      .gantt-shift-strip[data-position='edge'] .gantt-shift-edge {
          display:block; inline-size:100%; block-size:100%; background:var(--gantt-shift-ink);
      }
      .gantt-shift-badge { display:flex; flex:0 0 auto; align-items:center; gap:2px; }
      .gantt-shift-icon {
          box-sizing:border-box; display:grid; place-items:center;
          inline-size:var(--gantt-shift-size); block-size:var(--gantt-shift-size);
          border:1px solid color-mix(in srgb, var(--gantt-shift-ink) 60%, var(--gantt-surface, #fff));
          border-radius:50%; color:var(--gantt-shift-ink); background:var(--gantt-surface, #fff);
      }
      .gantt-shift-icon svg {
          inline-size:76%; block-size:76%; display:block;
          fill:none; stroke:currentColor; stroke-width:1.65; stroke-linecap:round; stroke-linejoin:round;
      }
      .gantt-shift-note {
          flex:none; padding:1px 3px; border-radius:4px;
          color:var(--gantt-shift-ink, var(--gantt-text, #334155));
          background:var(--gantt-surface, #fff);
          font:750 9px/1.1 var(--staff-ui-font, system-ui, sans-serif);
      }
      .gantt-shift-strip [data-kind='Πρωινή'] { --gantt-shift-ink:#985008; }
      .gantt-shift-strip [data-kind='Μεσημεριανή'] { --gantt-shift-ink:#006063; }
      .gantt-shift-strip [data-kind='Βραδινή'] { --gantt-shift-ink:#4e40a5; }
      :root[data-staff-theme='dark'] .gantt-shift-strip [data-kind='Πρωινή'] { --gantt-shift-ink:#ffd48d; }
      :root[data-staff-theme='dark'] .gantt-shift-strip [data-kind='Μεσημεριανή'] { --gantt-shift-ink:#92e8de; }
      :root[data-staff-theme='dark'] .gantt-shift-strip [data-kind='Βραδινή'] { --gantt-shift-ink:#d0c3ff; }
      .gantt-handoff-source {
          --gantt-name-color:#f3e8ff; color:var(--gantt-name-color);
          background:#4c1d95; border-radius:2px; pointer-events:auto;
      }
      .gantt-bar-handoffs { container: gantt-handoffs / inline-size; }
      .gantt-handoff-name {
          display:inline-flex; align-items:baseline; gap:2px; max-width:100%; vertical-align:baseline;
      }
      .gantt-handoff-person {
          min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;
      }
      .gantt-handoff-marker {
          flex:none; white-space:nowrap; pointer-events:auto;
          background:#0f172a; color:#fef3c7; padding:0 1px; border-radius:2px;
          font-size:9px; line-height:1;
      }
      .gantt-handoff-clock { display:none; }
      @container gantt-handoffs (min-width: 160px) {
          .gantt-handoff-clock { display:inline; }
      }
      .gantt-company-logo {
          flex:0 0 min(30%, 74px); min-width:0; align-self:stretch;
          display:grid; place-items:center; box-sizing:border-box;
          padding:3px min(5px, 2%); border-inline-end:1px solid rgb(148 163 184 / 35%);
          background-color:#0f172a; pointer-events:none;
      }
      .gantt-company-logo::before {
          content:""; width:100%; min-width:0; height:23px;
          background-position:center; background-size:contain; background-repeat:no-repeat;
      }
      .gantt-company-logo[data-company='truework'] {
          flex-basis:min(28%, 38px); background-color:#020333;
      }
      .gantt-company-logo[data-company='truework']::before {
          max-width:26px; height:auto; aspect-ratio:4 / 3;
          background-size:500% auto; background-position:9% center;
      }
      .gantt-company-logo[data-company='next_step'] { background-color:#f8fafc; }
      .gantt-company-logo[data-company='manifest'] { background-color:#000; }
      .gantt-company-logo + .gantt-bar-content { padding-inline:5px; text-align:left; }
      .mygantt-bar[data-gantt-stacked] .gantt-company-logo { flex-basis:29%; padding-inline:1px; }
      .mygantt-bar[data-gantt-stacked] .gantt-company-logo + .gantt-bar-content { padding-inline:2px; }
      .gantt-floating-actions {
          appearance:none; position:fixed; z-index:9999; display:grid; place-items:center;
          box-sizing:border-box; width:24px; height:24px; padding:0;
          border:1px solid var(--gantt-edge, #94a3b8); border-radius:var(--staff-control-radius, 8px);
          background:var(--gantt-menu-bg, #fff); color:var(--gantt-text, #334155);
          font:700 13px/1 var(--staff-ui-font, system-ui, sans-serif); cursor:pointer;
          box-shadow:var(--staff-control-raised, 0 2px 5px rgba(15,23,42,0.18));
      }
      .gantt-floating-actions[hidden] { display:none; }
      .gantt-floating-actions::before {
          content:""; width:3px; height:3px; border-radius:50%;
          background:currentColor; box-shadow:-5px 0 currentColor, 5px 0 currentColor;
      }
      .gantt-floating-actions[data-copy-result]::before {
          content:attr(data-copy-result); width:auto; height:auto;
          background:none; box-shadow:none;
      }
      .gantt-floating-actions:hover, .gantt-floating-actions[aria-expanded='true'] {
          background:var(--gantt-menu-active, #e0e7ff);
          border-color:var(--gantt-menu-focus, #6366f1);
      }
      .gantt-floating-actions:focus-visible {
          outline:2px solid var(--gantt-menu-focus, #6366f1); outline-offset:2px;
      }
      .gantt-bar-menu, .gantt-dee-templates {
          position:fixed; box-sizing:border-box; max-height:calc(100vh - 12px); overflow:auto; padding:5px;
          background:var(--gantt-menu-bg, #fff); border:1px solid var(--gantt-edge, #cbd5e1); border-radius:9px;
          box-shadow:0 8px 24px rgba(15,23,42,0.22); font:13px/1.3 var(--staff-ui-font, system-ui, sans-serif);
          color:var(--gantt-text, #0f172a);
      }
      .gantt-bar-menu { z-index:10000; width:min(18rem, calc(100vw - 12px)); }
      .gantt-bar-menu button {
          display:block; width:100%; text-align:left; padding:8px 10px; border:0;
          border-radius:var(--staff-control-radius, 5px);
          color:inherit; background:transparent; font:inherit; cursor:pointer;
          box-shadow:var(--staff-control-raised, none);
      }
      .gantt-bar-menu button:is(:hover, :focus-visible) {
          background:var(--gantt-menu-active, #e0e7ff); outline:2px solid var(--gantt-menu-focus, #6366f1); outline-offset:-2px;
      }
      .gantt-bar-menu .gantt-dee-toggle {
          display:flex; align-items:center; justify-content:space-between;
      }
      .gantt-dee-toggle[aria-expanded='true'] { background:var(--gantt-menu-active, #e0e7ff); }
      .gantt-dee-toggle::after {
          content:""; width:6px; height:6px; margin-inline-end:2px;
          border:solid currentColor; border-width:0 1.5px 1.5px 0;
          transform:rotate(-45deg);
      }
      .gantt-dee-options[data-side='left'] .gantt-dee-toggle::after { transform:rotate(135deg); }
      .gantt-dee-options[data-side='stacked'] .gantt-dee-toggle::after { transform:rotate(45deg); }
      .gantt-dee-templates {
          z-index:1; width:min(15rem, calc(100vw - 12px)); display:grid; gap:3px;
          transform-origin:left top; animation:gantt-dee-reveal 210ms cubic-bezier(.2, .65, .25, 1);
      }
      .gantt-dee-templates[hidden] { display:none; }
      .gantt-dee-options[data-side='left'] .gantt-dee-templates { transform-origin:right top; }
      @keyframes gantt-dee-reveal {
          from { opacity:.2; transform:scaleX(.76); }
          to { opacity:1; transform:scaleX(1); }
      }
      @media (prefers-reduced-motion: reduce) {
          .gantt-dee-templates { animation:none; }
      }
      .gantt-bar-menu button[data-gantt-dee='masoutis'] {
          background:#e4effc; color:#194a7e; font-weight:700;
      }
      .gantt-bar-menu button[data-gantt-dee='masoutis']:is(:hover, :focus-visible) {
          background:#1f5694; color:#fff; outline-color:#194a7e;
      }
      .gantt-bar-menu button[data-gantt-dee='general'] {
          background:#ffeddc; color:#873513; font-weight:700;
      }
      .gantt-bar-menu button[data-gantt-dee='general']:is(:hover, :focus-visible) {
          background:#a7441b; color:#fff; outline-color:#873513;
      }
      .gantt-bar-menu button[data-gantt-dee='manifest'] {
          background:#e4f3e8; color:#205c42; font-weight:700;
      }
      .gantt-bar-menu button[data-gantt-dee='manifest']:is(:hover, :focus-visible) {
          background:#216247; color:#fff; outline-color:#205c42;
      }
      .gantt-bar-menu button[data-gantt-dee='nextstep'] {
          background:#e9edf0; color:#283742; font-weight:700;
      }
      .gantt-bar-menu button[data-gantt-dee='nextstep']:is(:hover, :focus-visible) {
          background:#3c4c58; color:#fff; outline-color:#283742;
      }
      .gantt-bar-menu > button + .gantt-email-options {
          margin-top:4px; padding-top:4px; border-top:1px solid var(--gantt-line, #e2e8f0);
      }
      .gantt-preview-card {
          position:fixed; z-index:10001; box-sizing:border-box;
          width:min(23rem, calc(100vw - 16px)); max-height:calc(100vh - 16px);
          padding:14px 16px; overflow:auto; overflow-wrap:anywhere;
          border:1px solid var(--gantt-edge, #cbd5e1); border-radius:12px;
          background-color:var(--gantt-menu-bg, #fff); color:var(--gantt-text, #1e293b);
          background-image:linear-gradient(to right,
              var(--gantt-preview-overlay-start, rgb(255 255 255 / 88%)),
              var(--gantt-preview-overlay-end, rgb(255 255 255 / 70%))),
              var(--gantt-preview-image, none);
          background-position:center; background-size:cover; background-repeat:no-repeat;
          text-shadow:var(--gantt-preview-text-shadow, 0 1px 2px rgb(255 255 255 / 90%));
          box-shadow:0 12px 32px rgb(15 23 42 / 25%); font:13px/1.45 var(--staff-ui-font, system-ui, sans-serif);
      }
      @media (prefers-reduced-motion: no-preference) {
          .gantt-preview-card { animation:gantt-preview-enter 150ms ease-out; }
      }
      @keyframes gantt-preview-enter {
          from { opacity:0; transform:translateY(4px); }
          to { opacity:1; transform:translateY(0); }
      }
      .gantt-preview-card[role='tooltip'] { pointer-events:none; }
      .gantt-staff-preview-card {
          isolation:isolate; width:min(21rem, calc(100vw - 16px)); background-image:none; text-shadow:none;
      }
      .gantt-staff-preview-card::before {
          content:""; position:absolute; inset:0; z-index:-1; pointer-events:none;
          border-radius:inherit; background:var(--gantt-staff-preview-background) center / cover no-repeat;
          filter:blur(1.5px); opacity:.26;
      }
      [data-gantt-staff-preview]:not(.gantt-transfer-worker) { cursor:help; }
      [data-gantt-staff-preview]:focus-visible {
          outline:2px solid var(--gantt-menu-focus, #2563eb); outline-offset:2px;
      }
      .gantt-staff-projects, .gantt-staff-projects-empty {
          border-top:1px solid var(--gantt-line, #e2e8f0);
          margin:8px 0 0; padding:8px 0 0;
      }
      .gantt-staff-projects { display:grid; gap:5px; list-style:none; }
      .gantt-staff-projects li { display:grid; grid-template-columns:minmax(0, 1fr) max-content; gap:8px; }
      .gantt-staff-projects strong { font-variant-numeric:tabular-nums; white-space:nowrap; }
      dialog.gantt-preview-card { padding-right:42px; }
      dialog.gantt-preview-card::backdrop { background:rgb(15 23 42 / 32%); }
      .gantt-preview-header {
          display:grid; grid-template-columns:38px minmax(0, 1fr);
          align-items:start; gap:10px;
      }
      .gantt-preview-calendar {
          position:relative; display:grid; place-items:center; width:38px; height:38px;
          border-radius:10px; color:var(--gantt-heading, #0f172a);
          background:var(--gantt-menu-active, #eef2ff);
          background:color-mix(in srgb, var(--gantt-preview-accent, #6366f1) 27%, var(--gantt-menu-bg, #fff));
          box-shadow:inset 0 0 0 1px color-mix(in srgb, var(--gantt-preview-accent, #6366f1) 70%, transparent);
      }
      .gantt-preview-calendar::before {
          content:""; box-sizing:border-box; width:20px; height:18px;
          border:1.5px solid currentColor; border-radius:4px;
          background:linear-gradient(to bottom, transparent 4px, currentColor 4px 5px, transparent 5px);
      }
      .gantt-preview-calendar::after {
          content:""; position:absolute; top:8px; left:13px; width:2px; height:6px;
          border-radius:1px; background:currentColor; box-shadow:10px 0 currentColor;
      }
      .gantt-preview-project { display:block; font-size:16px; color:var(--gantt-heading, #0f172a); }
      .gantt-preview-date { margin-top:2px; }
      .gantt-preview-card dl {
          display:grid; grid-template-columns:max-content minmax(0, 1fr);
          column-gap:10px; row-gap:6px; margin:10px 0 0; padding-top:10px;
          border-top:1px solid var(--gantt-line, #e2e8f0);
      }
      .gantt-preview-card dt { font-weight:650; }
      .gantt-preview-card dd { margin:0; }
      .gantt-preview-close {
          position:absolute; top:7px; right:7px; width:30px; height:30px;
          display:grid; place-items:center; padding:0;
          border:0; border-radius:var(--staff-control-radius, 7px); background:var(--gantt-menu-active, #eef2ff);
          color:inherit; font:700 16px/1 var(--staff-ui-font, system-ui, sans-serif); cursor:pointer;
          box-shadow:var(--staff-control-raised, none);
      }
      :is(.gantt-floating-actions, .gantt-bar-menu button, .gantt-preview-close):active {
          box-shadow:var(--staff-control-pressed, none);
      }
    </style>
    """

    html += (
        "<div class='gantt-calendar-heading'>"
        "<div class='gantt-calendar-side'>Ημέρα / Προσωπικό</div>"
        "<div class='gantt-timeline-header'>"
    )

    for h in range(4, 25):
        pct = ((h - 4) / 20) * 100
        lbl = f"{h:02d}:00" if h < 24 else "00:00"
        major = " data-major-hour" if h % 4 == 0 else ""
        html += f"<time class='gantt-hour'{major} datetime='{lbl}' style='left: {pct}%;'>{lbl}</time>"
    html += "</div></div>"

    unassign_attr = " data-staff-unassign-target" if staff_drag_token else ""
    has_staff_previews = False
    for i, curr_date in enumerate(week_days):
        day_label = f"{day_names_gr[i]} {curr_date:%d/%m}"
        day_key = curr_date.isoformat()
        has_availability_controls = False

        def staff_label(label, eid):
            nonlocal has_availability_controls
            employee = employee_details_by_id.get(eid, {})
            editable = (daily_availability and employee.get("status", "Ενεργός") == "Ενεργός"
                        and bool(employee.get("name")))
            has_availability_controls |= editable
            return gantt_daily_availability.staff_markup(
                label, eid, employee.get("name", ""), curr_date, daily_rules.get((str(eid), day_key)),
                editable=editable,
            )

        leaves_today = []
        on_leave = set()
        for l in st.session_state.leaves:
            if l["startDate"] <= curr_date <= l["endDate"]:
                on_leave.add(l["employeeId"])
                emp_n = emp_short_names.get(l["employeeId"], utils.get_employee_name(l["employeeId"]))
                # Στην αριστερή λίστα αδειών, η αναρρωτική επισημαίνεται διακριτικά.
                # Παλαιότερες εγγραφές χωρίς leaveType αντιμετωπίζονται ως κανονική άδεια.
                leave_type = str(l.get("leaveType") or l.get("leave_type") or "").strip().lower()
                sick_marker = (
                    " <small style='font-size: 9px; font-weight: normal;'>ανναρ.</small>"
                    if "αναρ" in leave_type or "sick" in leave_type
                    else ""
                )
                emp_label = f"{html_utils.escape(str(emp_n))}{sick_marker}"
                emp_label = staff_label(emp_label, l["employeeId"])
                sub_id = l.get("substituteId")
                if sub_id:
                    sub_n = emp_short_names.get(sub_id, utils.get_employee_name(sub_id))
                    leaves_today.append(f"{emp_label} (Αντ: {html_utils.escape(str(sub_n))})")
                else:
                    leaves_today.append(emp_label)

        def _time_to_sort_minutes(time_value):
            """
            Μετατρέπει ώρα HH:MM σε λεπτά για σωστή σύγκριση.
            Αν η ώρα είναι μετά τα μεσάνυχτα και πριν τις 04:00, θεωρείται συνέχεια της ημέρας.
            """
            raw = str(time_value or "")[:5]
            try:
                hour, minute = map(int, raw.split(":"))
            except Exception:
                return None

            if hour < 4:
                hour += 24

            return hour * 60 + minute

        available_after_6 = []
        available_after_10 = []
        unavailable_staff = []
        restricted_staff = []
        day_assigns = st.session_state.assignments_by_date.get(curr_date, [])
        shifts_by_employee = {}
        for assignment in day_assigns:
            eid = assignment.get("employeeId")
            if not eid or assignment.get("is_cancelled", False):
                continue
            if stadium_absences and stadium_tracking.assignment_attendance_key(assignment) in stadium_absences:
                continue
            shifts_by_employee.setdefault(eid, []).append(assignment)
        limit_6 = 6 * 60
        limit_10 = 10 * 60

        for emp in external_crews:
            eid = emp["id"]
            if eid in on_leave:
                continue

            emp_label = emp_short_names.get(eid, emp["name"])
            escaped_name = html_utils.escape(str(emp_label))
            drag_name = drag_worker(eid, escaped_name, from_list=True)

            employee_day_assigns = shifts_by_employee.get(eid, ())

            end_minutes = [
                _time_to_sort_minutes(a.get("endTime"))
                for a in employee_day_assigns
            ]
            end_minutes = [value for value in end_minutes if value is not None]

            latest_end_minutes = max(end_minutes) if end_minutes else None

            # Daily, persistent availability restrictions are distinct from
            # ordinary shift occupancy and official leave.
            employee_rules = [
                r for r in availability_rules
                if isinstance(r, dict) and matches(r, curr_date, eid)
                and r.get("kind") in ("unavailable", "only_available")
            ] if rules_ready else []
            entire_day_blocked = False
            partial_rules = []
            for rule in employee_rules:
                window = rule_window(rule)
                if window is None:
                    # Invalid stored rules must never result in a green "available" label.
                    entire_day_blocked = True
                    continue
                if rule.get("kind") == "unavailable" and window == (0, 1440):
                    entire_day_blocked = True
                elif window != (0, 1440):
                    kind_label = "μόνο" if rule.get("kind") == "only_available" else "όχι"
                    partial_rules.append(
                        f"{kind_label} {window[0] // 60:02d}:{window[0] % 60:02d}"
                        f"–{window[1] // 60:02d}:{window[1] % 60:02d}"
                    )
            if employee_day_assigns or entire_day_blocked:
                has_staff_previews = True
                shifts = placement_hours.combine_duplicate_shifts(
                    placement_hours.shift_hours_row(a, curr_date) for a in employee_day_assigns
                )
                ordered_shifts = sorted(shifts, key=lambda shift: _time_to_sort_minutes(shift['start']) or float("inf"))
                name_with_projects = drag_worker(
                    eid, escaped_name, from_list=True,
                    preview=_staff_preview_html(emp["name"], day_label, ordered_shifts),
                )
            if entire_day_blocked and not employee_day_assigns:
                blocked_name = staff_label(name_with_projects, eid)
                if not gantt_daily_availability.day_reason(daily_rules.get((str(eid), day_key))):
                    blocked_name += (" <small style='font-size: 9px; font-weight: normal;'>"
                                     "(δηλωμένη μη διαθεσιμότητα)</small>")
                unavailable_staff.append(blocked_name)
            if partial_rules and not entire_day_blocked:
                restricted_staff.append(
                    f"{staff_label(escaped_name, eid)} "
                    "<small style='font-size: 9px; font-weight: normal;'>"
                    f"({html_utils.escape(', '.join(partial_rules))})</small>"
                )

            # Δύο κατηγορίες διαθεσιμότητας:
            # 1) ΔΙΑΘΕΣΙΜΟΙ:
            #    δεν έχουν βάρδια στη μέρα ή η τελευταία βάρδια τους λήγει έως 06:00.
            # 2) ΜΕΤΑ ΤΑ ΠΡΩΙΝΑ:
            #    η τελευταία βάρδια τους λήγει μετά τις 06:00 και έως 10:00.
            #
            # Διατηρούμε ΑΚΡΙΒΩΣ την υπάρχουσα λογική διαθεσιμότητας.
            if rules_ready and not entire_day_blocked and not partial_rules:
                if latest_end_minutes is None or latest_end_minutes <= limit_6:
                    available_after_6.append(staff_label(drag_name, eid))
                elif latest_end_minutes <= limit_10:
                    available_after_10.append(staff_label(name_with_projects, eid))

            # Η τρίτη λίστα περιλαμβάνει ΟΛΟΥΣ όσους έχουν ανατεθεί
            # σε τουλάχιστον μία ενεργή βάρδια, ανεξάρτητα από ώρα λήξης.
            # Ίδιος υπολογισμός με τις «Ώρες Εργαζομένων».
            if employee_day_assigns:
                total_minutes = round(sum(row["hours"] for row in shifts if row["hours"] is not None) * 60)
                hours, minutes = divmod(total_minutes, 60)
                hours_label = f"{hours} ώρ." + (f" {minutes} λ." if minutes else "")
                if any(row.get("conflicting_hours") for row in shifts):
                    hours_label = f"{hours_label} · ώρες προς έλεγχο" if total_minutes else "ώρες προς έλεγχο"
                has_reason = gantt_daily_availability.day_reason(daily_rules.get((str(eid), day_key)))
                declared_label = " · δηλωμένη μη διαθεσιμότητα" if entire_day_blocked and not has_reason else ""
                unavailable_staff.append(
                    f"{staff_label(name_with_projects, eid)} "
                    f"<small style='font-size: 9px; font-weight: normal;'>"
                    f"({hours_label}{declared_label})</small>"
                )

        label_html = (
            f"<div class='gantt-day-heading'>{day_names_gr[i]} "
            f"<time datetime='{day_key}'>{curr_date:%d/%m}</time>"
            + (gantt_daily_availability.day_switch(curr_date) if has_availability_controls else "")
            + "</div>"
        )
        if holiday := week_holidays.get(curr_date):
            label_html += (
                "<span class='gantt-day-holiday'>"
                "<span class='gantt-day-holiday-icon' aria-hidden='true'></span>"
                f"<span>Επίσημη αργία · {html_utils.escape(holiday)}</span></span>"
            )
        if day_notes_html:
            label_html += day_notes_html.get(curr_date, "")
        for kind, title, employees in (
            ("leaves", "Άδειες", leaves_today),
            ("available", "ΔΙΑΘΕΣΙΜΟΙ", available_after_6),
            ("later", "ΜΕΤΑ ΤΑ ΠΡΩΙΝΑ", available_after_10),
            ("restricted", "ΠΕΡΙΟΡΙΣΜΕΝΗ ΔΙΑΘΕΣΙΜΟΤΗΤΑ", restricted_staff),
            ("unavailable", "ΜΗ ΔΙΑΘΕΣΙΜΟΙ", unavailable_staff),
        ):
            if employees:
                label_html += (
                    f"<div class='gantt-staff-list gantt-staff-{kind}'><b>{title}:</b>"
                    f"<br>{'<br>'.join(employees)}</div>"
                )

        day_groups = [g for g in wk_groups.values() if g["Date"] == curr_date]

        # Οι μπλε μπάρες μπαίνουν πάντα κάτω από όλες τις άλλες μπάρες της ημέρας.
        # Δεν αλλάζει η αποθήκευση ούτε η λογική των βαρδιών· μόνο η οπτική στοίβαξη.
        blue_stack_hex = config.BLUE_STACK_HEX.lower()
        non_blue_groups = [g for g in day_groups if str(g.get("ColorHex", "")).lower() != blue_stack_hex]
        blue_groups = [g for g in day_groups if str(g.get("ColorHex", "")).lower() == blue_stack_hex]

        def t2p(t_str):
            h, m = map(int, t_str.split(":"))
            if h < 4:
                h += 24
            mins = (h - 4) * 60 + m
            return max(0, min(100, (mins / 1200.0) * 100))

        group_lanes = []

        def pack_lanes(groups, offset=0):
            lane_ends = []
            for group in sorted(groups, key=lambda g: g["StartTime"]):
                start = group["StartTime"]
                end = group["EndTime"]
                lane = next((i for i, lane_end in enumerate(lane_ends) if start >= lane_end), len(lane_ends))
                if lane == len(lane_ends):
                    lane_ends.append(end)
                else:
                    lane_ends[lane] = end
                group_lanes.append((group, offset + lane))
            return len(lane_ends)

        non_blue_lane_count = pack_lanes(non_blue_groups)
        total_lanes = non_blue_lane_count + pack_lanes(blue_groups, non_blue_lane_count)
        row_height = max(1, total_lanes) * LANE_STEP_PX + ROW_PAD_TOP_PX + ROW_PAD_BOTTOM_PX
        is_today = curr_date == get_local_today()
        if is_today:
            bg_color_row = "var(--gantt-today, #eef2ff)"
        elif i % 2 == 1:
            bg_color_row = "var(--gantt-alternate, #f8fafc)"
        else:
            bg_color_row = "var(--gantt-surface, #ffffff)"

        today_attr = " data-today" if is_today else ""
        html += (
            f"<div class='gantt-calendar-row' data-gantt-day='{curr_date.isoformat()}'{today_attr} "
            f"style='--gantt-row-bg: {bg_color_row}; min-height: {row_height}px;'>"
            f"<div class='gantt-calendar-side'{unassign_attr}>{label_html}</div>"
            "<div class='gantt-timeline-row'>"
        )

        for g, lane_idx in group_lanes:
            left_pct = t2p(g["StartTime"])
            width_pct = t2p(g["EndTime"]) - left_pct
            width_px = width_pct * timeline_width_px / 100
            top_px = lane_idx * LANE_STEP_PX + ROW_PAD_TOP_PX

            def _employee_text_html(employee_name, *, name_only=False):
                """
                Μορφοποίηση μόνο του ονόματος εργαζόμενου μέσα στη μπάρα.
                - Κανονικά ονόματα: λευκά γράμματα.
                - Ένδειξη [ΜΕΤΑ ΑΠΟ ...]: κόκκινη ένδειξη, λευκό το όνομα.
                Δεν αλλάζει δεδομένα ή λογική, μόνο HTML εμφάνιση.
                """
                text_value = str(employee_name or "").upper().strip()
                if text_value.startswith("[ΜΕΤΑ ΑΠΟ ") and "▶" in text_value:
                    before_arrow, after_arrow = text_value.split("▶", 1)
                    after_arrow = after_arrow.strip()
                    closing = ""
                    if after_arrow.endswith("]"):
                        after_arrow = after_arrow[:-1].strip()
                        closing = "]"

                    if name_only:
                        text_value = after_arrow
                    else:
                        red_part = html_utils.escape(before_arrow.strip() + " ▶")
                        white_name = html_utils.escape(after_arrow)
                        red_closing = html_utils.escape(closing)
                        return (
                            "<span style='color:var(--gantt-context-color, #dc2626); font-weight:900;'>"
                            + red_part
                            + " </span>"
                            + "<span style='color:var(--gantt-name-color, #ffffff); font-weight:900; text-shadow:0 1px 2px rgba(0,0,0,0.55);'>"
                            + white_name
                            + "</span>"
                            + "<span style='color:var(--gantt-context-color, #dc2626); font-weight:900;'>"
                            + red_closing
                            + "</span>"
                        )

                return (
                    "<span style='color:var(--gantt-name-color, #ffffff); font-weight:900; text-shadow:0 1px 2px rgba(0,0,0,0.55);'>"
                    + html_utils.escape(text_value)
                    + "</span>"
                )

            def _group_employee_labels(employee_names):
                """
                Ομαδοποιεί εργαζόμενους που έχουν ίδια ένδειξη:
                [ΜΕΤΑ ΑΠΟ 'ΕΡΓΟ' ▶ ΟΝΟΜΑ]
                ώστε να εμφανίζονται ως:
                [ΜΕΤΑ ΑΠΟ 'ΕΡΓΟ' ▶ ΟΝΟΜΑ1, ΟΝΟΜΑ2]
                """
                grouped_after = {}
                normal_names = []

                for raw_name in employee_names or []:
                    text_value = str(raw_name or "").upper().strip()

                    if text_value.startswith("[ΜΕΤΑ ΑΠΟ ") and "▶" in text_value:
                        before_arrow, after_arrow = text_value.split("▶", 1)
                        after_arrow = after_arrow.strip()

                        if after_arrow.endswith("]"):
                            after_arrow = after_arrow[:-1].strip()

                        prefix = before_arrow.strip()
                        grouped_after.setdefault(prefix, [])
                        if after_arrow and after_arrow not in grouped_after[prefix]:
                            grouped_after[prefix].append(after_arrow)
                    else:
                        if text_value and text_value not in normal_names:
                            normal_names.append(text_value)

                result = list(normal_names)

                for prefix, names in grouped_after.items():
                    if names:
                        result.append(f"{prefix} ▶ {', '.join(names)}]")

                return result

            grouped_employee_labels = _group_employee_labels(g["Employees"])
            emps_plain = ", ".join(grouped_employee_labels).upper()
            employee_ids = [eid for eid in g.get("EmployeeIds", []) if eid]
            staff_labels = dict(zip(employee_ids, g["Employees"]))
            handoffs = g.get("EmployeeHandoffs", {})
            handoff_sources = g.get("HandoffSourceEmployeeIds", ())
            if handoffs or handoff_sources:
                emps_html = ", ".join(
                    handoff_label(_employee_text_html(label, name_only=True), handoffs.get(eid),
                                  is_previous=eid in handoff_sources)
                    for eid, label in staff_labels.items()
                )
            else:
                emps_html = ", ".join(_employee_text_html(emp) for emp in grouped_employee_labels)

            handles = []
            if staff_drag_token and not g.get("is_cancelled"):
                for eid, employee_label in staff_labels.items():
                    full_name = employee_details_by_id.get(eid, {}).get("name")
                    short_label = _employee_text_html(employee_label, name_only=True)
                    label = html_utils.escape(full_name) if full_name else short_label
                    label = handoff_label(label, handoffs.get(eid), is_previous=eid in handoff_sources)
                    handles.append(drag_worker(eid, label, full_name=full_name))
            proj_name = g.get("ProjectDisplay", g["Project"]).upper()
            arr_str = f"[Προσ: {g['ArrivalTime']}] " if g["ArrivalTime"] else ""

            if "ΧΩΡΙΣ ΠΡΟΣΩΠΙΚΟ" in emps_plain:
                emps_plain = "⚠️ " + emps_plain
                emps_html = "⚠️ " + emps_html

            base_text_plain = f"{arr_str}{g['StartTime']}-{g['EndTime']} | {proj_name} | {emps_plain}"
            schedule = f"{html_utils.escape(arr_str)}{g['StartTime']}-{g['EndTime']}"
            project_html = html_utils.escape(proj_name)
            summary = f"{schedule} | {project_html}"
            pending_html = ""

            pending = g.get("CustomerConfirmation")
            if pending is not None and not g["is_cancelled"]:
                pending_label = placement_confirmation.PENDING_LABEL
                follow_up = placement_confirmation.follow_up_label(pending)
                base_text_plain = " · ".join(part for part in (pending_label, follow_up, base_text_plain) if part)
                pending_html = (
                    "<span style='background:#fef3c7;color:#78350f;padding:0 3px;border-radius:3px;'>"
                    f"{pending_label}</span> "
                )
                summary = f"{pending_html}{summary}"
            notes_html = ""
            if g["Notes"]:
                notes_upper = g["Notes"].upper()
                base_text_plain += f" ({notes_upper})"
                notes_html = f" ({html_utils.escape(notes_upper)})"

            base_text = f"{summary} | {emps_html}{notes_html}"
            if g["is_cancelled"]:
                base_text = f"<s>{base_text}</s>"
                if g["cancel_reason"]:
                    cancel_reason_upper = g["cancel_reason"].upper()
                    base_text_plain += f" [{cancel_reason_upper}]"
                    base_text += f"<br><span style='color:#dc2626;'>[{html_utils.escape(cancel_reason_upper)}]</span>"

            if visit_label := placement_links.badge(g.get("LinkedVisit")):
                base_text_plain += f" · {visit_label}"
                base_text += f" · <span style='background:#f9fafbdf; border-radius:3px; padding:0 3px;'>{html_utils.escape(visit_label)}</span>"

            bg_color = g["ColorHex"]
            company = g.get("Company", "")
            company_name = placement_company.COMPANIES.get(company)
            company_logo = ""
            if company_name:
                base_text_plain += f" · {company_name}"
                company_logo = (
                    f"<span class='gantt-company-logo' data-company='{company}' role='img' "
                    f"aria-label='{html_utils.escape(company_name, quote=True)}'></span>"
                )
            shifts = (shift_details or {}).get(g["Key"])
            tooltip_text = base_text_plain
            if shifts:
                tooltip_text += " | " + " | ".join(f"{label} · {value}" for label, value in shifts.preview
                                                    if label != "Επικαλυπτόμενες βάρδιες")
            tooltip = html_utils.escape(tooltip_text, quote=True)
            project_copy_attr = html_utils.escape(str(g["Project"]), quote=True)
            full_bar_copy_attr = html_utils.escape(base_text_plain, quote=True)

            # Αντιγραφή ομάδας προσωπικού: πλήρη ονόματα και Α.Δ.Τ.
            # Χρησιμοποιούμε EmployeeIds (όχι τα συντομευμένα εμφανιζόμενα ονόματα)
            # και αποφεύγουμε διπλότυπα για την ίδια μπάρα.
            crew_lines = []
            crew_html_items = []
            preview_names = []
            seen_crew_ids = set()
            for employee_id in g.get("EmployeeIds", []):
                if not employee_id or employee_id in seen_crew_ids:
                    continue
                seen_crew_ids.add(employee_id)
                details = employee_details_by_id.get(employee_id, {})
                full_employee_name = str(
                    details.get("name") or utils.get_employee_name(employee_id)
                ).strip()
                preview_names.append(full_employee_name)
                card_number = str(details.get("id_number") or "").strip()
                card_display = card_number if card_number else "δεν έχει καταχωρηθεί"
                item_text = f"{full_employee_name}, με Α.Δ.Τ.: {card_display}"
                crew_lines.append(f"- {item_text}")
                crew_html_items.append(f"<li>{html_utils.escape(item_text)}</li>")

            if not crew_lines:
                crew_lines.append("- Χωρίς προσωπικό")
                crew_html_items.append("<li>Χωρίς προσωπικό</li>")

            crew_copy_text = "Ομάδα εργαζομένων:\n\n" + "\n".join(crew_lines)
            crew_copy_html = (
                "<div><strong>Ομάδα εργαζομένων:</strong></div>"
                "<ul>" + "".join(crew_html_items) + "</ul>"
            )
            crew_text_attr = html_utils.escape(crew_copy_text, quote=True)
            crew_html_attr = html_utils.escape(crew_copy_html, quote=True)

            # Κόκκινη περιμετρική ένδειξη για μπάρες που έχουν τικαριστεί ως "Γενικός".
            # Χρησιμοποιούμε border + outline + inset box-shadow, ώστε να φαίνεται καθαρά
            # πάνω σε οποιοδήποτε χρώμα μπάρας. Δεν αλλάζει λειτουργία ή δεδομένα.
            is_general_bar = bool(g.get("IsGeneral", False) or g.get("is_general", False))
            bar_border = "3px solid #dc2626" if is_general_bar else "1px solid rgba(0,0,0,0.5)"
            bar_outline = "3px solid #dc2626" if is_general_bar else "none"
            bar_outline_offset = "-3px" if is_general_bar else "0"
            bar_shadow = (
                "inset 0 0 0 3px #dc2626, 0 0 0 2px rgba(220,38,38,0.55)"
                if is_general_bar
                else "none"
            )

            if pending is not None and not g["is_cancelled"]:
                bar_border = "2px dashed #92400e" if not is_general_bar else "3px dashed #dc2626"
                bar_outline = "none"

            safe_id = key_to_safe_id.get(g["Key"], "")
            is_focused = g["Key"] == focused_key
            focus_attr = " data-gantt-search-target='true'" if is_focused and scroll_to_focus else ""
            focus_style = "outline: 3px solid #2563eb; outline-offset: 2px; z-index: 25;" if is_focused else ""
            drop_attr = " data-staff-drop-target='true'" if staff_drag_token and not g.get("is_cancelled") else ""
            if time_drag_token and (drag_data := (time_drag_data or {}).get(g["Key"])):
                drop_attr += f" data-gantt-time='{html_utils.escape(json.dumps(drag_data), quote=True)}'"

            copy_actions = (
                ("crew", f"data-crew-text='{crew_text_attr}' data-crew-html='{crew_html_attr}'",
                 "Αντιγραφή ονομάτων και Α.Δ.Τ. εργαζομένων"),
                ("full", f"data-full-content='{full_bar_copy_attr}'", "Αντιγραφή περιεχομένου μπάρας"),
                ("project", f"data-project='{project_copy_attr}'", "Αντιγραφή ονόματος έργου"),
            )
            stacked_attr = " data-gantt-stacked='true'" if width_px < STACKED_BAR_WIDTH else ""
            buttons = "".join(
                f"<button type='button' class='gantt-copy-{kind}-btn' {data}>{label}</button>"
                for kind, data, label in copy_actions
            )
            email_options = gantt_email.menu_html(g, employee_details_by_id) if email_menu else ""
            history_option = gantt_history.HISTORY_BUTTON if history_menu else ""
            dee_options = gantt_dee.MENU if dee_menu else ""
            delete_option = gantt_bar_delete.DELETE_BUTTON if delete_menu else ""
            preview_option = "<button type='button' data-gantt-preview>Προεπισκόπηση</button>"
            linked_options = gantt_linked_visits.menu_options(g) if linked_menu else ""
            actions = (
                f"<template class='gantt-action-options'>{buttons}{preview_option}{dee_options}{history_option}"
                f"{email_options}{linked_options}{delete_option}</template>"
            )
            preview_status = ""
            if g["is_cancelled"]:
                preview_status = "Ακυρωμένη"
                if g["cancel_reason"]:
                    preview_status += f" · {g['cancel_reason']}"
            elif pending is not None:
                preview_status = " · ".join(filter(None, (pending_label, follow_up)))
            if visit_label:
                preview_status = " · ".join(filter(None, (preview_status, visit_label)))
            preview_html = _bar_preview_html(
                g, f"{day_names_gr[i]} {curr_date:%d/%m/%Y}", preview_names, preview_status,
            )

            transfer_attr = ""
            if handles:
                transfer_attr = " data-staff-transfer-bar"
                base_text = (
                    f"<strong class='gantt-transfer-project' title='{html_utils.escape(proj_name, quote=True)}'>"
                    f"{project_html}</strong>"
                    f"<div class='gantt-transfer-schedule'>{pending_html}{schedule}{notes_html}</div>"
                    "<div class='gantt-transfer-roster' role='group' aria-label='Προσωπικό για μεταφορά' tabindex='0'>"
                    f"{''.join(handles)}</div>"
                )

            content_class = "gantt-bar-content gantt-bar-handoffs" if handoffs else "gantt-bar-content"
            shift_attr = " data-gantt-shifts" if shifts else ""
            html += (
                f"<a href='javascript:void(0);' id='{safe_id}' draggable='false' class='mygantt-bar' aria-keyshortcuts='Shift+F10'{focus_attr}{drop_attr}{stacked_attr}{transfer_attr}{shift_attr} "
                f"style='position: absolute; left: {left_pct}%; width: {width_pct}%; top: {top_px}px; height: {BAR_HEIGHT_PX}px; "
                f"background-color: {bg_color}; border: {bar_border}; border-radius: 6px; "
                f"box-shadow: {bar_shadow}; outline: {bar_outline}; outline-offset: {bar_outline_offset}; display: flex; align-items: center; justify-content: center; "
                f"font-size: 11px; font-weight: bold; color: black; text-decoration: none; cursor: pointer; transition: all 0.1s; "
                f"box-sizing: border-box; overflow: hidden; z-index: 10; padding-block: 0; margin-block: 0; text-align: center; {focus_style}' aria-label='{tooltip}' title='{tooltip}'>"
                f"{company_logo}<div class='{content_class}'>{base_text}</div>{_shift_strip(shifts)}"
                f"{actions}{preview_html}</a>"
            )

        html += "</div></div>"

    html += (
        "</div><button type='button' id='gantt-floating-actions' class='gantt-floating-actions' "
        "aria-label='Ενέργειες μπάρας' aria-expanded='false' title='Ενέργειες μπάρας' tabindex='-1' hidden></button>"
    )

    if linked_menu:
        html += gantt_linked_visits.LINK
    if daily_availability:
        html += gantt_daily_availability.LINK
    if history_menu:
        html += gantt_history.HISTORY_LINK
    if dee_menu:
        html += gantt_dee.LINK
    if delete_menu:
        html += gantt_bar_delete.DELETE_LINK

    if bar_click_events:
        html += (
            f"<a href='javascript:void(0);' id='gantt-bar-click-event' "
            f"data-gantt-bar-click-event='{BAR_CLICK_PREFIX}' hidden></a>"
        )

    if staff_drag_token:
        html += "<a href='javascript:void(0);' id='gantt-staff-drop-event' data-staff-drop-event style='display:none'></a>"

    if has_staff_previews:
        staff_background = gantt_preview_background.background_url("gantt-staff-background.webp")
        html += f"<style>.gantt-staff-preview-card{{--gantt-staff-preview-background:url('{staff_background}');}}</style>"

    # --- JS Injector (Base64) ---
    # FIX: σε κάθε rerun κάνουμε cleanup παλιών listeners και ξαναδένουμε στο νέο gantt element.
    # Επίσης κρατάμε και vertical θέση (scrollTop), όχι μόνο horizontal.
    js_code = """
    (function () {
      var s = document.getElementById('gantt-master-container');
      if (!s) return;

      if (window.ganttDragCleanup) {
        try { window.ganttDragCleanup(); } catch (e) {}
        window.ganttDragCleanup = null;
      }

      var savedScrollLeft = null;
      var savedScrollTop = null;
      var savedDay = null;
      try {
        savedScrollLeft = sessionStorage.getItem('ganttScrollLeft');
        savedScrollTop = sessionStorage.getItem('ganttScrollTop');
        savedDay = JSON.parse(sessionStorage.getItem('ganttStaffScrollDay') || 'null');
      } catch (e) {
        // The chart can still render when browser storage is unavailable.
      }

      var target = s.querySelector('[data-gantt-search-target]');
      if (target) {
        var bounds = s.getBoundingClientRect();
        var bar = target.getBoundingClientRect();
        s.scrollLeft += bar.left - bounds.left - s.clientWidth / 3;
        s.scrollTop += bar.top - bounds.top - s.clientHeight / 3;
      } else if (savedScrollLeft !== null) {
          s.scrollLeft = parseFloat(savedScrollLeft);
      } else {
          s.scrollLeft = s.scrollWidth * 0.10;
      }

      if (!target) {
        var savedRow = s.dataset.staffDragToken && savedDay &&
          /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(savedDay.date) && Number.isFinite(savedDay.offset)
          ? s.querySelector('[data-gantt-day="' + savedDay.date + '"]') : null;
        if (savedRow) {
          s.scrollTop += savedRow.getBoundingClientRect().top - s.getBoundingClientRect().top + savedDay.offset;
        } else if (savedScrollTop !== null) {
          s.scrollTop = parseFloat(savedScrollTop);
        }
      }

      var isDown = false;
      var startX = 0;
      var scrollLeftStart = 0;
      var moved = false;
      var DRAG_THRESHOLD = 5;
      window.gIsDragging = false;
      var staffDrag = null;
      var dragHandle = null;
      var hoverTarget = null;
      var blockBarClickUntil = 0;
      var menu = null;
      var actionButton = document.getElementById('gantt-floating-actions');
      var actionBar = null;
      var barClickEvent = document.querySelector('[data-gantt-bar-click-event]');
      var historyEvent = document.querySelector('[data-gantt-history-event]');
      var deeEvent = document.querySelector('[data-gantt-dee-event]');
      var deleteEvent = document.querySelector('[data-gantt-delete-event]');
      var linkedEvent = document.querySelector('[data-gantt-linked-event]');
      var dailyEvent = document.querySelector('[data-gantt-daily-event]');
      var activeAvailabilityDay = null;
      var actionTimer;
      var preview = null;
      var previewAnchor = null;
      var previewTimer;

      function showAvailabilityActions(row, show) {
        row.querySelector('[data-gantt-daily-switch]').setAttribute('aria-checked', String(show));
        row.querySelectorAll('[data-gantt-daily]').forEach(function(button) { button.hidden = !show; });
      }

      function setAvailabilityDay(row) {
        if (row === activeAvailabilityDay) return;
        if (activeAvailabilityDay) showAvailabilityActions(activeAvailabilityDay, false);
        activeAvailabilityDay = row;
        if (row) showAvailabilityActions(row, true);
        try {
          if (row) sessionStorage.setItem('ganttAvailabilityEditDay', row.dataset.ganttDay);
          else sessionStorage.removeItem('ganttAvailabilityEditDay');
        } catch (e) {
          // The switch works without storage.
        }
      }

      function dismissAvailabilityFromPage(e) {
        if (!e.composedPath().some(node => node.matches?.('dialog, [role="dialog"]'))) {
          setAvailabilityDay(null);
        }
      }

      if (dailyEvent) {
        try {
          var rememberedDay = sessionStorage.getItem('ganttAvailabilityEditDay');
          activeAvailabilityDay = Array.from(s.querySelectorAll('[data-gantt-day]')).find(function(row) {
            return row.dataset.ganttDay === rememberedDay && row.querySelector('[data-gantt-daily-switch]');
          }) || null;
        } catch (e) {
          // The switch works without storage.
        }
        if (activeAvailabilityDay) showAvailabilityActions(activeAvailabilityDay, true);
      }

      // Pick locally so clicking several bars never reruns Streamlit.
      var bulk = document.getElementById('gantt-bulk-tools');
      if (bulk) {
        var scope = bulk.dataset.ganttBulk;
        var edit = bulk.querySelector('[data-edit]');
        var clear = bulk.querySelector('[data-clear]');
        var count = bulk.querySelector('output');
        var bulkEvent = bulk.querySelector('a');
        var picked = window.ganttPicks;
        if (!picked || picked.scope !== scope) {
          picked = window.ganttPicks = {scope: scope, ids: new Set(), stale: false};
        }
        var bars = new Map();
        s.querySelectorAll('a.mygantt-bar').forEach(function(bar) {
          bars.set(bar.id, bar);
          bar.setAttribute('role', 'button');
        });
        if (Array.from(picked.ids).some(function(id) { return !bars.has(id); })) {
          picked.ids.clear();
          picked.stale = true;
        }
        var paintPicks = function() {
          count.textContent = String(picked.ids.size);
          edit.disabled = clear.disabled = !picked.ids.size;
          bulk.querySelector('[data-stale]').hidden = !picked.stale;
          bars.forEach(function(bar, id) {
            bar.setAttribute('aria-pressed', String(picked.ids.has(id)));
          });
        };
        clear.onclick = function() {
          picked.ids.clear();
          paintPicks();
        };
        edit.onclick = function() {
          if (!picked.ids.size || !bulkEvent.onclick) return;
          var stamp = Date.now().toString(36) + Math.random().toString(36).slice(2);
          bulkEvent.id = scope + ':' + stamp + ':' + Array.from(picked.ids).join(',');
          bulkEvent.click();
        };
        paintPicks();
      }

      function saveScroll(day) {
        clearTimeout(onScroll._t);
        if (s.isConnected === false) return;
        var anchor = day && {
          date: day.dataset.ganttDay,
          offset: s.getBoundingClientRect().top - day.getBoundingClientRect().top
        };
        try {
          sessionStorage.setItem('ganttScrollLeft', String(s.scrollLeft));
          sessionStorage.setItem('ganttScrollTop', String(s.scrollTop));
          sessionStorage.setItem('ganttStaffScrollDay', JSON.stringify(anchor || null));
        } catch (e) {
          // Scrolling and dragging still work without browser storage.
        }
      }

      function onScroll() {
        hideBarActions();
        clearTimeout(onScroll._t);
        onScroll._t = setTimeout(function() {
          var day = null;
          if (s.dataset.staffDragToken) {
            var top = s.getBoundingClientRect().top;
            day = Array.from(s.querySelectorAll('[data-gantt-day]')).find(function(row) {
              return row.getBoundingClientRect().bottom > top;
            });
          }
          saveScroll(day);
        }, 100);
      }

      function startDrag(pageX) {
        isDown = true;
        moved = false;
        window.gIsDragging = false;
        startX = pageX - s.offsetLeft;
        scrollLeftStart = s.scrollLeft;
        s.style.cursor = 'grabbing';
        if (document.body) document.body.style.userSelect = 'none';
      }

      function moveDrag(pageX, ev) {
        if (!isDown) return;
        if (ev) ev.preventDefault();
        var walk = (pageX - s.offsetLeft) - startX;
        if (Math.abs(walk) > DRAG_THRESHOLD) {
          moved = true;
          window.gIsDragging = true;
        }
        s.scrollLeft = scrollLeftStart - walk * 1.5;
      }

      function endDrag() {
        if (!isDown) return;
        isDown = false;
        s.style.cursor = 'grab';
        if (document.body) document.body.style.userSelect = '';
        setTimeout(function(){ window.gIsDragging = false; }, 80);
      }

      function onMouseDown(e) {
        if (e.button !== 0) return;
        moved = false;
        if (e.target.closest('[data-gantt-daily], [data-gantt-daily-switch]')) return;
        if (e.target.closest('.gantt-transfer-roster')) return;
        if (e.target.closest('[data-gantt-time]')) return;
        if (e.target.closest('.gantt-transfer-worker')) return;
        startDrag(e.pageX);
      }

      function onMouseMoveLocal(e) {
        moveDrag(e.pageX, e);
      }

      function onMouseMoveWin(e) {
        moveDrag(e.pageX, e);
      }

      function onMouseUp() {
        endDrag();
      }

      function onMouseLeave() {
        endDrag();
      }

      function onBlur() {
        endDrag();
        hidePreview();
      }

      function onTouchStart(e) {
        if (!e.touches || !e.touches[0]) return;
        moved = false;
        if (e.target.closest('[data-gantt-daily], [data-gantt-daily-switch]')) return;
        if (e.target.closest('.gantt-transfer-roster')) return;
        if (e.target.closest('[data-gantt-time]')) return;
        isDown = true;
        window.gIsDragging = false;
        startX = e.touches[0].pageX - s.offsetLeft;
        scrollLeftStart = s.scrollLeft;
      }

      function onTouchMove(e) {
        if (!isDown || !e.touches || !e.touches[0]) return;
        var walk = (e.touches[0].pageX - s.offsetLeft) - startX;
        if (Math.abs(walk) > DRAG_THRESHOLD) {
          moved = true;
          window.gIsDragging = true;
        }
        s.scrollLeft = scrollLeftStart - walk * 1.5;
      }

      function onTouchEnd() {
        endDrag();
      }

      function onDragStart(e) {
        var handle = e.target.closest('.gantt-transfer-worker');
        if (!handle || !s.dataset.staffDragToken) {
          e.preventDefault();
          return;
        }
        var sourceBar = handle.closest('a.mygantt-bar');
        if (!sourceBar && handle.dataset.staffOrigin !== 'availability') {
          e.preventDefault();
          return;
        }
        staffDrag = { source: sourceBar ? sourceBar.id : null, employee: handle.dataset.employee };
        isDown = false;
        moved = false;
        window.gIsDragging = false;
        e.dataTransfer.effectAllowed = sourceBar ? 'move' : 'copy';
        e.dataTransfer.setData('text/plain', JSON.stringify(staffDrag));
        dragHandle = handle;
        dragHandle.classList.add('gantt-drag-origin');
        s.classList.add('gantt-staff-dragging');
        hideBarActions();
        e.stopPropagation();
      }

      function clearStaffHover() {
        if (hoverTarget) hoverTarget.classList.remove('gantt-drop-hover');
        hoverTarget = null;
      }

      function dropTarget(e) {
        if (!staffDrag) return null;
        var bar = e.target.closest('a[data-staff-drop-target]');
        if (bar) return bar.id !== staffDrag.source ? bar : null;
        return staffDrag.source ? e.target.closest('[data-staff-unassign-target]') : null;
      }

      function onStaffDragOver(e) {
        if (!staffDrag) return;
        var destination = dropTarget(e);
        if (destination) {
          e.preventDefault();
          e.dataTransfer.dropEffect = staffDrag.source ? 'move' : 'copy';
        }
        if (destination !== hoverTarget) {
          clearStaffHover();
          if (destination) {
            hoverTarget = destination;
            hoverTarget.classList.add('gantt-drop-hover');
          }
        }
        var rect = s.getBoundingClientRect();
        if (e.clientX < rect.left + 35) s.scrollLeft -= 18;
        if (e.clientX > rect.right - 35) s.scrollLeft += 18;
        if (e.clientY < rect.top + 35) s.scrollTop -= 18;
        if (e.clientY > rect.bottom - 35) s.scrollTop += 18;
      }

      function onStaffDrop(e) {
        var destination = dropTarget(e);
        if (!destination) return;
        e.preventDefault();
        e.stopPropagation();
        var eventLink = document.querySelector('[data-staff-drop-event]');
        if (eventLink) {
          // Send the viewport to the next render before the component is replaced.
          saveScroll(e.target.closest('[data-gantt-day]'));
          eventLink.id = 'gantt_staff_drop:' + encodeURIComponent(JSON.stringify({
            token: s.dataset.staffDragToken, source: staffDrag.source,
            target: destination.id || null, employee: staffDrag.employee,
            nonce: Date.now().toString(36) + Math.random().toString(36).slice(2)
          }));
          try {
            window.parent.dispatchEvent(new CustomEvent("staff-app-save"));
          } catch (e) {
            // Standalone exports may be embedded in a different origin.
          }
          eventLink.click();
        }
        onStaffDragEnd();
      }

      function onStaffDragEnd() {
        staffDrag = null;
        if (dragHandle) dragHandle.classList.remove('gantt-drag-origin');
        dragHandle = null;
        s.classList.remove('gantt-staff-dragging');
        clearStaffHover();
        blockBarClickUntil = Date.now() + 250;
      }

      function copyTextToClipboard(text) {
        if (navigator.clipboard && window.isSecureContext) {
          return navigator.clipboard.writeText(text);
        }
        return copyTextFallback(text);
      }

      function copyTextFallback(text, htmlText) {
        return new Promise(function(resolve, reject) {
          var textarea = document.createElement('textarea');
          textarea.value = text;
          textarea.setAttribute('readonly', '');
          textarea.dataset.ganttClipboard = '';
          textarea.style.position = 'fixed';
          textarea.style.left = '-9999px';
          textarea.style.top = '-9999px';

          function setFormattedClipboard(event) {
            if (!event.clipboardData) return;
            event.clipboardData.setData('text/plain', text);
            event.clipboardData.setData('text/html', htmlText);
            event.preventDefault();
          }

          document.body.appendChild(textarea);
          if (htmlText) document.addEventListener('copy', setFormattedClipboard);
          try {
            textarea.select();
            if (document.execCommand('copy')) resolve();
            else reject(new Error('copy command failed'));
          } catch (err) {
            reject(err);
          } finally {
            if (htmlText) document.removeEventListener('copy', setFormattedClipboard);
            document.body.removeChild(textarea);
          }
        });
      }

      function copyFormattedToClipboard(text, htmlText) {
        if (navigator.clipboard && window.isSecureContext &&
            typeof navigator.clipboard.write === 'function' &&
            typeof ClipboardItem !== 'undefined' &&
            typeof Blob !== 'undefined' && htmlText) {
          try {
            var clipboardItem = new ClipboardItem({
              'text/plain': new Blob([text], {type: 'text/plain'}),
              'text/html': new Blob([htmlText], {type: 'text/html'})
            });
            return navigator.clipboard.write([clipboardItem]).catch(function() {
              return copyTextFallback(text, htmlText).catch(function() { return copyTextToClipboard(text); });
            });
          } catch (err) {
            // Try the copy event if the browser rejects the ClipboardItem.
          }
        }
        return copyTextFallback(text, htmlText).catch(function() { return copyTextToClipboard(text); });
      }

      function copyBarAction(button) {
        var bar = actionBar;
        var text = button.getAttribute('data-email-copy') || button.getAttribute('data-crew-text') ||
          button.getAttribute('data-full-content') || button.getAttribute('data-project');
        if (!text) return;
        var formatted = button.getAttribute('data-email-html') || button.getAttribute('data-crew-html');
        var copy = formatted ? copyFormattedToClipboard(text, formatted) : copyTextToClipboard(text);

        function showResult(ok) {
          if (bar !== actionBar) return;
          clearTimeout(actionButton.copyFeedbackTimeout);
          actionButton.dataset.copyResult = ok ? '✓' : '!';
          actionButton.copyFeedbackTimeout = setTimeout(function() { delete actionButton.dataset.copyResult; }, 900);
        }
        copy.then(function() { showResult(true); }).catch(function() { showResult(false); });
      }

      function closeBarMenu(restoreFocus) {
        if (!menu) return;
        menu.remove();
        menu = null;
        actionButton.setAttribute('aria-expanded', 'false');
        if (restoreFocus && actionBar && actionBar.isConnected) actionBar.focus({preventScroll: true});
      }

      function hidePreview() {
        clearTimeout(previewTimer);
        if (previewAnchor && preview) {
          if (previewAnchor.hasAttribute('data-gantt-staff-preview')) {
            previewAnchor.removeAttribute('aria-describedby');
          } else {
            previewAnchor.setAttribute('title', previewAnchor.getAttribute('aria-label'));
          }
        }
        previewAnchor = null;
        if (!preview) return;
        var card = preview;
        preview = null;
        if (card.open) card.close();
        card.remove();
      }

      function showPreview(element, pinned) {
        hidePreview();
        var template = element.querySelector('.gantt-preview-template');
        if (!template || !s.contains(element)) return;

        var staff = element.hasAttribute('data-gantt-staff-preview');
        var card = document.createElement(pinned ? 'dialog' : 'div');
        card.className = 'gantt-preview-card';
        if (staff) card.classList.add('gantt-staff-preview-card');
        else card.style.setProperty('--gantt-preview-accent', element.style.backgroundColor);
        card.appendChild(template.content.cloneNode(true));
        preview = card;

        if (pinned) {
          card.setAttribute('aria-label', 'Προεπισκόπηση βάρδιας');
          var close = document.createElement('button');
          close.type = 'button';
          close.className = 'gantt-preview-close';
          close.setAttribute('aria-label', 'Κλείσιμο προεπισκόπησης');
          close.textContent = 'X';
          close.addEventListener('click', hidePreview);
          card.prepend(close);
          card.addEventListener('close', function() {
            if (preview === card) hidePreview();
          });
          s.parentElement.appendChild(card);
          card.showModal();
          return;
        }

        previewAnchor = element;
        if (staff) {
          card.id = 'gantt-staff-tooltip';
          element.setAttribute('aria-describedby', card.id);
        } else {
          element.removeAttribute('title');
        }
        card.setAttribute('role', 'tooltip');
        s.parentElement.appendChild(card);
        var anchor = element.getBoundingClientRect();
        var viewport = document.documentElement;
        var above = anchor.top - card.offsetHeight - 8;
        var below = anchor.bottom + 8;
        var top = below + card.offsetHeight > viewport.clientHeight - 8 && above >= 8 ? above : below;
        card.style.left = Math.max(8, Math.min(anchor.left, viewport.clientWidth - card.offsetWidth - 8)) + 'px';
        card.style.top = Math.max(8, Math.min(top, viewport.clientHeight - card.offsetHeight - 8)) + 'px';
      }

      function schedulePreview(element) {
        if (element === previewAnchor) return;
        hidePreview();
        previewAnchor = element;
        previewTimer = setTimeout(function() {
          if (!isDown && !staffDrag && !menu && !s.dataset.ganttTimeDragging) showPreview(element, false);
        }, 450);
      }

      function hideBarActions() {
        hidePreview();
        clearTimeout(actionTimer);
        closeBarMenu();
        actionBar = null;
        if (actionButton) {
          clearTimeout(actionButton.copyFeedbackTimeout);
          delete actionButton.dataset.copyResult;
          actionButton.hidden = true;
        }
      }

      function findActionBar(target) {
        var bar = target && target.closest('a.mygantt-bar');
        return bar && s.contains(bar) ? bar : null;
      }

      function findStaffPreview(target) {
        var staff = target && target.closest('[data-gantt-staff-preview]');
        return staff && s.contains(staff) ? staff : null;
      }

      function showBarActions(bar) {
        clearTimeout(actionTimer);
        if (!actionButton) return false;
        if (actionBar === bar && !actionButton.hidden) return true;
        closeBarMenu();

        var frame = s.getBoundingClientRect();
        var rect = bar.getBoundingClientRect();
        var header = s.querySelector('.gantt-timeline-header');
        var labels = header && header.previousElementSibling;
        var viewport = document.documentElement;
        var left = Math.max(0, frame.left + s.clientLeft, labels ? labels.getBoundingClientRect().right : 0);
        var top = Math.max(0, frame.top + s.clientTop, header ? header.getBoundingClientRect().bottom : 0);
        var right = Math.min(viewport.clientWidth, frame.left + s.clientLeft + s.clientWidth);
        var bottom = Math.min(viewport.clientHeight, frame.top + s.clientTop + s.clientHeight);
        var barLeft = Math.max(rect.left, left);
        var barRight = Math.min(rect.right, right);
        var barTop = Math.max(rect.top, top);
        var barBottom = Math.min(rect.bottom, bottom);
        if (barRight <= barLeft || barBottom <= barTop) {
          hideBarActions();
          return false;
        }

        actionButton.hidden = false;
        var width = actionButton.offsetWidth;
        var height = actionButton.offsetHeight;
        var gap = 3;
        var x;
        var y = Math.min(barTop, bottom - height);
        if (barRight + gap + width <= right) {
          x = barRight + gap;
        } else if (barLeft - gap - width >= left) {
          x = barLeft - gap - width;
        } else {
          x = Math.max(left, barRight - width);
          y = barTop - gap - height;
          if (y < top) y = barBottom + gap;
          if (y + height > bottom) {
            hideBarActions();
            return false;
          }
        }

        clearTimeout(actionButton.copyFeedbackTimeout);
        delete actionButton.dataset.copyResult;
        actionButton.style.left = x + 'px';
        actionButton.style.top = y + 'px';
        actionBar = bar;
        return true;
      }

      function onActionsPointerOver(e) {
        if (e.pointerType === 'touch' || isDown || staffDrag || menu || (preview && preview.open) ||
            s.dataset.ganttTimeDragging) return;
        clearTimeout(actionTimer);
        if (e.target === actionButton) return;
        var staff = findStaffPreview(e.target);
        if (staff) {
          if (actionBar) hideBarActions();
          schedulePreview(staff);
          return;
        }
        var bar = findActionBar(e.target);
        if (bar) {
          if (!e.target.closest('.gantt-transfer-worker')) schedulePreview(bar);
          else hidePreview();
          if (!actionBar) showBarActions(bar);
          else if (bar !== actionBar) actionTimer = setTimeout(function() { showBarActions(bar); }, 110);
        } else if (actionBar) {
          actionTimer = setTimeout(hideBarActions, 180);
        }
      }

      function onActionsPointerOut(e) {
        if (previewAnchor && !previewAnchor.contains(e.relatedTarget)) hidePreview();
        if (!e.relatedTarget && !menu && !(preview && preview.open)) hideBarActions();
      }

      function onBarContextMenu(e) {
        var bar = findActionBar(e.target);
        if (!bar || staffDrag || !showBarActions(bar)) return;
        e.preventDefault();
        toggleBarMenu();
      }

      function toggleBarMenu() {
        hidePreview();
        var wasOpen = !!menu;
        closeBarMenu();
        if (wasOpen || !actionBar) return;

        var template = actionBar.querySelector('.gantt-action-options');
        if (!template || !template.content.querySelector('button')) return;
        menu = document.createElement('div');
        menu.className = 'gantt-bar-menu';
        menu.setAttribute('role', 'group');
        menu.setAttribute('aria-label', actionButton.getAttribute('aria-label'));
        menu.appendChild(template.content.cloneNode(true));
        // ClickDetector replaces its last body child on each render.
        s.parentElement.appendChild(menu);
        actionButton.setAttribute('aria-expanded', 'true');

        if (menu.querySelector('.gantt-dee-options')) menu.addEventListener('scroll', positionDeeMenu, {passive: true});
        positionBarMenu();
        menu.querySelector('button').focus({preventScroll: true});
      }

      function positionBarMenu() {
        var anchor = actionButton.getBoundingClientRect();
        var width = document.documentElement.clientWidth;
        var height = document.documentElement.clientHeight;
        var below = anchor.bottom + 4;
        var above = anchor.top - menu.offsetHeight - 4;
        var top = below + menu.offsetHeight > height - 6 && above >= 6 ? above : below;
        menu.style.left = Math.max(6, Math.min(anchor.right - menu.offsetWidth, width - menu.offsetWidth - 6)) + 'px';
        menu.style.top = Math.max(6, Math.min(top, height - menu.offsetHeight - 6)) + 'px';
      }

      function positionDeeMenu() {
        var panel = menu.querySelector('.gantt-dee-templates:not([hidden])');
        if (!panel) return;

        var viewport = document.documentElement;
        var bounds = menu.getBoundingClientRect();
        var trigger = menu.querySelector('.gantt-dee-toggle').getBoundingClientRect();
        var edge = 6;
        var gap = 4;
        var spaceRight = viewport.clientWidth - bounds.right - gap - edge;
        var spaceLeft = bounds.left - gap - edge;
        panel.style.maxWidth = '';
        var preferredWidth = panel.offsetWidth;
        var side = 'stacked';
        if (spaceRight >= preferredWidth || (spaceRight >= 156 && spaceRight >= spaceLeft)) {
          side = 'right';
          panel.style.maxWidth = spaceRight + 'px';
        } else if (spaceLeft >= 156) {
          side = 'left';
          panel.style.maxWidth = spaceLeft + 'px';
        }
        panel.parentElement.dataset.side = side;
        var x = trigger.left;
        var y = trigger.top;
        if (side === 'right') x = bounds.right + gap;
        if (side === 'left') x = bounds.left - gap - panel.offsetWidth;
        if (side === 'stacked') {
          var below = trigger.bottom + gap;
          y = below + panel.offsetHeight <= viewport.clientHeight - edge ? below : trigger.top - gap - panel.offsetHeight;
        }
        panel.style.left = Math.max(edge, Math.min(x, viewport.clientWidth - edge - panel.offsetWidth)) + 'px';
        panel.style.top = Math.max(edge, Math.min(y, viewport.clientHeight - edge - panel.offsetHeight)) + 'px';
      }

      function toggleDeeMenu(trigger) {
        var panel = menu.querySelector('.gantt-dee-templates');
        panel.hidden = !panel.hidden;
        trigger.setAttribute('aria-expanded', String(!panel.hidden));
        if (!panel.hidden) positionDeeMenu();
      }

      function onMenuKeyDown(e) {
        if (bulk && e.key === ' ' && findActionBar(e.target)) {
          e.preventDefault();
          if (!e.repeat) findActionBar(e.target).click();
          return;
        }
        if (!menu) {
          if (e.key === 'Escape') {
            if (previewAnchor) hidePreview();
            if (activeAvailabilityDay) {
              var availabilitySwitch = activeAvailabilityDay.querySelector('[data-gantt-daily-switch]');
              setAvailabilityDay(null);
              availabilitySwitch.focus({preventScroll:true});
            }
          }
          if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) onBarContextMenu(e);
          return;
        }
        if (e.key === 'Escape') {
          e.preventDefault();
          var deeToggle = menu.querySelector('.gantt-dee-toggle[aria-expanded="true"]');
          if (deeToggle) {
            toggleDeeMenu(deeToggle);
            deeToggle.focus({preventScroll: true});
          } else {
            closeBarMenu(true);
          }
        } else if (menu.contains(e.target) && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
          e.preventDefault();
          var buttons = Array.from(menu.querySelectorAll('button')).filter(function(item) {
            return item.getClientRects().length > 0;
          });
          var delta = e.key === 'ArrowDown' ? 1 : -1;
          buttons[(buttons.indexOf(e.target) + delta + buttons.length) % buttons.length].focus();
        }
      }

      function onMenuFocus(e) {
        if (e.target === actionButton || e.target.matches('[data-gantt-clipboard]') ||
            (menu && menu.contains(e.target)) || (preview && preview.open && preview.contains(e.target))) return;
        var staff = findStaffPreview(e.target);
        if (staff && !staffDrag && !s.dataset.ganttTimeDragging) {
          hideBarActions();
          showPreview(staff, false);
          return;
        }
        var bar = findActionBar(e.target);
        if (bar && !staffDrag) {
          closeBarMenu();
          showBarActions(bar);
        } else {
          hideBarActions();
        }
      }

      function onClickCapture(e) {
        if (e.target === dailyEvent) return;
        var dailySwitch = e.target.closest('[data-gantt-daily-switch]');
        if (dailySwitch) {
          e.preventDefault();
          e.stopPropagation();
          var dayRow = dailySwitch.closest('[data-gantt-day]');
          if (e.detail) dailySwitch.blur();
          setAvailabilityDay(dayRow === activeAvailabilityDay ? null : dayRow);
          return;
        }
        var dailyButton = e.target.closest('[data-gantt-daily]');
        if (dailyButton && !dailyButton.hidden && dailyEvent && dailyEvent.onclick) {
          e.preventDefault();
          e.stopPropagation();
          if (e.detail) dailyButton.blur();
          saveScroll(dailyButton.closest('[data-gantt-day]'));
          var dailyNonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
          dailyEvent.id = dailyEvent.dataset.ganttDailyEvent + dailyButton.dataset.ganttDaily + ':' + dailyNonce;
          dailyEvent.click();
          return;
        }
        setAvailabilityDay(null);
        if (e.target === actionButton) {
          e.preventDefault();
          e.stopPropagation();
          toggleBarMenu();
          return;
        }

        if (menu && menu.contains(e.target)) {
          var option = e.target.closest('button');
          if (option) {
            e.preventDefault();
            e.stopPropagation();
            if (option.classList.contains('gantt-dee-toggle')) {
              toggleDeeMenu(option);
              return;
            }
            closeBarMenu(true);
            if (option.hasAttribute('data-gantt-preview') && actionBar) {
              showPreview(actionBar, true);
            } else if (option.hasAttribute('data-gantt-dee')) {
              if (deeEvent && deeEvent.onclick && actionBar) {
                var deeNonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
                deeEvent.id = deeEvent.dataset.ganttDeeEvent + actionBar.id + ':' + option.dataset.ganttDee + ':' + deeNonce;
                deeEvent.click();
              }
            } else if (option.hasAttribute('data-gantt-linked')) {
              if (linkedEvent && linkedEvent.onclick && actionBar) {
                var linkedNonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
                linkedEvent.id = linkedEvent.dataset.ganttLinkedEvent + actionBar.id + ':' + option.dataset.ganttLinked + ':' + linkedNonce;
                linkedEvent.click();
              }
            } else if (option.getAttribute('data-gantt-history') === 'true') {
              if (historyEvent && historyEvent.onclick && actionBar) {
                var historyNonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
                historyEvent.id = historyEvent.dataset.ganttHistoryEvent + actionBar.id + ':' + historyNonce;
                historyEvent.click();
              }
            } else if (option.getAttribute('data-gantt-delete') === 'true') {
              if (deleteEvent && deleteEvent.onclick && actionBar) {
                var deleteNonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
                deleteEvent.id = deleteEvent.dataset.ganttDeleteEvent + actionBar.id + ':' + deleteNonce;
                deleteEvent.click();
              }
            } else {
              copyBarAction(option);
            }
          }
          return;
        }
        closeBarMenu();

        var link = findActionBar(e.target);
        if (!link) return;
        if (e.detail && (window.gIsDragging || moved || Date.now() < blockBarClickUntil)) {
          e.preventDefault();
          e.stopPropagation();
          return;
        }
        if (bulk) {
          e.preventDefault();
          e.stopPropagation();
          picked.stale = false;
          if (!picked.ids.delete(link.id)) picked.ids.add(link.id);
          paintPicks();
          return;
        }
        // Keep the bar ID stable for drag and search, and let the detector send a new event per click.
        if (barClickEvent && barClickEvent.onclick) {
          e.preventDefault();
          e.stopPropagation();
          if (s.dataset.staffDragToken) saveScroll(link.closest('[data-gantt-day]'));
          var nonce = Date.now().toString(36) + Math.random().toString(36).slice(2);
          barClickEvent.id = barClickEvent.dataset.ganttBarClickEvent + link.id + ':' + nonce;
          barClickEvent.click();
        }
      }

      s.addEventListener('scroll', onScroll);
      s.addEventListener('pointerdown', hidePreview, true);
      if (target) onScroll();
      s.addEventListener('mousedown', onMouseDown, true);
      s.addEventListener('mousemove', onMouseMoveLocal, true);
      window.addEventListener('mousemove', onMouseMoveWin, true);
      s.addEventListener('mouseup', onMouseUp, true);
      s.addEventListener('mouseleave', onMouseLeave, true);
      window.addEventListener('mouseup', onMouseUp, true);
      window.addEventListener('blur', onBlur);

      s.addEventListener('touchstart', onTouchStart, { passive: true, capture: true });
      s.addEventListener('touchmove', onTouchMove, { passive: true, capture: true });
      s.addEventListener('touchend', onTouchEnd, { passive: true, capture: true });

      s.addEventListener('dragstart', onDragStart);
      s.addEventListener('dragover', onStaffDragOver);
      s.addEventListener('drop', onStaffDrop);
      s.addEventListener('dragend', onStaffDragEnd);
      document.addEventListener('click', onClickCapture, true);
      document.addEventListener('keydown', onMenuKeyDown);
      document.addEventListener('focusin', onMenuFocus);
      document.addEventListener('pointerover', onActionsPointerOver);
      document.addEventListener('pointerout', onActionsPointerOut);
      s.addEventListener('contextmenu', onBarContextMenu);
      window.addEventListener('resize', hideBarActions);

      // Follow the app theme in the live iframe. Downloaded HTML keeps its light palette.
      var themeObserver;
      var availabilityPageEvents;
      function detachAvailabilityPageEvents() {
        if (availabilityPageEvents) availabilityPageEvents.abort();
      }
      try {
        if (window.parent !== window) {
          const appDoc = window.parent.document;
          if (dailyEvent) {
            availabilityPageEvents = new AbortController();
            appDoc.addEventListener('click', dismissAvailabilityFromPage,
                                    { capture:true, signal:availabilityPageEvents.signal });
            window.addEventListener('pagehide', detachAvailabilityPageEvents, { once:true });
          }
          const appRoot = appDoc.documentElement;
          if (window.frameElement?.closest('.st-key-gantt_chart_frame')) {
            s.setAttribute('data-gantt-animate', '');
          }
          const applyTheme = () => {
            document.documentElement.dataset.staffTheme = appRoot.dataset.staffTheme || "";
            const appStyle = window.parent.getComputedStyle(appRoot);
            const frameStyle = document.documentElement.style;
            for (const token of ['--staff-ui-font', '--staff-control-radius', '--staff-control-raised', '--staff-control-pressed']) {
              frameStyle.setProperty(token, appStyle.getPropertyValue(token));
            }
            const palette = {
              surface: 'surface', alternate: 'surface-muted', today: 'nav-current',
              header: 'surface-muted', edge: 'border', line: 'line', grid: 'line',
              tick: 'border-strong', 'major-grid': 'border', frame: 'border',
              'day-chip': 'nav-current', 'day-accent': 'nav-accent',
              text: 'text', heading: 'heading', 'menu-bg': 'surface',
              'menu-active': 'nav-current', 'menu-focus': 'nav-accent',
            };
            for (const [part, token] of Object.entries(palette)) {
              frameStyle.setProperty('--gantt-' + part, appStyle.getPropertyValue('--staff-' + token));
            }
          };
          applyTheme();
          themeObserver = new MutationObserver(applyTheme);
          themeObserver.observe(appRoot, { attributes: true, attributeFilter: ['data-staff-theme'] });
        }
      } catch (e) {
        // A standalone chart may be embedded by a page on another origin.
      }

      var shiftBars = s.querySelectorAll?.('a[data-gantt-shifts]') || [];
      function positionShiftLabels() {
        var range = document.createRange();
        shiftBars.forEach(function (bar) {
          var strip = bar.querySelector('.gantt-shift-strip');
          var content = bar.querySelector('.gantt-bar-content');
          var logo = bar.querySelector('.gantt-company-logo');
          var bounds = bar.getBoundingClientRect();
          if (!bounds.width || !bounds.height) return;
          var leftInset = logo ? Math.ceil(logo.getBoundingClientRect().right - bounds.left) + 3 : 5;
          strip.style.setProperty('--gantt-shift-left', leftInset + 'px');

          // Measure visible text without treating the empty part of its line box as occupied.
          var contentBounds = content.getBoundingClientRect();
          var walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
          var occupied = [];
          for (var node = walker.nextNode(); node; node = walker.nextNode()) {
            if (!node.textContent.trim()) continue;
            range.selectNodeContents(node);
            for (var rect of range.getClientRects()) {
              var left = Math.max(contentBounds.left, rect.left);
              var right = Math.min(contentBounds.right, rect.right);
              var top = Math.max(contentBounds.top, rect.top);
              var bottom = Math.min(contentBounds.bottom, rect.bottom);
              if (right > left && bottom > top) occupied.push({left, right, top, bottom});
            }
          }
          var roster = content.querySelector('.gantt-transfer-roster');
          if (roster) occupied.push(roster.getBoundingClientRect());

          function fits(size) {
            strip.style.setProperty('--gantt-shift-size', size + 'px');
            var badge = strip.getBoundingClientRect();
            return badge.width > 0 && badge.height > 0 && strip.scrollWidth <= strip.clientWidth + 1
              && badge.bottom <= bounds.bottom - bar.clientTop
              && !occupied.some(function (rect) {
                return rect.left < badge.right + 1 && rect.right > badge.left - 1
                  && rect.top < badge.bottom && rect.bottom > badge.top;
              });
          }

          var sizes = [26, 20, 16, 12];
          strip.dataset.position = 'top';
          strip.removeAttribute('data-primary-only');
          if (sizes.some(fits)) return;
          strip.setAttribute('data-primary-only', '');
          if (!sizes.some(fits)) strip.dataset.position = 'edge';
        });
      }

      if (shiftBars.length) {
        positionShiftLabels();
        window.addEventListener('resize', positionShiftLabels);
        document.fonts?.ready.then(function () {
          if (s.isConnected) positionShiftLabels();
        });
      }

      window.ganttDragCleanup = function () {
        if (themeObserver) themeObserver.disconnect();
        window.removeEventListener('resize', positionShiftLabels);
        detachAvailabilityPageEvents();
        window.removeEventListener('pagehide', detachAvailabilityPageEvents);
        clearTimeout(onScroll._t);
        hideBarActions();
        s.removeEventListener('scroll', onScroll);
        s.removeEventListener('pointerdown', hidePreview, true);
        s.removeEventListener('mousedown', onMouseDown, true);
        s.removeEventListener('mousemove', onMouseMoveLocal, true);

        window.removeEventListener('mousemove', onMouseMoveWin, true);
        s.removeEventListener('mouseup', onMouseUp, true);
        s.removeEventListener('mouseleave', onMouseLeave, true);
        window.removeEventListener('mouseup', onMouseUp, true);
        window.removeEventListener('blur', onBlur);

        s.removeEventListener('touchstart', onTouchStart, { capture: true });
        s.removeEventListener('touchmove', onTouchMove, { capture: true });
        s.removeEventListener('touchend', onTouchEnd, { capture: true });

        s.removeEventListener('dragstart', onDragStart);
        s.removeEventListener('dragover', onStaffDragOver);
        s.removeEventListener('drop', onStaffDrop);
        s.removeEventListener('dragend', onStaffDragEnd);
        document.removeEventListener('click', onClickCapture, true);
        document.removeEventListener('keydown', onMenuKeyDown);
        document.removeEventListener('focusin', onMenuFocus);
        document.removeEventListener('pointerover', onActionsPointerOver);
        document.removeEventListener('pointerout', onActionsPointerOut);
        s.removeEventListener('contextmenu', onBarContextMenu);
        window.removeEventListener('resize', hideBarActions);
      };
    })();
    """

    b64_js = base64.b64encode(js_code.encode("utf-8")).decode("utf-8")
    html += f"<img src='x' style='display:none;' onerror='eval(atob(\"{b64_js}\"))'>"

    if time_drag_token:
        from gantt_time_drag import controls
        html += controls(time_drag_token)

    return html

