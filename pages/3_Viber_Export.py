import streamlit as st
import json
import re
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
import utils
import placement_roles
import placement_confirmation
import placement_details
import viber_changes
import viber_quick_message


# --- INITIALIZATION & ΑΣΠΙΔΑ ΑΣΦΑΛΕΙΑΣ ---
if not st.session_state.get("authenticated"):
    st.switch_page("streamlit_app.py")
    st.stop()

utils.init_data_and_sync()

# Φορτώνουμε το βασικό μενού στο πλάι (χωρίς τα υπο-μενού της Διαχείρισης)
utils.setup_shared_ui(show_menu=False)

# --- VIEW: VIBER EXPORT ---
st.title("📱 Ημερήσιο Πρόγραμμα (Viber)")
st.write("Δημιουργήστε το πρόγραμμα της ημέρας έτοιμο για αποστολή στο Viber.")

# ΚΡΙΣΙΜΟ AUTO-REFRESH: Βάζουμε αυτό το κρυφό flag για να σταματήσει το auto-polling
# να "κλέβει" τα κλικ στα checkboxes όσο είμαστε σε αυτή τη σελίδα.
st.markdown('<div id="is_editing_flag" style="display:none;"></div>', unsafe_allow_html=True)

target_date = st.date_input("Επιλέξτε Ημερομηνία", value=date.today())


def _project_name(project_id):
    proj = utils.get_project_info(project_id)
    return proj.get("name", "Άγνωστο") if proj else "Άγνωστο"


def _employee_name(employee_id):
    return utils.get_employee_name(employee_id)


def _employee_viber_label(assignment, shifts_by_employee):
    from assignment_policy import interval, previous_project_handoff

    employee_id = assignment.get("employeeId")
    if not employee_id:
        return ""

    employee_name = _employee_name(employee_id)
    if not employee_name or employee_name == "Χωρίς Προσωπικό":
        return ""

    if previous := previous_project_handoff(assignment, shifts_by_employee):
        previous_row, previous_start, previous_end = previous
        project_name = _project_name(previous_row.get("projectId"))
        nested = previous_start >= interval(assignment)[0]
        time_label = f" · {previous_end:%H:%M}" if nested else ""
        return f"ΜΕΤΑ ΑΠΟ '{project_name}'{time_label} > {employee_name}"

    return employee_name


def _group_after_project_labels(employee_labels):
    """
    Ομαδοποιεί εργαζόμενους που έχουν ίδια ένδειξη:
    ΜΕΤΑ ΑΠΟ 'ΕΡΓΟ' > ΟΝΟΜΑ

    ώστε στο Viber να εμφανίζονται ως:
    ΜΕΤΑ ΑΠΟ 'ΕΡΓΟ' > ΟΝΟΜΑ1, ΟΝΟΜΑ2
    """
    normal_names = []
    grouped_after = {}

    for raw_label in employee_labels or []:
        label = str(raw_label or "").strip()
        if not label:
            continue

        if label.startswith("ΜΕΤΑ ΑΠΟ '") and " > " in label:
            handoff, _, employee_name = label.rpartition(" > ")
            employee_name = employee_name.strip()
            names = grouped_after.setdefault(handoff, [])
            if employee_name and employee_name not in names:
                names.append(employee_name)
            continue

        if label not in normal_names:
            normal_names.append(label)

    result = list(normal_names)

    for handoff, names in grouped_after.items():
        if names:
            result.append(f"{handoff} > {', '.join(names)}")

    return result


def _format_viber_employees(employee_labels):
    """Πλάγια ένδειξη «ΜΕΤΑ ΑΠΟ», με έντονα ονόματα για αντιγραφή στο Viber."""
    grouped_labels = _group_after_project_labels(employee_labels)
    if not grouped_labels:
        return "*Χωρίς Προσωπικό*"

    formatted_labels = []
    for index, label in enumerate(grouped_labels):
        # Το κόμμα μένει μέσα στα αστεράκια, ώστε κάθε κλείσιμο
        # μορφοποίησης να ακολουθείται από κενό ή τέλος γραμμής.
        comma = "," if index < len(grouped_labels) - 1 else ""
        if label.startswith("ΜΕΤΑ ΑΠΟ '") and " > " in label:
            handoff, _, names = label.rpartition(" > ")
            formatted_labels.append(f"_{handoff} >_ *{names}{comma}*")
        else:
            formatted_labels.append(f"*{label}{comma}*")

    return " ".join(formatted_labels)


