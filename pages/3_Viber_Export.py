import streamlit as st
import pandas as pd
import re
from datetime import datetime, date
import utils
import placement_roles
import placement_confirmation
import placement_details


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


def _employee_viber_label(assignment, day_assignments):
    """
    Επιστρέφει το κείμενο εργαζομένου για Viber.

    Αν η βάρδια είναι συνέχεια/επικάλυψη μετά από άλλο έργο,
    εμφανίζεται όπως ζητήθηκε:
    ΜΕΤΑ ΑΠΟ 'ΟΝΟΜΑ ΕΡΓΟΥ' > ΟΝΟΜΑ ΕΡΓΑΖΟΜΕΝΟΥ

    Η λογική είναι αντίστοιχη με το Gantt:
    υπάρχει προηγούμενη βάρδια ίδιου εργαζομένου, άλλου έργου,
    που έχει αρχίσει πριν ή ίδια ώρα και τελειώνει μετά την έναρξη
    της τρέχουσας βάρδιας, ενώ η τρέχουσα τελειώνει μετά από εκείνη.
    """
    import placement_confirmation

    employee_id = assignment.get("employeeId")
    if not employee_id:
        return ""

    employee_name = _employee_name(employee_id)
    if not employee_name or employee_name == "Χωρίς Προσωπικό":
        return ""

    start_time = str(assignment.get("startTime", ""))[:5]
    end_time = str(assignment.get("endTime", ""))[:5]
    project_id = assignment.get("projectId")
    assignment_id = assignment.get("id")

    previous_assignments = []

    for other in day_assignments:
        if not isinstance(other, dict):
            continue

        if other.get("id") == assignment_id:
            continue

        if other.get("is_cancelled", False) or placement_confirmation.is_pending(other):
            continue

        if other.get("employeeId") != employee_id:
            continue

        other_project_id = other.get("projectId")
        if other_project_id == project_id:
            continue

        other_start = str(other.get("startTime", ""))[:5]
        other_end = str(other.get("endTime", ""))[:5]

        if (
            other_start <= start_time
            and other_end > start_time
            and end_time > other_end
        ):
            previous_assignments.append(other)

    if previous_assignments:
        previous_assignments.sort(
            key=lambda item: str(item.get("endTime", ""))[:5],
            reverse=True,
        )
        previous_project_name = _project_name(previous_assignments[0].get("projectId"))
        return f"ΜΕΤΑ ΑΠΟ '{previous_project_name}' > {employee_name}"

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

        prefix_marker = "ΜΕΤΑ ΑΠΟ '"
        split_marker = "' > "

        if label.startswith(prefix_marker) and split_marker in label:
            project_part, employee_name = label.split(split_marker, 1)
            project_name = project_part.replace(prefix_marker, "", 1).strip()
            employee_name = employee_name.strip()

            if project_name and employee_name:
                grouped_after.setdefault(project_name, [])
                if employee_name not in grouped_after[project_name]:
                    grouped_after[project_name].append(employee_name)
            continue

        if label not in normal_names:
            normal_names.append(label)

    result = list(normal_names)

    for project_name, names in grouped_after.items():
        if names:
            result.append(f"ΜΕΤΑ ΑΠΟ '{project_name}' > {', '.join(names)}")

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
        if label.startswith("ΜΕΤΑ ΑΠΟ '") and "' > " in label:
            project_part, names = label.split("' > ", 1)
            formatted_labels.append(f"_{project_part}' >_ *{names}{comma}*")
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


def _group_viber_assignments(assignments, day_assignments):
    """One entry per project/shift, even when leave notes differ by worker.

    Notes describe the shift; they do not create another staffing slot. Keep
    ordinary notes and separate contacts, hiding leave annotations under projects.
    This changes the export only, never the underlying assignment/leave records.
    """
    import placement_company
    import placement_confirmation
    import placement_hours
    import periodic_visits
    groups, prepared, known_details = {}, [], {}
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
            free_notes = ' · '.join(part for part in (visit["name"], free_notes) if part)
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
            "project_details": details,
            "support_roles": {key: [] for key in placement_roles.LABELS},
        })
        employee = _employee_viber_label(assignment, day_assignments)
        if employee and employee != "Χωρίς Προσωπικό" and employee not in group["employees"]:
            group["employees"].append(employee)
        note = _clean_viber_notes(free_notes)
        if note and note not in group["notes"]:
            group["notes"].append(note)
        for role, name in contacts.items():
            if name and name not in group["support_roles"][role]:
                group["support_roles"][role].append(name)
    return list(groups.values())


# --- ΚΑΘΑΡΙΣΜΟΣ ΜΝΗΜΗΣ CHECKBOXES ΟΤΑΝ ΑΛΛΑΖΕΙ Η ΜΕΡΑ ---
# Αν ο χρήστης αλλάξει μέρα, θέλουμε όλα τα έργα να είναι ξανά προεπιλεγμένα (True).
if "viber_last_date" not in st.session_state or st.session_state.viber_last_date != target_date:
    st.session_state.viber_last_date = target_date
    for key in list(st.session_state.keys()):
        if key.startswith("chk_proj_"):
            del st.session_state[key]
    if "chk_include_leaves" in st.session_state:
        del st.session_state["chk_include_leaves"]

st.divider()

