import io
import math
from datetime import date, datetime, timedelta
from functools import partial

import streamlit as st

import config
import gantt_engine


GREEK_MONTHS = {
    1: "Ιανουάριος",
    2: "Φεβρουάριος",
    3: "Μάρτιος",
    4: "Απρίλιος",
    5: "Μάιος",
    6: "Ιούνιος",
    7: "Ιούλιος",
    8: "Αύγουστος",
    9: "Σεπτέμβριος",
    10: "Οκτώβριος",
    11: "Νοέμβριος",
    12: "Δεκέμβριος",
}


def _normalize_hex(color_value, default="F6B26B"):
    raw = str(color_value or default).strip().replace("#", "")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        raw = default
    return raw.upper()


def _font_color_for_fill(hex_color):
    """Επιστρέφει μαύρο ή λευκό ανάλογα με τη φωτεινότητα του φόντου."""
    raw = _normalize_hex(hex_color)
    r = int(raw[0:2], 16)
    g = int(raw[2:4], 16)
    b = int(raw[4:6], 16)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b)
    return "000000" if luminance > 150 else "FFFFFF"


def _time_to_minutes(time_value):
    raw = str(time_value or "00:00")[:5]
    hour, minute = map(int, raw.split(":"))
    if hour < 4:
        hour += 24
    return (hour - 4) * 60 + minute


def _time_to_sort_minutes(time_value):
    raw = str(time_value or "")[:5]
    try:
        hour, minute = map(int, raw.split(":"))
    except Exception:
        return None

    if hour < 4:
        hour += 24

    return hour * 60 + minute


def _slot_index(time_value, slot_minutes=30, mode="floor"):
    minutes = _time_to_minutes(time_value)
    if mode == "ceil":
        return int(math.ceil(minutes / slot_minutes))
    return int(math.floor(minutes / slot_minutes))