def _clean_viber_notes(notes):
    """Hide generated leave annotations under projects; keep ordinary notes."""
    clean = re.sub(r"\[Άδεια:\s*[^\]]*\]", "", notes or "", flags=re.IGNORECASE)
    if clean == (notes or ""):
        return clean.strip()
    # Removing an annotation must not leave an empty note or separator behind.
    return " | ".join(re.sub(r"[ \t]{2,}", " ", part).strip()
                      for part in clean.split("|") if part.strip())


def _format_viber_contacts(contacts):
    """Separate, bold Viber lines, omitting empty optional contact fields."""
    icons = {"transfer_driver": "🚐", "return_driver": "🚐", "supervisor": "👤"}
    return [f"{icons[key]} *{label}: {', '.join(contacts.get(key, []))}*"
            for key, label in placement_roles.LABELS.items() if contacts.get(key)]


def _group_viber_assignments(assignments, day_assignments, *, periodic_patterns=()):
    """One entry per project/shift, even when leave notes differ by worker.

    Notes describe the shift; they do not create another staffing slot. Keep
    ordinary notes and separate contacts, hiding leave annotations under projects.
    This changes the export only, never the underlying assignment/leave records.
    """
    import placement_company
    import placement_confirmation
    import placement_hours
    import periodic_visits
    from assignment_policy import index_handoff_shifts

    shifts_by_employee = index_handoff_shifts(
        row for row in day_assignments if isinstance(row, dict) and not placement_confirmation.is_pending(row)
    )
    groups, prepared, known_details = {}, [], {}
    targets = {task["id"]: task for task in periodic_visits.get_targets(periodic_patterns)}
    for assignment in assignments:
        if assignment.get("is_cancelled") or placement_confirmation.is_pending(assignment):
            continue
        project_id = assignment.get("projectId")
        start = str(assignment.get("startTime") or "")[:5]
        end = str(assignment.get("endTime") or "")[:5]
        arrival = str(assignment.get("arrivalTime") or "")[:5]
        free_notes, contacts = placement_roles.split_notes(str(assignment.get("notes") or ""))
        free_notes, details = placement_details.split_notes(free_notes)
        free_notes, _ = placement_company.split_notes(free_notes)
        free_notes, _ = placement_hours.split_notes(free_notes)
        free_notes, visit = periodic_visits.split_notes(free_notes)
        visit_key = (visit["task_id"], visit["visit_id"]) if visit else None
        if visit:
            task = periodic_visits.linked_target(visit["task_id"], project_id, targets)
            details = placement_details.with_address(details, periodic_visits.task_address(task))
            work_name = task["name"] if task else visit["name"]
            free_notes = ' · '.join(part for part in (work_name, free_notes) if part)
        key = (str(assignment.get("date") or "")[:10], project_id, start, end,
               arrival, bool(assignment.get("is_general", False)), visit_key)
        prepared.append((key, assignment, free_notes, contacts, details))
        if any(details.values()):
            known_details.setdefault(key, set()).add(tuple(details.values()))

    for base_key, assignment, free_notes, contacts, details in prepared:
        # A leave placeholder often predates the new fields. Attach blank details
        # only to a single known site; never guess between different addresses.
        profiles = known_details.get(base_key, set())
        if not any(details.values()) and len(profiles) == 1:
            details = dict(zip(placement_details.LABELS, next(iter(profiles))))
        _, project_id, start, end, arrival, _, _ = base_key
        key = base_key + tuple(details.values())
        group = groups.setdefault(key, {
            "project": _project_name(project_id), "start": start, "end": end,
            "arrival": arrival, "employees": [], "notes": [],
            "slot": key, "project_id": str(project_id), "assignment_ids": [],
            "project_details": details,
            "support_roles": {key: [] for key in placement_roles.LABELS},
        })
        if assignment.get("id"):
            group["assignment_ids"].append(str(assignment["id"]))
        employee = _employee_viber_label(assignment, shifts_by_employee)
        if employee and employee != "Χωρίς Προσωπικό" and employee not in group["employees"]:
            group["employees"].append(employee)
        note = _clean_viber_notes(free_notes)
        if note and note not in group["notes"]:
            group["notes"].append(note)
        for role, name in contacts.items():
            if name and name not in group["support_roles"][role]:
                group["support_roles"][role].append(name)
    return list(groups.values())


if st.session_state.get("viber_last_date") != target_date:
    st.session_state.viber_last_date = target_date
    st.session_state[viber_quick_message.KEY] = {"excluded": []}
    st.session_state.pop("chk_include_leaves", None)

