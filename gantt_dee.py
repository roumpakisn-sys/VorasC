"""Prepare printable work confirmations from a scheduled Gantt bar."""

from base64 import b64encode
import gzip
import json
from functools import lru_cache
from pathlib import Path
import re
import unicodedata


EVENT_PREFIX = "gantt_bar_dee:"
MASOUTIS = "masoutis"
GENERAL = "general"
MANIFEST = "manifest"
NEXT_STEP = "nextstep"
TRUEWORK = "truework"
TITLES = {
    MASOUTIS: "GLOBE ΔΕΕ ΜΑΣΟΥΤΗ",
    GENERAL: "ΔΕΕ GLOBE",
    MANIFEST: "ΔΕΕ MANIFEST",
    NEXT_STEP: "ΔΕΕ NEXT STEP",
    TRUEWORK: "ΔΕΕ TRUEWORK",
}
SHEETS = {
    MASOUTIS: ("Επιβεβαίωση εργασίας", "Γενικός καθαρισμός", "Ομάδα και ώρες"),
    GENERAL: ("Επιβεβαίωση εργασίας", "Κατάστημα / κτίριο και ομάδα"),
    MANIFEST: ("Δελτίο εργασίας",),
    NEXT_STEP: ("Επιβεβαίωση εργασιών",),
    TRUEWORK: ("Βεβαίωση παράδοσης έργου",),
}
MENU = (
    "<div class='gantt-dee-options'>"
    "<button type='button' class='gantt-dee-toggle' aria-expanded='false' aria-controls='gantt-dee-templates'>ΔΕΕ</button>"
    "<div id='gantt-dee-templates' class='gantt-dee-templates' role='group' aria-label='Πρότυπα ΔΕΕ' hidden>"
    + "".join(
        f"<button type='button' data-gantt-dee='{variant}'>{title}</button>"
        for variant, title in TITLES.items()
    )
    + "</div></div>"
)
LINK = (
    "<a href='javascript:void(0);' id='gantt-dee-event' "
    f"data-gantt-dee-event='{EVENT_PREFIX}' hidden></a>"
)
_TEMPLATE = Path(__file__).with_name("assets") / "dee_globe.html"
_STORE_CODE = re.compile(r"^(?P<name>.+?)\s*\((?P<code>[0-9]+)\)\s*$")


@lru_cache(maxsize=len(TITLES))
def _template(variant):
    title = TITLES[variant]
    extra_tools = extra_scripts = ""
    if variant == MANIFEST:
        sheets = _TEMPLATE.with_name("dee_manifest.html").read_text(encoding="utf-8")
    elif variant == TRUEWORK:
        background = _TEMPLATE.with_name("dee_truework.webp").read_bytes()
        sheets = (_TEMPLATE.with_name("dee_truework.html").read_text(encoding="utf-8")
                  .replace("{{background}}", b64encode(background).decode("ascii")))
        pdf_assets = _TEMPLATE.parent / "truework_pdf"
        vendor = gzip.decompress((pdf_assets / "vendor.js.gz").read_bytes()).decode("utf-8")
        font = b64encode((pdf_assets / "NotoSans.ttf").read_bytes()).decode("ascii")
        exporter = (pdf_assets / "download.js").read_text(encoding="utf-8").replace("{{font}}", font)
        extra_tools = (
            '<button id="fillable-pdf-button" type="button">Λήψη επεξεργάσιμου PDF</button>'
            '<p id="fillable-pdf-status" role="status" aria-live="polite"></p>'
        )
        extra_scripts = f"<script>{vendor}</script>\n<script>{exporter}</script>"
    elif variant == NEXT_STEP:
        logo = _TEMPLATE.with_name("dee_nextstep_logo.webp").read_bytes()
        sheets = (_TEMPLATE.with_name("dee_nextstep.html").read_text(encoding="utf-8")
                  .replace("{{logo}}", b64encode(logo).decode("ascii")))
    else:
        first = _TEMPLATE.with_name("dee_globe_first.html").read_text(encoding="utf-8")
        remaining = _TEMPLATE.with_name(f"dee_globe_{variant}.html").read_text(encoding="utf-8")
        sheets = first + remaining
    selectors = "".join(
        f'<div class="sheet-choice"><label><input type="checkbox" checked value="{number}">'
        f'<span>Φύλλο {number}</span></label><a href="#sheet-{number}">{label}</a></div>'
        for number, label in enumerate(SHEETS[variant], start=1)
    )
    return (_TEMPLATE.read_text(encoding="utf-8")
            .replace("{{title}}", title)
            .replace("{{theme}}", {GENERAL: "dee-orange", MANIFEST: "dee-green"}.get(variant, ""))
            .replace("{{orientation}}", "landscape" if variant == MANIFEST else "portrait")
            .replace("{{staff-script}}", _TEMPLATE.with_name("dee_staff.js").read_text(encoding="utf-8"))
            .replace("{{sheets}}", sheets)
            .replace("{{sheet-selector}}", selectors)
            .replace("{{extra-tools}}", extra_tools)
            .replace("{{extra-scripts}}", extra_scripts))