# 1. Συλλογή Δεδομένων για τη συγκεκριμένη ημέρα
day_assigns = [
    a for a in st.session_state.assignments
    if a.get("date") == target_date and not a.get("is_cancelled") and not placement_confirmation.is_pending(a)
]

# Ταξινόμηση βάσει ώρας έναρξης
day_assigns.sort(key=lambda x: str(x.get("startTime", "23:59")))

# Εντοπισμός μοναδικών έργων της ημέρας
unique_projects = {}
for a in day_assigns:
    proj_id = a.get("projectId")
    if proj_id not in unique_projects:
        unique_projects[proj_id] = _project_name(proj_id)

selected_project_ids = []

# --- ΔΥΝΑΜΙΚΑ CHECKBOXES ΕΡΓΩΝ (Με Session State) ---
if unique_projects:
    st.markdown("#### ✅ Επιλογή Έργων προς Εξαγωγή")
    st.caption("Επιλέξτε ποια έργα θέλετε να συμπεριληφθούν στο τελικό μήνυμα.")

    # Αρχικοποίηση του state για να είναι όλα "Τσεκαρισμένα" by default
    for pid in unique_projects.keys():
        chk_key = f"chk_proj_{str(pid)}"
        if chk_key not in st.session_state:
            st.session_state[chk_key] = True

    if "chk_include_leaves" not in st.session_state:
        st.session_state["chk_include_leaves"] = True

    # Δημιουργία στηλών για ωραία εμφάνιση (μέχρι 4 στήλες)
    cols = st.columns(min(len(unique_projects), 4))

    for i, (pid, pname) in enumerate(unique_projects.items()):
        with cols[i % len(cols)]:
            # Το "key" διαβάζει και γράφει κατευθείαν στο st.session_state
            if st.checkbox(pname, key=f"chk_proj_{str(pid)}"):
                selected_project_ids.append(pid)

    st.write("")
    include_leaves = st.checkbox("🌴 Εμφάνιση Αδειών / Απουσιών στο τέλος", key="chk_include_leaves")
else:
    include_leaves = True

st.divider()

# Φιλτράρισμα των βαρδιών βάσει των επιλεγμένων έργων
filtered_assigns = [
    a for a in day_assigns
    if a.get("projectId") in selected_project_ids
]

groups = _group_viber_assignments(filtered_assigns, day_assigns)

day_leaves = [
    l for l in st.session_state.leaves
    if l.get("startDate") <= target_date <= l.get("endDate")
]

# 2. Χτίσιμο Αυτόματου Μηνύματος (Έτοιμο για Copy-Paste)
weekday_names = ("ΔΕΥΤΕΡΑ", "ΤΡΙΤΗ", "ΤΕΤΑΡΤΗ", "ΠΕΜΠΤΗ", "ΠΑΡΑΣΚΕΥΗ", "ΣΑΒΒΑΤΟ", "ΚΥΡΙΑΚΗ")
weekday = weekday_names[target_date.weekday()]
viber_msg = f"📅 *Πρόγραμμα Εργασιών | {weekday} | {target_date:%d/%m/%Y}* 📅\n\n"

if not groups and not (day_leaves and include_leaves):
    viber_msg += "Δεν υπάρχουν προγραμματισμένες βάρδιες/άδειες (ή δεν έχει επιλεγεί κανένα έργο).\n"
else:
    if not groups and (day_leaves and include_leaves):
        viber_msg += "Δεν έχουν επιλεγεί/βρεθεί βάρδιες έργων.\n\n"

    for group in groups:
        start, end = group["start"], group["end"]
        proj = placement_details.project_label(group["project"], group["project_details"])
        arr, notes = group["arrival"], " | ".join(group["notes"])
        emps = group["employees"]
        # Ώρες με αστερίσκους, έργο χωρίς αστερίσκους
        viber_msg += f"⏰ *{start} - {end}* | 🏗️ {proj}\n"

        # Η ένδειξη ΜΕΤΑ ΑΠΟ γίνεται πλάγια, τα ονόματα παραμένουν έντονα.
        emp_str = _format_viber_employees(emps)
        viber_msg += f"👥 Προσωπικό: {emp_str}\n"

        # Ώρα προσέλευσης (αν υπάρχει) με αστερίσκους
        if arr:
            viber_msg += f"🚶 Προσέλευση: *{arr}*\n"

        for contact_line in _format_viber_contacts(group["support_roles"]):
            viber_msg += contact_line + "\n"

        if notes:
            viber_msg += f"📝 Σημείωση: {notes}\n"
        viber_msg += "\n"

if day_leaves and include_leaves:
    viber_msg += "🌴 *Άδειες / Απουσίες*\n"
    for l in day_leaves:
        emp_name = _employee_name(l.get("employeeId"))
        sub = _employee_name(l.get("substituteId")) if l.get("substituteId") else ""
        if sub:
            viber_msg += f"🔸 {emp_name} (Αντικαταστάτης: {sub})\n"
        else:
            viber_msg += f"🔸 {emp_name}\n"

# Εμφάνιση Αποτελέσματος
st.subheader("🚀 Αυτόματο Μήνυμα (Γρήγορο)")
st.info("Το παρακάτω μήνυμα παράγεται αυτόματα και ανανεώνεται μόλις ξε-τικάρεις ένα έργο. Είναι έτοιμο για αντιγραφή.")
st.code(viber_msg, language="markdown")