st.divider()
publication_area = st.container()
st.subheader("🚀 Αυτόματο Μήνυμα (Γρήγορο)")

day_assigns = sorted(
    (row for row in st.session_state.assignments
     if row.get("date") == target_date and not row.get("is_cancelled") and not placement_confirmation.is_pending(row)),
    key=lambda row: str(row.get("startTime", "23:59")),
)
day_groups = _group_viber_assignments(
    day_assigns, day_assigns, periodic_patterns=st.session_state.get("recurring_patterns", ()),
)
unique_projects = {group["project_id"] for group in day_groups}
excluded = set(st.session_state.get(viber_quick_message.KEY, {}).get("excluded") or ())
selected_project_ids = sorted(unique_projects - excluded)
groups = [group for group in day_groups if group["project_id"] not in excluded]
include_leaves = True
if unique_projects:
    include_leaves = st.checkbox("🌴 Εμφάνιση Αδειών / Απουσιών στο τέλος", value=True, key="chk_include_leaves")
day_leaves = [
    row for row in st.session_state.leaves
    if row["startDate"] <= target_date <= row["endDate"]
]

weekday_names = ("ΔΕΥΤΕΡΑ", "ΤΡΙΤΗ", "ΤΕΤΑΡΤΗ", "ΠΕΜΠΤΗ", "ΠΑΡΑΣΚΕΥΗ", "ΣΑΒΒΑΤΟ", "ΚΥΡΙΑΚΗ")


def _quick_entries(groups):
    entries = []
    for group in groups:
        project = placement_details.project_label(group["project"], group["project_details"])
        lines = [f"👥 Προσωπικό: {_format_viber_employees(group['employees'])}"]
        if group["arrival"]:
            lines.append(f"🚶 Προσέλευση: *{group['arrival']}*")
        lines.extend(_format_viber_contacts(group["support_roles"]))
        if group["notes"]:
            notes = " | ".join(group["notes"])
            lines.append(f"📝 Σημείωση: {notes}")
        entries.append({
            "project": group["project_id"],
            "heading": f"⏰ *{group['start']} - {group['end']}* | 🏗️ {project}",
            "details": "\n".join(lines),
        })
    return entries


def _leaves_footer(rows):
    if not rows:
        return ""
    lines = ["🌴 *Άδειες / Απουσίες*"]
    for row in rows:
        name = _employee_name(row.get("employeeId"))
        substitute = _employee_name(row["substituteId"]) if row.get("substituteId") else ""
        lines.append(f"🔸 {name} (Αντικαταστάτης: {substitute})" if substitute else f"🔸 {name}")
    return "\n".join(lines)


def _publication_snapshot(groups, day_leaves, scope):
    shifts = {}
    for group in groups:
        fields = {
            "Ωράριο": f"*{group['start']} - {group['end']}*",
            "Προσωπικό": _format_viber_employees(sorted(group["employees"], key=str.casefold)),
        }
        if group["arrival"]:
            fields["Προσέλευση"] = f"*{group['arrival']}*"
        for role, names in group["support_roles"].items():
            if names:
                fields[placement_roles.LABELS[role]] = ", ".join(sorted(names, key=str.casefold))
        if group["notes"]:
            fields["Σημείωση"] = " | ".join(sorted(group["notes"], key=str.casefold))
        shifts[json.dumps(group["slot"], ensure_ascii=False)] = {
            "project_id": group["project_id"],
            "ids": group["assignment_ids"],
            "label": placement_details.project_label(group["project"], group["project_details"]),
            "fields": fields,
        }

    leaves = {}
    if scope["include_leaves"]:
        for row in day_leaves:
            employee = _employee_name(row.get("employeeId"))
            substitute = _employee_name(row["substituteId"]) if row.get("substituteId") else ""
            label = f"{employee} (Αντικαταστάτης: {substitute})" if substitute else employee
            leaves.setdefault(str(row.get("employeeId")), set()).add(label)
    return {"scope": scope, "shifts": shifts, "leaves": {key: sorted(names) for key, names in leaves.items()}}