def _estimate_bar_row_height(text, merged_columns, base_height=29, max_height=95):
    """
    Υπολογίζει μεγαλύτερο ύψος γραμμής όταν η μπάρα έχει πολλά ονόματα.
    Έτσι το Excel μπορεί να εμφανίσει όλα τα ονόματα με αναδίπλωση κειμένου.
    """
    text = str(text or "")
    merged_columns = max(1, int(merged_columns or 1))
    approx_chars_per_line = max(12, int(merged_columns * 3.1))

    estimated_lines = 1
    for part in text.split("\n"):
        estimated_lines += max(0, math.ceil(len(part) / approx_chars_per_line) - 1)

    comma_bonus = min(3, text.count(",") // 3)
    estimated_lines += comma_bonus

    return min(max_height, max(base_height, 18 + estimated_lines * 13))


def _shorten_text(value, max_len=None):
    """
    Δεν κόβουμε το κείμενο της μπάρας στο Excel.
    Τα πολλά ονόματα εμφανίζονται με wrap μέσα στο συγχωνευμένο κελί
    και αυξάνεται δυναμικά το ύψος της γραμμής.
    """
    return str(value or "")


def _safe_employee_short_names():
    emp_short_names = {}
    for emp in st.session_state.get("employees", []):
        if not isinstance(emp, dict):
            continue
        emp_id = emp.get("id")
        full_name = emp.get("name", "")
        if not emp_id:
            continue
        parts = full_name.split()
        emp_short_names[emp_id] = f"{parts[-1]} {parts[0][0]}." if len(parts) > 1 else full_name
    return emp_short_names


def _employee_name(employee_id, emp_short_names=None):
    if not employee_id:
        return ""
    emp_short_names = emp_short_names or {}
    if employee_id in emp_short_names:
        return emp_short_names[employee_id]

    try:
        import utils
        return utils.get_employee_name(employee_id)
    except Exception:
        return str(employee_id)


def _day_left_label(current_date, assignments_by_date=None):
    """
    Κείμενο πληροφοριών ημέρας για το visual Excel Gantt.

    Περιλαμβάνει:
    - Άδειες ημέρας
    - Αντικαταστάτες
    - ΔΙΑΘΕΣΙΜΟΙ μετά τις 06:00
    - ΜΕΤΑ ΤΑ ΠΡΩΙΝΑ μετά τις 10:00
    """
    emp_short_names = _safe_employee_short_names()
    assignments_by_date = assignments_by_date or st.session_state.get("assignments_by_date", {})
    lines = []

    leaves_today = []
    for leave in st.session_state.get("leaves", []):
        if not isinstance(leave, dict):
            continue

        start_date = leave.get("startDate")
        end_date = leave.get("endDate")
        if not start_date or not end_date:
            continue

        try:
            if start_date <= current_date <= end_date:
                emp_n = _employee_name(leave.get("employeeId"), emp_short_names)
                sub_id = leave.get("substituteId")
                if sub_id:
                    sub_n = _employee_name(sub_id, emp_short_names)
                    leaves_today.append(f"{emp_n} (Αντ: {sub_n})")
                elif emp_n:
                    leaves_today.append(emp_n)
        except Exception:
            continue

    if leaves_today:
        lines.append("Άδειες:")
        lines.extend(leaves_today)

    external_crews = [
        emp for emp in st.session_state.get("employees", [])
        if isinstance(emp, dict)
        and emp.get("status", "Ενεργός") == "Ενεργός"
        and emp.get("is_external_crew", False)
    ]

    available_after_6 = []
    available_after_10 = []
    day_assigns = assignments_by_date.get(current_date, [])
    limit_6 = 6 * 60
    limit_10 = 10 * 60

    for emp in external_crews:
        emp_id = emp.get("id")
        if not emp_id:
            continue

        is_on_leave = False
        for leave in st.session_state.get("leaves", []):
            if not isinstance(leave, dict):
                continue
            try:
                if leave.get("employeeId") == emp_id and leave.get("startDate") <= current_date <= leave.get("endDate"):
                    is_on_leave = True
                    break
            except Exception:
                continue

        if is_on_leave:
            continue

        employee_day_assigns = [
            a for a in day_assigns
            if isinstance(a, dict)
            and a.get("employeeId") == emp_id
            and not a.get("is_cancelled", False)
        ]

        end_minutes = [_time_to_sort_minutes(a.get("endTime")) for a in employee_day_assigns]
        end_minutes = [value for value in end_minutes if value is not None]
        latest_end_minutes = max(end_minutes) if end_minutes else None

        emp_label = emp_short_names.get(emp_id, emp.get("name", ""))

        if latest_end_minutes is None or latest_end_minutes <= limit_6:
            available_after_6.append(emp_label)
        elif latest_end_minutes <= limit_10:
            available_after_10.append(emp_label)

    if available_after_6:
        if lines:
            lines.append("")
        lines.append("ΔΙΑΘΕΣΙΜΟΙ:")
        lines.extend(available_after_6)

    if available_after_10:
        if lines:
            lines.append("")
        lines.append("ΜΕΤΑ ΤΑ ΠΡΩΙΝΑ:")
        lines.extend(available_after_10)

    if not lines:
        lines.append("")

    return "\n".join(lines), len(lines)


def _place_groups_in_lanes(groups, lane_offset=0):
    """
    Τοποθετεί μπάρες σε lanes χωρίς επικάλυψη.
    Επιστρέφει λίστα (group, τελικό_lane_idx) και πόσα lanes χρησιμοποίησε.
    """
    lanes = []
    placed = []

    for group in sorted(groups, key=lambda x: (x.get("StartTime", ""), x.get("EndTime", ""), x.get("Project", ""))):
        start = str(group.get("StartTime", ""))[:5]
        end = str(group.get("EndTime", ""))[:5]

        placed_lane = None
        for lane_idx, lane_end in enumerate(lanes):
            if start >= lane_end:
                lanes[lane_idx] = end
                placed_lane = lane_idx
                break

        if placed_lane is None:
            lanes.append(end)
            placed_lane = len(lanes) - 1

        placed.append((group, lane_offset + placed_lane))

    return placed, len(lanes)


def _is_blue_stack_group(group):
    """
    True για τις μπλε μπάρες που στο HTML Gantt μπαίνουν πάντα στο κάτω μέρος της ημέρας.
    Χρησιμοποιεί το ίδιο BLUE_STACK_HEX από το config.
    """
    blue_stack_hex = str(getattr(config, "BLUE_STACK_HEX", "") or "").lower()
    group_color = str(group.get("ColorHex", "") or "").lower()
    return bool(blue_stack_hex and group_color == blue_stack_hex)


def _build_lanes(day_groups):
    """
    Ίδια λογική στοίβαξης με το HTML Gantt:
    - πρώτα τοποθετούνται όλες οι μη μπλε μπάρες
    - μετά τοποθετούνται οι μπλε μπάρες
    Έτσι οι μπλε μπάρες εμφανίζονται πάντα στο κάτω μέρος της ημέρας και στο Excel.
    """
    non_blue_groups = [group for group in (day_groups or []) if not _is_blue_stack_group(group)]
    blue_groups = [group for group in (day_groups or []) if _is_blue_stack_group(group)]

    non_blue_placed, non_blue_lane_count = _place_groups_in_lanes(non_blue_groups, lane_offset=0)
    blue_placed, blue_lane_count = _place_groups_in_lanes(blue_groups, lane_offset=non_blue_lane_count)

    placed = non_blue_placed + blue_placed
    total_lanes = non_blue_lane_count + blue_lane_count

    return placed, max(1, total_lanes)


def _apply_range_border(ws, min_row, max_row, min_col, max_col, border):
    for row in range(min_row, max_row + 1):
        for col in range(min_col, max_col + 1):
            ws.cell(row=row, column=col).border = border


def _safe_sheet_title(title):
    title = str(title or "Sheet")
    for char in ["\\", "/", "*", "?", ":", "[", "]"]:
        title = title.replace(char, "-")
    return title[:31]


def _week_sheet_title(week_start):
    week_end = week_start + timedelta(days=6)
    return _safe_sheet_title(f"{week_start.strftime('%d-%m')} έως {week_end.strftime('%d-%m')}")


def _month_start(value):
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        value = date.today()
    return date(value.year, value.month, 1)


def _add_months(value, months):
    year = value.year + ((value.month - 1 + months) // 12)
    month = ((value.month - 1 + months) % 12) + 1
    return date(year, month, 1)


def _month_label(value):
    return f"{GREEK_MONTHS.get(value.month, value.strftime('%B'))} {value.year}"


def _month_options(assignments_by_date, default_date):
    dates = [key for key in (assignments_by_date or {}).keys() if isinstance(key, date)]
    default_month = _month_start(default_date)

    if dates:
        first_month = _add_months(_month_start(min(dates)), -1)
        last_month = _add_months(_month_start(max(dates)), 3)
    else:
        first_month = _add_months(default_month, -6)
        last_month = _add_months(default_month, 12)

    if default_month < first_month:
        first_month = default_month
    if default_month > last_month:
        last_month = default_month

    options = []
    cursor = first_month
    while cursor <= last_month:
        options.append(cursor)
        cursor = _add_months(cursor, 1)

    return options


def _week_starts_for_month(month_start):
    first_day = _month_start(month_start)
    last_day = _add_months(first_day, 1) - timedelta(days=1)

    first_week_start = first_day - timedelta(days=first_day.weekday())
    last_week_start = last_day - timedelta(days=last_day.weekday())

    weeks = []
    cursor = first_week_start
    while cursor <= last_week_start:
        weeks.append(cursor)
        cursor += timedelta(days=7)

    return weeks


def _render_week_to_sheet(wb, ws, wk_groups, start_of_week, assignments_by_date=None, slot_minutes=30, *, day_labels=None):
    """
    Ζωγραφίζει μία εβδομάδα σε ένα worksheet.
    Χρησιμοποιείται και στην εβδομαδιαία και στη μηνιαία εξαγωγή.
    """
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    # Χρονικό εύρος όπως το HTML Gantt: 04:00 έως 00:00.
    start_hour = 4
    total_minutes = 20 * 60
    slot_count = total_minutes // slot_minutes

    # Στήλες A-D είναι οι πληροφορίες ημέρας. Οι ώρες ξεκινούν από E.
    day_col = 1
    date_col = 2
    info_col = 3
    spacer_col = 4
    first_time_col = 5
    last_time_col = first_time_col + slot_count - 1

    # --- Παλέτα από το screenshot ---
    dark_green = "4F7F35"
    medium_green = "93C47D"
    light_green = "D9EAD3"
    very_light_green = "EAF4E3"
    header_orange = "F9B233"
    bar_orange = "F6B26B"
    pale_yellow = "FFE599"
    bright_green = "00F000"
    purple_separator = "4C1130"
    dark_text = "1F1F1F"
    red = "DC2626"

    # Fills
    dark_green_fill = PatternFill("solid", fgColor=dark_green)
    medium_green_fill = PatternFill("solid", fgColor=medium_green)
    light_green_fill = PatternFill("solid", fgColor=light_green)
    very_light_green_fill = PatternFill("solid", fgColor=very_light_green)
    orange_header_fill = PatternFill("solid", fgColor=header_orange)
    pale_yellow_fill = PatternFill("solid", fgColor=pale_yellow)
    bright_green_fill = PatternFill("solid", fgColor=bright_green)

    # Borders
    thin_grid = Side(style="thin", color="B6D7A8")
    dark_side = Side(style="medium", color="274E13")
    purple_side = Side(style="thick", color=purple_separator)
    red_side = Side(style="medium", color=red)
    black_side = Side(style="thin", color="000000")

    grid_border = Border(left=thin_grid, right=thin_grid, top=thin_grid, bottom=thin_grid)
    green_border = Border(left=dark_side, right=dark_side, top=dark_side, bottom=dark_side)
    normal_bar_border = Border(left=black_side, right=black_side, top=black_side, bottom=black_side)
    general_bar_border = Border(left=red_side, right=red_side, top=red_side, bottom=red_side)

    # --- Τίτλος ---
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last_time_col)
    title_cell = ws.cell(row=1, column=1)
    title_cell.value = "ΠΡΟΓΡΑΜΜΑ GANTT"
    title_cell.fill = dark_green_fill
    title_cell.font = Font(color="FFFFFF", bold=True, size=14)
    title_cell.alignment = Alignment(horizontal="center", vertical="center")
    title_cell.border = green_border

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=last_time_col)
    subtitle_cell = ws.cell(row=2, column=1)
    subtitle_cell.value = f"Εβδομάδα: {start_of_week.strftime('%d/%m/%Y')} - {(start_of_week + timedelta(days=6)).strftime('%d/%m/%Y')}"
    subtitle_cell.fill = light_green_fill
    subtitle_cell.font = Font(color=dark_text, bold=True, size=10)
    subtitle_cell.alignment = Alignment(horizontal="center", vertical="center")
    subtitle_cell.border = grid_border

    # --- Αριστερές κεφαλίδες ---
    headers = {
        day_col: "ΗΜΕΡΑ",
        date_col: "ΗΜ/ΝΙΑ",
        info_col: "ΑΔΕΙΕΣ / ΔΙΑΘΕΣΙΜΑ",
        spacer_col: "ΠΡΟΓΡΑΜΜΑ",
    }

    for col, label in headers.items():
        ws.merge_cells(start_row=3, start_column=col, end_row=4, end_column=col)
        cell = ws.cell(row=3, column=col)
        cell.value = label
        cell.fill = orange_header_fill if col == spacer_col else medium_green_fill
        cell.font = Font(color=dark_text, bold=True, size=8)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        _apply_range_border(ws, 3, 4, col, col, green_border)

    # --- Κεφαλίδες ωρών ---
    for hour_offset in range(20):
        col_start = first_time_col + (hour_offset * (60 // slot_minutes))
        col_end = col_start + (60 // slot_minutes) - 1
        label_hour = start_hour + hour_offset
        label = f"{label_hour:02d}:00" if label_hour < 24 else "00:00"

        ws.merge_cells(start_row=3, start_column=col_start, end_row=3, end_column=col_end)
        cell = ws.cell(row=3, column=col_start)
        cell.value = label
        cell.fill = orange_header_fill
        cell.font = Font(bold=True, color=dark_text, size=8)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        _apply_range_border(ws, 3, 3, col_start, col_end, grid_border)

    for slot in range(slot_count):
        col = first_time_col + slot
        minute_from_start = slot * slot_minutes
        hour = start_hour + (minute_from_start // 60)
        minute = minute_from_start % 60
        if hour >= 24:
            hour -= 24

        cell = ws.cell(row=4, column=col)
        cell.value = f"{hour:02d}:{minute:02d}"
        cell.fill = orange_header_fill
        cell.font = Font(color=dark_text, size=7)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = grid_border

    # --- Διαστάσεις ---
    ws.column_dimensions["A"].width = 5
    ws.column_dimensions["B"].width = 11
    ws.column_dimensions["C"].width = 15
    ws.column_dimensions["D"].width = 14
    for col in range(first_time_col, last_time_col + 1):
        ws.column_dimensions[get_column_letter(col)].width = 3.7

    ws.row_dimensions[1].height = 23
    ws.row_dimensions[2].height = 18
    ws.row_dimensions[3].height = 18
    ws.row_dimensions[4].height = 16

    day_names_gr = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]

    current_row = 5
    for day_idx in range(7):
        current_date = start_of_week + timedelta(days=day_idx)
        day_name = day_names_gr[day_idx]

        day_groups = [
            group for group in (wk_groups or {}).values()
            if group.get("Date") == current_date
        ]

        if day_labels is None:
            day_info_text, day_info_lines = _day_left_label(current_date, assignments_by_date=assignments_by_date)
        else:
            day_info_text, day_info_lines = day_labels[current_date]
        placed_groups, lane_count = _build_lanes(day_groups)

        min_rows_for_label = max(1, math.ceil(day_info_lines / 2.2))
        lane_count = max(lane_count, min_rows_for_label)

        day_start_row = current_row
        day_end_row = current_row + lane_count - 1

        # A: ημέρα κάθετα
        ws.merge_cells(start_row=day_start_row, start_column=day_col, end_row=day_end_row, end_column=day_col)
        day_cell = ws.cell(row=day_start_row, column=day_col)
        day_cell.value = day_name
        day_cell.fill = dark_green_fill
        day_cell.font = Font(color="FFFFFF", bold=True, size=9)
        day_cell.alignment = Alignment(horizontal="center", vertical="center", textRotation=90)
        _apply_range_border(ws, day_start_row, day_end_row, day_col, day_col, green_border)

        # B: ημερομηνία
        ws.merge_cells(start_row=day_start_row, start_column=date_col, end_row=day_end_row, end_column=date_col)
        date_cell = ws.cell(row=day_start_row, column=date_col)
        date_cell.value = current_date.strftime("%d/%m/%Y")
        date_cell.fill = medium_green_fill
        date_cell.font = Font(color=dark_text, bold=True, size=8)
        date_cell.alignment = Alignment(horizontal="center", vertical="center", textRotation=90)
        _apply_range_border(ws, day_start_row, day_end_row, date_col, date_col, green_border)

        # C: άδειες / διαθέσιμοι
        ws.merge_cells(start_row=day_start_row, start_column=info_col, end_row=day_end_row, end_column=info_col)
        info_cell = ws.cell(row=day_start_row, column=info_col)
        info_cell.value = day_info_text
        info_cell.fill = bright_green_fill if ("ΔΙΑΘΕΣΙΜΟΙ" in day_info_text or "ΜΕΤΑ ΤΑ ΠΡΩΙΝΑ" in day_info_text) else pale_yellow_fill
        info_cell.font = Font(color=dark_text, bold=True, size=7)
        info_cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
        _apply_range_border(ws, day_start_row, day_end_row, info_col, info_col, green_border)

        # D: spacer/label όπως το δείγμα
        ws.merge_cells(start_row=day_start_row, start_column=spacer_col, end_row=day_end_row, end_column=spacer_col)
        spacer_cell = ws.cell(row=day_start_row, column=spacer_col)
        spacer_cell.value = ""
        spacer_cell.fill = light_green_fill
        spacer_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        _apply_range_border(ws, day_start_row, day_end_row, spacer_col, spacer_col, green_border)

        # Grid φόντου
        for row in range(day_start_row, day_end_row + 1):
            ws.row_dimensions[row].height = 29
            for col in range(first_time_col, last_time_col + 1):
                cell = ws.cell(row=row, column=col)
                cell.fill = very_light_green_fill
                cell.border = grid_border

        # Μπάρες
        for group, lane_idx in placed_groups:
            row = day_start_row + lane_idx
            start_slot = _slot_index(group.get("StartTime"), slot_minutes=slot_minutes, mode="floor")
            end_slot = _slot_index(group.get("EndTime"), slot_minutes=slot_minutes, mode="ceil")

            start_slot = max(0, min(slot_count - 1, start_slot))
            end_slot = max(start_slot + 1, min(slot_count, end_slot))

            col_start = first_time_col + start_slot
            col_end = first_time_col + end_slot - 1

            project = str(group.get("Project", "")).upper()
            employees = ", ".join(group.get("Employees", [])).upper()
            notes = str(group.get("Notes", "") or "").upper()
            arrival = group.get("ArrivalTime", "")

            parts = []
            if arrival:
                parts.append(f"[Προσ: {arrival}]")
            parts.append(f"{group.get('StartTime')}-{group.get('EndTime')}")
            parts.append(project)
            if employees:
                parts.append(employees)
            if notes:
                parts.append(f"({notes})")

            bar_text = _shorten_text(" | ".join(parts))
            fill_hex = _normalize_hex(group.get("ColorHex"), default=bar_orange)

            ws.merge_cells(start_row=row, start_column=col_start, end_row=row, end_column=col_end)
            bar_cell = ws.cell(row=row, column=col_start)
            bar_cell.value = bar_text
            bar_cell.fill = PatternFill("solid", fgColor=fill_hex)
            bar_cell.font = Font(bold=True, color=_font_color_for_fill(fill_hex), size=7)
            bar_cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True, shrink_to_fit=False)

            required_height = _estimate_bar_row_height(
                bar_text,
                merged_columns=(col_end - col_start + 1),
                base_height=29,
                max_height=95,
            )
            current_height = ws.row_dimensions[row].height or 29
            if required_height > current_height:
                ws.row_dimensions[row].height = required_height

            is_general = bool(group.get("IsGeneral", False) or group.get("is_general", False))
            _apply_range_border(
                ws,
                row,
                row,
                col_start,
                col_end,
                general_bar_border if is_general else normal_bar_border,
            )

        # Μωβ διαχωριστικό ημέρας, όπως στο δείγμα.
        for col in range(1, last_time_col + 1):
            cell = ws.cell(row=day_end_row, column=col)
            cell.border = Border(
                left=cell.border.left,
                right=cell.border.right,
                top=cell.border.top,
                bottom=purple_side,
            )

        current_row = day_end_row + 1

    # Πάγωμα τίτλων/headers.
    ws.freeze_panes = "E5"

    # Print / view setup
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True


def _generate_week_groups_for_export(week_start, assignments_by_date):
    _, wk_groups, _ = gantt_engine.generate_gantt_chart(
        week_start,
        1,
        False,
        f"excel_export_{week_start.isoformat()}",
        assignments_by_date,
        st.session_state.get("leaves", []),
        st.session_state.get("employees", []),
        st.session_state.get("projects", []),
        st.session_state.get("emp_map", {}),
        st.session_state.get("proj_map", {}),
    )
    return wk_groups


def create_visual_gantt_excel(wk_groups, start_of_week, slot_minutes=30, assignments_by_date=None, *, day_labels=None):
    """Δημιουργεί Excel τύπου Gantt για μία εβδομάδα."""
    try:
        from openpyxl import Workbook
    except Exception as exc:
        raise RuntimeError("Λείπει το openpyxl από το περιβάλλον.") from exc

    wb = Workbook()
    ws = wb.active
    ws.title = _week_sheet_title(start_of_week)
    _render_week_to_sheet(
        wb,
        ws,
        wk_groups,
        start_of_week,
        assignments_by_date=assignments_by_date,
        slot_minutes=slot_minutes,
        day_labels=day_labels,
    )

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def create_visual_gantt_month_excel(assignments_by_date, selected_month, slot_minutes=30):
    """Δημιουργεί Excel με όλες τις εβδομάδες του επιλεγμένου μήνα σε ξεχωριστές καρτέλες."""
    try:
        from openpyxl import Workbook
    except Exception as exc:
        raise RuntimeError("Λείπει το openpyxl από το περιβάλλον.") from exc

    selected_month = _month_start(selected_month)
    week_starts = _week_starts_for_month(selected_month)

    wb = Workbook()
    first_sheet = wb.active

    for index, week_start in enumerate(week_starts):
        ws = first_sheet if index == 0 else wb.create_sheet()
        ws.title = _week_sheet_title(week_start)

        wk_groups = _generate_week_groups_for_export(week_start, assignments_by_date)
        _render_week_to_sheet(
            wb,
            ws,
            wk_groups,
            week_start,
            assignments_by_date=assignments_by_date,
            slot_minutes=slot_minutes,
        )

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer.getvalue()


def prepare_visual_gantt_download(wk_groups, start_of_week):
    # The download thread cannot read Streamlit's session state. Keep the labels
    # from the same chart snapshot as the groups.
    week = [start_of_week + timedelta(days=offset) for offset in range(7)]
    day_labels = {day: _day_left_label(day) for day in week}
    return partial(create_visual_gantt_excel, wk_groups, start_of_week, day_labels=day_labels)


def render_visual_gantt_excel_export(wk_groups, start_of_week, *, get_download=None):
    """Κουμπί εξαγωγής οπτικού Gantt σε Excel με συγχωνευμένα κελιά για την τρέχουσα εβδομάδα."""
    if not wk_groups:
        return

    if get_download is None:
        get_download = prepare_visual_gantt_download(wk_groups, start_of_week)
    st.download_button(
        label="📊 Εξαγωγή Gantt σε Excel με μπάρες",
        data=get_download,
        on_click="ignore",
        file_name=f"Gantt_Bars_{start_of_week.strftime('%d_%m_%Y')}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )


def render_visual_gantt_month_export(assignments_by_date, default_date):
    """Επιλογή μήνα και εξαγωγή όλων των εβδομάδων του μήνα σε ξεχωριστά sheets."""
    assignments_by_date = assignments_by_date or {}
    default_month = _month_start(default_date)
    month_options = _month_options(assignments_by_date, default_month)

    try:
        default_index = month_options.index(default_month)
    except ValueError:
        default_index = 0

    card = st.container(key="gantt_excel_month")
    card.html("""
        <header class="gantt-export-heading">
            <span aria-hidden="true">📅</span>
            <h4>Μηνιαία εξαγωγή Gantt σε Excel</h4>
        </header>
    """)

    col_month, col_button = card.columns([2, 1], vertical_alignment="bottom")
    with col_month:
        selected_month = st.selectbox(
            "Μήνας εξαγωγής",
            options=month_options,
            index=default_index,
            format_func=_month_label,
            key="visual_gantt_month_export_month",
        )

    with col_button:
        create_clicked = st.button(
            "Δημιουργία μηνιαίου Excel",
            key="visual_gantt_month_export_create_btn",
            use_container_width=True,
        )

    if create_clicked:
        try:
            data = create_visual_gantt_month_excel(assignments_by_date, selected_month)
            st.session_state["visual_gantt_month_excel_bytes"] = data
            st.session_state["visual_gantt_month_excel_filename"] = (
                f"Gantt_Month_{selected_month.strftime('%Y_%m')}.xlsx"
            )
            st.session_state["visual_gantt_month_excel_label"] = _month_label(selected_month)
        except Exception as exc:
            card.warning(f"Δεν ήταν δυνατή η δημιουργία του μηνιαίου Excel Gantt: {exc}")
            st.session_state.pop("visual_gantt_month_excel_bytes", None)
            st.session_state.pop("visual_gantt_month_excel_filename", None)
            st.session_state.pop("visual_gantt_month_excel_label", None)

    if st.session_state.get("visual_gantt_month_excel_bytes"):
        month_label = st.session_state.get("visual_gantt_month_excel_label", "")
        card.download_button(
            label=f"⬇️ Κατέβασμα μηνιαίου Excel {month_label}",
            data=st.session_state["visual_gantt_month_excel_bytes"],
            file_name=st.session_state.get(
                "visual_gantt_month_excel_filename",
                f"Gantt_Month_{selected_month.strftime('%Y_%m')}.xlsx",
            ),
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="visual_gantt_month_export_download_btn",
            use_container_width=True,
        )


# --- ΗΜΕΡΗΣΙΑ ΕΞΑΓΩΓΗ ΕΡΓΑΖΟΜΕΝΩΝ / ΕΡΓΩΝ / ΩΡΑΡΙΩΝ ---
# Τα υπόλοιπα εργαλεία εξαγωγής Gantt παραμένουν ανεπηρέαστα.
def _employee_day_minutes(value):
    """Ωρα HH:MM -> λεπτά από τα μεσάνυχτα. None για άκυρη τιμή."""
    from datetime import time as time_type

    if isinstance(value, datetime):
        value = value.time()
    if isinstance(value, time_type):
        return value.hour * 60 + value.minute

    raw = str(value or "").strip()
    try:
        hours, minutes = map(int, raw[:5].split(":"))
    except (ValueError, TypeError):
        return None
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        return None
    return hours * 60 + minutes


def build_employee_day_schedule_rows(assignments, employees, projects, selected_day):
    """
    Επιστρέφει αναλυτικές βάρδιες και σύνοψη εργαζομένων για συγκεκριμένη ημερομηνία.
    Περιλαμβάνει όλες τις προγραμματισμένες μη ακυρωμένες βάρδιες,
    ακόμη και από επαναλαμβανόμενα έργα, ανεξάρτητα από το οπτικό φίλτρο Gantt.
    """
    from collections import defaultdict
    import utils
    import placement_hours

    emp_names = {str(e.get("id")): str(e.get("name") or "Άγνωστος εργαζόμενος")
                 for e in employees if isinstance(e, dict)}
    proj_names = {str(p.get("id")): str(p.get("name") or "Άγνωστο έργο")
                  for p in projects if isinstance(p, dict)}

    details = []
    for a in assignments or []:
        if not isinstance(a, dict) or a.get("is_cancelled", False):
            continue
        if utils.safe_date_parse(a.get("date")) != selected_day:
            continue
        eid = a.get("employeeId")
        if eid is None or str(eid).strip() == "":
            continue  # Χωρίς προσωπικό

        start_minutes = _employee_day_minutes(a.get("startTime"))
        end_minutes = _employee_day_minutes(a.get("endTime"))
        if start_minutes is None or end_minutes is None:
            continue  # Ακυρο ωράριο, όχι πλασματικές ώρες
        duration_minutes = placement_hours.counted_minutes(a)
        if duration_minutes == 0 and placement_hours.split_notes(a.get("notes"))[1] is None:
            continue

        employee_name = emp_names.get(str(eid), "Άγνωστος εργαζόμενος")
        project_name = proj_names.get(str(a.get("projectId")), "Άγνωστο έργο")
        arrival = _employee_day_minutes(a.get("arrivalTime"))
        details.append({
            "employee_id": str(eid),
            "employee": employee_name,
            "project": project_name,
            "start": f"{start_minutes // 60:02d}:{start_minutes % 60:02d}",
            "end": f"{end_minutes // 60:02d}:{end_minutes % 60:02d}",
            "arrival": f"{arrival // 60:02d}:{arrival % 60:02d}" if arrival is not None else "",
            "minutes": duration_minutes,
            "assignment_id": str(a.get("id") or ""),
        })

    details.sort(key=lambda r: (r["employee"].casefold(), r["start"], r["project"].casefold(), r["assignment_id"]))
    grouped = defaultdict(list)
    for r in details:
        grouped[r["employee_id"]].append(r)

    summary = []
    for eid, shifts in grouped.items():
        summary.append({
            "employee_id": eid,
            "employee": shifts[0]["employee"],
            "shifts": shifts,
            "minutes": sum(r["minutes"] for r in shifts),
        })
    summary.sort(key=lambda r: (r["employee"].casefold(), r["employee_id"]))
    return summary, details


def create_employee_day_excel(assignments, employees, projects, selected_day):
    """Δημιουργεί καλομορφοποιημένο Excel δύο φύλλων· επιστρέφει bytes και μετρήσεις."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    summary, details = build_employee_day_schedule_rows(assignments, employees, projects, selected_day)
    if not details:
        return None, 0, 0

    wb = Workbook()
    ws = wb.active
    ws.title = "Σύνοψη Εργαζομένων"
    wd = wb.create_sheet("Αναλυτικές Βάρδιες")

    navy = "14283F"
    teal = "087F8C"
    grey = "EAF0F4"
    white = "FFFFFF"
    text_color = "263747"
    border_color = "DFE7EC"
    thin = Side(style="hair", color=border_color)
    edge = Border(bottom=thin)

    def safe_text(value):
        """Αποτρέπει εκτέλεση Excel formulas από ονοματεπώνυμα/έργα."""
        return str(value or "")

    def put_text(ws_, cell_ref, value):
        c = ws_[cell_ref]
        c.value = safe_text(value)
        c.data_type = "s"
        return c

    def setup_sheet(ws_, title, ncols):
        last = get_column_letter(ncols)
        ws_.merge_cells(f"A1:{last}1")
        c = put_text(ws_, "A1", title)
        c.font = Font(name="Calibri", size=16, bold=True, color=white)
        c.fill = PatternFill("solid", fgColor=navy)
        c.alignment = Alignment(horizontal="left", vertical="center", indent=1)
        for row in ws_.iter_rows(min_row=1, max_row=1, max_col=ncols):
            for cell in row:
                cell.fill = PatternFill("solid", fgColor=navy)
        ws_.row_dimensions[1].height = 38

        ws_.merge_cells(f"A2:{last}2")
        c = put_text(ws_, "A2", f"Ημερομηνία: {selected_day.strftime('%d/%m/%Y')}   |   Συνολικοί εργαζόμενοι: {len(summary)}   |   Βάρδιες: {len(details)}")
        c.font = Font(name="Calibri", size=10, color=text_color)
        c.alignment = Alignment(vertical="center", indent=1)
        ws_.row_dimensions[2].height = 25
        ws_.row_dimensions[3].height = 10

    def header(ws_, labels):
        for col, lbl in enumerate(labels, 1):
            c = put_text(ws_, f"{get_column_letter(col)}4", lbl)
            c.fill = PatternFill("solid", fgColor=teal)
            c.font = Font(name="Calibri", size=10, bold=True, color=white)
            c.alignment = Alignment(vertical="center", horizontal="left", wrap_text=True)
        ws_.row_dimensions[4].height = 30
        ws_.sheet_view.showGridLines = False
        ws_.sheet_view.zoomScale = 90
        ws_.freeze_panes = "C5"

    def body_row(ws_, rownum, ncols, height=28):
        ws_.row_dimensions[rownum].height = height
        if rownum % 2 == 0:
            fill = PatternFill("solid", fgColor="F5F8FA")
        else:
            fill = PatternFill("solid", fgColor=white)
        for col in range(1, ncols + 1):
            c = ws_.cell(rownum, col)
            c.fill = fill
            c.border = edge
            c.font = Font(name="Calibri", size=10, color=text_color)
            c.alignment = Alignment(vertical="center", wrap_text=True)

    setup_sheet(ws, "ΗΜΕΡΗΣΙΑ ΑΠΑΣΧΟΛΗΣΗ ΠΡΟΣΩΠΙΚΟΥ", 5)
    header(ws, ["Α/Α", "Ονοματεπώνυμο", "Έργα απασχόλησης", "Ωράρια ανά έργο", "Σύνολο ωρών"])
    for idx, item in enumerate(summary, 1):
        row = idx + 4
        shifts = item["shifts"]
        body_row(ws, row, 5, height=min(190, max(29, 15 + len(shifts) * 18)))
        ws.cell(row, 1, idx)
        put_text(ws, f"B{row}", item["employee"])
        put_text(ws, f"C{row}", "\n".join(f"{n}. {s['project']}" for n, s in enumerate(shifts, 1)))
        put_text(ws, f"D{row}", "\n".join(f"{n}. {s['start']}–{s['end']} ({s['minutes'] / 60:.2f} ώρ.)" for n, s in enumerate(shifts, 1)))
        ws.cell(row, 5, item["minutes"] / 60)
        ws.cell(row, 5).number_format = '0.00 "ώρ."'
        ws.cell(row, 5).font = Font(name="Calibri", size=11, bold=True, color=navy)
        ws.cell(row, 5).alignment = Alignment(horizontal="center", vertical="center")

    total_row = len(summary) + 5
    for col in range(1, 6):
        c = ws.cell(total_row, col)
        c.fill = PatternFill("solid", fgColor=grey)
        c.font = Font(name="Calibri", size=11, bold=True, color=navy)
        c.alignment = Alignment(vertical="center")
    ws.merge_cells(start_row=total_row, start_column=1, end_row=total_row, end_column=4)
    put_text(ws, f"A{total_row}", "ΣΥΝΟΛΟ ΠΡΟΓΡΑΜΜΑΤΙΣΜΕΝΩΝ ΩΡΩΝ")
    ws.cell(total_row, 5, sum(s["minutes"] for s in summary) / 60)
    ws.cell(total_row, 5).number_format = '0.00 "ώρ."'
    ws.cell(total_row, 5).font = Font(name="Calibri", size=11, bold=True, color=navy)
    ws.row_dimensions[total_row].height = 29
    for col, width in {"A": 7, "B": 31, "C": 39, "D": 38, "E": 20}.items():
        ws.column_dimensions[col].width = width
    ws.auto_filter.ref = f"A4:E{len(summary) + 4}"
    ws.print_title_rows = "1:4"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    setup_sheet(wd, "ΑΝΑΛΥΤΙΚΕΣ ΒΑΡΔΙΕΣ ΗΜΕΡΑΣ", 7)
    header(wd, ["Α/Α", "Ονοματεπώνυμο", "Έργο", "Έναρξη", "Λήξη", "Ώρες", "Προσέλευση"])
    for idx, shift in enumerate(details, 1):
        row = idx + 4
        body_row(wd, row, 7)
        wd.cell(row, 1, idx)
        put_text(wd, f"B{row}", shift["employee"])
        put_text(wd, f"C{row}", shift["project"])
        put_text(wd, f"D{row}", shift["start"])
        put_text(wd, f"E{row}", shift["end"])
        wd.cell(row, 6, shift["minutes"] / 60)
        wd.cell(row, 6).number_format = '0.00 "ώρ."'
        put_text(wd, f"G{row}", shift["arrival"])
    for col, width in {"A": 7, "B": 32, "C": 38, "D": 15, "E": 15, "F": 16, "G": 18}.items():
        wd.column_dimensions[col].width = width
    wd.auto_filter.ref = f"A4:G{len(details) + 4}"
    wd.print_title_rows = "1:4"
    wd.sheet_properties.pageSetUpPr.fitToPage = True
    wd.page_setup.fitToWidth = 1
    wd.page_setup.fitToHeight = 0

    # Η επιλογή των ωρών είναι αθροιστική σε όλες τις βάρδιες του εργαζομένου.
    wb.calculation.fullCalcOnLoad = True
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue(), len(summary), len(details)


def render_employee_day_excel_export(default_date):
    """Επιλογή ημέρας και λήψη ημερήσιου Excel ανά εργαζόμενο στο κύριο Gantt."""
    card = st.container(key="gantt_excel_daily")
    card.html("""
        <header class="gantt-export-heading">
            <span aria-hidden="true">📋</span>
            <h4>Εξαγωγή ημερήσιου προγράμματος εργαζομένων</h4>
        </header>
    """)
    col_date, col_create = card.columns([2, 1], vertical_alignment="bottom")
    with col_date:
        selected_day = st.date_input(
            "Ημερομηνία προγράμματος",
            value=default_date,
            key="employee_day_excel_date",
        )
    with col_create:
        clicked = st.button(
            "Δημιουργία Excel ημέρας",
            use_container_width=True,
            key="employee_day_excel_create",
        )

    if clicked:
        try:
            data, emp_count, shift_count = create_employee_day_excel(
                st.session_state.get("assignments", []),
                st.session_state.get("employees", []),
                st.session_state.get("projects", []),
                selected_day,
            )
        except Exception as exc:
            st.session_state.pop("employee_day_excel_result", None)
            card.error(f"Αποτυχία δημιουργίας Excel ημέρας: {exc}")
        else:
            if data is None:
                st.session_state.pop("employee_day_excel_result", None)
                card.info("Δεν υπάρχουν μη ακυρωμένες βάρδιες με ορισμένο προσωπικό για αυτή την ημέρα.")
            else:
                st.session_state["employee_day_excel_result"] = {
                    "date": selected_day,
                    "data_version": st.session_state.get("local_gantt_version", 0),
                    "bytes": data,
                    "employees": emp_count,
                    "shifts": shift_count,
                }

    report = st.session_state.get("employee_day_excel_result")
    if (report
            and report.get("date") == selected_day
            and report.get("data_version") == st.session_state.get("local_gantt_version", 0)):
        card.caption(
            f"{report['employees']} εργαζόμενοι · {report['shifts']} βάρδιες · "
            "2 φύλλα: Σύνοψη και Αναλυτικές Βάρδιες"
        )
        card.download_button(
            "⬇️ Κατέβασμα ημερήσιου Excel",
            data=report["bytes"],
            file_name=f"Ergazomenoi_Erga_{selected_day.strftime('%Y_%m_%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="employee_day_excel_download",
        )