def _work_description(group, name):
    hint = unicodedata.normalize("NFD", f"{name} {group.get('Project', '')}".upper())
    hint = "".join(char for char in hint if not unicodedata.combining(char))
    if "ΥΑΛΟΠΙΝΑΚ" in hint:
        return "Καθαρισμός υαλοπινάκων"
    if group.get("IsGeneral") or "ΓΕΝΙΚΟ" in hint:
        return "Γενικός καθαρισμός"
    return name


def prefill(group, employees_by_id, variant=MASOUTIS, *, periodic_patterns=()):
    from periodic_visits import get_targets, linked_target, split_notes, task_address

    project = group["Project"]
    store = _STORE_CODE.fullmatch(project) if variant == MASOUTIS else None
    _, link = split_notes(group.get("Notes_Raw"))
    task = {}
    if link:
        targets = {task["id"]: task for task in get_targets(periodic_patterns)}
        task = linked_target(link["task_id"], group.get("ProjectId"), targets) or {}
    address = task_address(task) or (group.get("ProjectDetails") or {}).get("address", "")
    name = task.get("name") or (link["name"] if link else "")
    description = task.get("description") or _work_description(group, name)
    day = group["Date"].strftime("%d/%m/%Y")
    staff = [
        employee["name"]
        for employee_id in dict.fromkeys(group.get("EmployeeIds", ()))
        if employee_id and (employee := employees_by_id.get(employee_id)) and employee.get("name")
    ]
    cancelled = bool(group.get("is_cancelled"))
    start = group["StartTime"]
    actual = group.get("ActualHours")
    if variant == NEXT_STEP:
        from placement_hours import counted_hours

        scheduled_end = group["EndTime"]
        if actual is None and start and scheduled_end:
            actual = counted_hours({"startTime": start, "endTime": scheduled_end})
    hours = f"{actual:g}".replace(".", ",") if actual is not None else ""
    workers = [[worker, day, "" if cancelled else start, "", "" if cancelled else hours] for worker in staff]

    supervisor = (group.get("SupportRoles") or {}).get("supervisor", "")
    fields = {
        "customer": project,
        "date": day,
        "description": description,
        "shop-code": store["code"] if store else "",
        "shop-name": store["name"].strip() if store else project,
        "shop-address": address,
    }
    if variant == MANIFEST:
        fields.update({
            "manifest-time": "" if cancelled else start,
            "manifest-supervisor": supervisor,
        })
    elif variant == NEXT_STEP:
        fields["nextstep-supervisor"] = supervisor
    elif variant == TRUEWORK:
        # The TRUEWORK name box represents the selected bar's crew. Keep the
        # previous supervisor default only for bars without resolvable workers.
        fields["truework-supervisor"] = "\n".join(
            staff or [name.strip() for name in re.split(r"[,;\n]+", supervisor) if name.strip()]
        )
        fields["truework-time"] = "" if cancelled else start
        fields["truework-phone"] = (group.get("ProjectDetails") or {}).get("contact_phone", "")
    else:
        fields["crew"] = ", ".join(staff)
    active_names = {
        employee["name"]
        for employee in employees_by_id.values()
        if employee.get("status", "Ενεργός") == "Ενεργός" and employee.get("name")
    }
    return {
        "fields": fields,
        "supervisor": supervisor,
        "workers": workers,
        "activeNames": sorted(active_names, key=str.casefold),
        "cancelled": cancelled,
        "context": f"{project} · {day}. "
                   + ("Η βάρδια είναι ακυρωμένη. " if cancelled else "")
                   + "Έλεγξε τα στοιχεία και τις ώρες πριν από την εκτύπωση.",
    }


def editor_html(group, employees_by_id, variant=MASOUTIS, *, periodic_patterns=()):
    values = prefill(group, employees_by_id, variant, periodic_patterns=periodic_patterns)
    data = json.dumps(values).replace("<", "\\u003c")
    return _template(variant).replace("<!-- DEE_PREFILL -->", data, 1)


def without_dee_menu(chart_html):
    return chart_html.replace(MENU, "").replace(LINK, "")


def handle_click(event, safe_mapping, groups, *, enabled):
    if not event or not event.startswith(EVENT_PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    if not enabled or event == state.get("gantt_last_dee_event"):
        return True
    state.gantt_last_dee_event = event
    safe_id, _, action = event.removeprefix(EVENT_PREFIX).partition(":")
    variant, separator, nonce = action.partition(":")
    if not separator:
        variant, nonce = MASOUTIS, action
    group = groups.get(safe_mapping.get(safe_id)) if nonce and variant in TITLES else None
    if not group:
        return True

    from streamlit_embeds import render_document

    @st.dialog(TITLES[variant], width="large")
    def show_dee():
        page = editor_html(group, state.get("emp_map", {}), variant,
                           periodic_patterns=state.get("recurring_patterns", ()))
        render_document(page, title=TITLES[variant], height=680)

    show_dee()
    return True