def _snapshot_for_scope(day, scope):
    rows = sorted(
        (row for row in st.session_state.assignments if row.get("date") == day
         and not row.get("is_cancelled") and not placement_confirmation.is_pending(row)),
        key=lambda row: str(row.get("startTime") or ""),
    )
    selected = set(scope["project_ids"])
    included = [row for row in rows if scope["all_projects"] or str(row.get("projectId")) in selected]
    leaves = [row for row in st.session_state.leaves if row["startDate"] <= day <= row["endDate"]]
    groups = _group_viber_assignments(included, rows, periodic_patterns=st.session_state.get("recurring_patterns", ()))
    return _publication_snapshot(groups, leaves, scope)


def _save_viber_snapshot(client, owner, day, snapshot, previous):
    try:
        saved = viber_changes.save_publication(client, owner, day, snapshot, previous)
    except Exception:
        saved = False
    st.session_state["viber_publication_saved"] = saved


def _render_publication_changes():
    client = getattr(utils, "supabase", None)
    owner = st.session_state.get("current_user")
    if client is None or not owner:
        return

    with st.expander("Τι άλλαξε από το τελευταίο Viber"):
        saved = st.session_state.pop("viber_publication_saved", None)
        if saved is True:
            st.success("Η κοινοποίηση καταχωρίστηκε.")
        elif saved is False:
            st.error("Η κοινοποίηση δεν αποθηκεύτηκε. Δοκίμασε ξανά με το τρέχον μήνυμα.")
        weekly = st.checkbox("Σύγκριση για όλη την εβδομάδα", key="viber_weekly_changes")
        start = target_date - timedelta(days=target_date.weekday()) if weekly else target_date
        end = start + timedelta(days=6) if weekly else target_date
        try:
            publications = viber_changes.load_publications(client, owner, start, end)
        except Exception:
            st.warning("Δεν φορτώθηκε η τελευταία κοινοποίηση Viber.")
            return

        previous = publications.get(target_date.isoformat())
        current = None
        changes = []
        for iso_day, publication in sorted(publications.items()):
            day = date.fromisoformat(iso_day)
            baseline = publication["snapshot"]
            checked = _snapshot_for_scope(day, baseline["scope"])
            blocks = viber_changes.message_blocks(baseline, checked)
            if day == target_date:
                current = checked
            if blocks:
                changes.append(f"📅 *{weekday_names[day.weekday()]} {day:%d/%m/%Y}*\n\n" + "\n\n".join(blocks))

        if previous and not weekly:
            sent_at = datetime.fromisoformat(previous["sent_at"]).astimezone(ZoneInfo("Europe/Athens"))
            st.caption(f"Τελευταία κοινοποίηση · {sent_at:%d/%m/%Y, %H:%M}")
        if weekly:
            st.caption("Η εβδομαδιαία προβολή συγκρίνει τις ημέρες που έχεις ήδη σημειώσει ως κοινοποιημένες.")

        if changes:
            st.code("📱 *Αλλαγές προγράμματος*\n\n" + "\n\n".join(changes), language="markdown")
        elif publications:
            st.info("Το πρόγραμμα συμφωνεί με την τελευταία καταχωρισμένη κοινοποίηση.")
        else:
            st.info("Όταν κοινοποιήσεις το πρόγραμμα, σημείωσέ το εδώ για την επόμενη σύγκριση.")

        scope = {
            "all_projects": len(selected_project_ids) == len(unique_projects),
            "project_ids": selected_project_ids,
            "include_leaves": include_leaves,
        }
        outgoing = _publication_snapshot(groups, day_leaves, scope)
        full, corrections = st.columns(2)
        full.button("Σημείωσε το πλήρες μήνυμα ως κοινοποιημένο", key="viber_sent_full",
                    on_click=_save_viber_snapshot, args=(client, owner, target_date, outgoing, previous))
        corrections.button("Σημείωσε τις διορθώσεις ως κοινοποιημένες", key="viber_sent_changes",
                           disabled=weekly or not changes,
                           on_click=_save_viber_snapshot, args=(client, owner, target_date, current, previous))


with publication_area:
    _render_publication_changes()

footer = _leaves_footer(day_leaves) if include_leaves else ""
weekday = weekday_names[target_date.weekday()]
viber_quick_message.render({
    "header": f"📅 *Πρόγραμμα Εργασιών | {weekday} | {target_date:%d/%m/%Y}* 📅",
    "entries": _quick_entries(day_groups),
    "excluded": sorted(excluded & unique_projects),
    "footer": footer,
    "empty": ("Δεν έχουν επιλεγεί/βρεθεί βάρδιες έργων." if footer else
              "Δεν υπάρχουν προγραμματισμένες βάρδιες/άδειες (ή δεν έχει επιλεγεί κανένα έργο)."),
})
