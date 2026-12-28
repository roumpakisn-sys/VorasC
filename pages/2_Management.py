from assignment_policy import recurring_assignment
from assignment_store import load_recurring_context
from recurring_schedule import DAY_NAMES, address_changes, recurring_dates, series_notes
import streamlit as st
import pandas as pd
from datetime import datetime, date, timedelta
import uuid
import calendar
import threading
import ast

# --- INITIALIZATION & ΑΣΠΙΔΑ ΑΣΦΑΛΕΙΑΣ ---
if not st.session_state.get("authenticated"):
    st.switch_page("streamlit_app.py")
    st.stop()

import config
import gantt_live_sync
from gantt_helpers import get_local_today
import utils
import placement_details
import placement_hours
import leave_management
import background_saves
from periodic_visits_runtime import load_periodic_visits

periodic_visits = load_periodic_visits()

utils.init_data_and_sync()

if notice := st.session_state.pop("management_save_notice", None):
    message, icon = notice
    st.toast(message, icon=icon)


def _finish_action(message, *, icon="✅"):
    st.session_state.management_save_notice = (message, icon)
    st.rerun()


def _insert_records(table, records):
    if not utils.db_insert(table, records, track=False):
        return False
    rows = records if isinstance(records, list) else [records]
    st.session_state[table].extend(rows)
    utils.add_transaction([{"type": "insert", "table": table, "records": rows}])
    return True


def _update_record(table, record, changes):
    before = dict(record)
    updated = {**record, **changes}
    if not utils.db_update(table, record["id"], updated, old_data=before, track=False, confirm=True):
        return False
    record.update(updated)
    utils.add_transaction([{
        "type": "update", "table": table, "old_records": [before], "new_records": [updated],
    }])
    return True


def _save_series_address(pattern, address, notes):
    history = []
    try:
        count = _write_series_address(pattern, address, notes, history)
    finally:
        # A partial save is also undoable, but only for confirmed writes.
        if history:
            utils.add_transaction(history)
    st.session_state.rec_reset_counter += 1
    _finish_action(f"Αποθηκεύτηκε η διεύθυνση της σειράς. Ενημερώθηκαν {count} βάρδιες.")


def _write_series_address(pattern, address, notes, history):
    # Keep shift IDs, manual changes and cancellations. The existing Gantt RPC
    # accepts at most 80 edits and verifies each row against its saved snapshot.
    changes = list(address_changes(pattern, st.session_state.assignments, address, get_local_today()))
    for offset in range(0, len(changes), 80):
        before, after = zip(*changes[offset:offset + 80])
        if utils.save_assignment_batch(list(before), list(after), history_group=history) is None:
            st.warning(f"Επιβεβαιώθηκαν {offset} από {len(changes)} αλλαγές βαρδιών. "
                       "Η διεύθυνση της σειράς δεν ενημερώθηκε. Ανανέωσε τη λίστα και δοκίμασε ξανά.")
            st.stop()
    # Write the default last. A retry skips already updated shifts.
    previous = {'id': pattern['id'], 'notes': pattern.get('notes')}
    if not utils.db_update('recurring_patterns', pattern['id'], {'notes': notes},
                           old_data=previous, track=False, confirm=True):
        st.warning(f"Ενημερώθηκαν {len(changes)} βάρδιες. Η αποθήκευση της σειράς δεν επιβεβαιώθηκε. "
                   "Ανανέωσε τη λίστα και έλεγξε τη διεύθυνση.")
        st.stop()
    pattern['notes'] = notes
    history.append({'type': 'update', 'table': 'recurring_patterns',
                    'old_records': [previous], 'new_records': [{**previous, 'notes': notes}]})
    return len(changes)


# Βοηθητική συνάρτηση για ασφαλή ανάγνωση λιστών από τη βάση
def safe_eval(val, default):
    if isinstance(val, str):
        try: return ast.literal_eval(val)
        except: return default
    return val if val is not None else default

# Helpers local access
current_user = st.session_state.get('current_user')
is_full_admin = current_user != "TAN"
# Φιλτράρισμα: Μόνο οι "Ενεργοί" υπάλληλοι είναι διαθέσιμοι για τοποθετήσεις
active_employee_ids = [e['id'] for e in st.session_state.employees if e.get('status', 'Ενεργός') == 'Ενεργός']

# --- ΛΟΓΙΚΗ ΠΡΟΣΒΑΣΗΣ / ΜΕΝΟΥ ---
if current_user == "TAN":
    # Ο ΤΑΝ βλέπει ΜΟΝΟ Προσωπικό και Άδειες (και τις συγκεντρωτικές άδειες)
    menu_options = ["Προσωπικό", "Άδειες", "Σύνολο Αδειών"]
else:
    # Οι υπόλοιποι βλέπουν τα πάντα ΕΚΤΟΣ από την Καταγραφή Κινήσεων
    menu_options = ["Διαχείριση Έργων", "Προσωπικό", "Άδειες", "Σύνολο Αδειών", "Επαναλαμβανόμενες Εργασίες", periodic_visits.MENU, "Ώρες Εργασιών", "Αξιολόγηση Προσωπικού"]
    if current_user and config.REVERSE_SCHEDULE_ENABLED:
        menu_options.insert(menu_options.index("Ώρες Εργασιών"), "Αντίστροφος Προγραμματισμός")
    # ΜΟΝΟ ο Admin βλέπει την Καταγραφή Κινήσεων (Audit Log)
    if current_user == "Admin":
        menu_options.append("Καταγραφή Κινήσεων")

# Ενσωμάτωση του μενού ψηλά στο Sidebar
save_target = st.session_state.pop(background_saves.TARGET_KEY, None)
if save_target and background_saves.RECURRING_MENU in menu_options:
    st.session_state.management_menu = background_saves.RECURRING_MENU
    st.session_state[background_saves.DETAIL_KEY] = save_target

menu = utils.setup_shared_ui(show_menu=True, menu_options=menu_options)

# --- ΑΠΕΝΕΡΓΟΠΟΙΗΣΗ AUTO-POLLING ΣΤΗ ΔΙΑΧΕΙΡΙΣΗ ---
# Η παρακάτω "κρυφή" σημαία λέει στη Javascript να ΜΗΝ
# κάνει αυτόματη ανανέωση όσο είμαστε σε αυτή τη σελίδα.
st.markdown('<div id="is_editing_flag" style="display:none;"></div>', unsafe_allow_html=True)


# --- VIEW: PROJECTS ---
if menu == "Διαχείριση Έργων":
    st.title("🏗️ Έργα")
    if is_full_admin:
        from maintenance import draw_review, session_review
        from project_defaults import editor as project_defaults_editor
        draw_review(session_review(st.session_state))
        with st.expander("Νέο Έργο"):
            project_version = st.session_state.get("new_project_version", 0)
            with st.form("new_project_form"):
                p_name = st.text_input("Όνομα Έργου", key=f"project_name_{project_version}")
                p_color = st.color_picker("Χρώμα (Προεπιλογή)", "#4a86e8", key=f"project_color_{project_version}")
                if st.form_submit_button("Δημιουργία"):
                    c_name = p_name.strip()
                    if c_name:
                        existing_p = next((p for p in st.session_state.projects if p['name'].strip().lower() == c_name.lower()), None)
                        if existing_p:
                            st.warning("⚠️ Αυτό το έργο υπάρχει ήδη στη λίστα!")
                        else:
                            new_p = {'id': str(uuid.uuid4()), 'name': c_name, 'color': p_color}
                            if _insert_records('projects', new_p):
                                st.session_state.new_project_version = project_version + 1
                                _finish_action("Το έργο αποθηκεύτηκε.")
                    else:
                        st.error("Το όνομα δεν μπορεί να είναι κενό.")
    else:
        st.info("🔒 Έχετε πρόσβαση μόνο για προβολή στα Έργα.")

    if is_full_admin:
        project_defaults_editor(st.session_state.projects, st.session_state.employees, utils, config.BASIC_COLORS)

    for p in st.session_state.projects:
        col1, col2 = st.columns([4, 1])
        col1.write(f"**{p['name']}**")
        if is_full_admin:
            if col2.button("Διαγραφή", key=f"del_proj_{p['id']}"):
                if utils.db_delete('projects', 'id', p['id'], deleted_records=[p]):
                    st.session_state.projects = [proj for proj in st.session_state.projects if proj['id'] != p['id']]
                    st.rerun()

# --- VIEW: EMPLOYEES ---
elif menu == "Προσωπικό":
    st.title("👥 Προσωπικό")

    if "emp_reset_counter" not in st.session_state:
        st.session_state.emp_reset_counter = 0
    erc = st.session_state.emp_reset_counter

    tab_list, tab_add, tab_edit, tab_import = st.tabs(["📋 Λίστα Υπαλλήλων", "➕ Προσθήκη Υπαλλήλου", "✏️ Επεξεργασία", "📁 Εισαγωγή από Αρχείο"])

    with tab_add:
        c1, c2, c3 = st.columns(3)
        with c1:
            e_fname = st.text_input("Όνομα", key=f"new_emp_fname_{erc}")
            e_lname = st.text_input("Επώνυμο", key=f"new_emp_lname_{erc}")
        with c2:
            e_id_num = st.text_input("Αριθμός Ταυτότητας", key=f"new_emp_id_{erc}")
            e_phone = st.text_input("Κινητό Τηλέφωνο", key=f"new_emp_phone_{erc}")
        with c3:
            e_pos = st.selectbox("Θέση", ["ΕΡΓΑΤΗΣ", "ΕΠΟΠΤΗΣ", "ΟΔΗΓΟΣ"], key=f"new_emp_pos_{erc}")
            e_status = st.selectbox("Κατάσταση", ["Ενεργός", "Ανενεργός"], key=f"new_emp_status_{erc}")
            e_ext = st.checkbox("Εξωτερικό Συνεργείο;", key=f"new_emp_ext_{erc}")

        st.write("")
        col_btn1, col_btn2 = st.columns([1, 1])
        with col_btn1:
            submit_emp = st.button("Προσθήκη Υπαλλήλου", type="primary", width="stretch")
        with col_btn2:
            clear_emp = st.button("🧹 Καθαρισμός", key="btn_clear_emp", width="stretch")

        if clear_emp:
            st.session_state.emp_reset_counter += 1
            st.rerun()

        if submit_emp:
            e_name = f"{e_fname.strip()} {e_lname.strip()}".strip()
            if not e_fname.strip() or not e_lname.strip():
                st.error("Τα πεδία 'Όνομα' και 'Επώνυμο' είναι υποχρεωτικά.")
            else:
                is_duplicate = False
                for emp in st.session_state.employees:
                    if emp['name'].strip().lower() == e_name.lower():
                        st.error(f"Ο/Η υπάλληλος '{emp['name']}' υπάρχει ήδη στη λίστα.")
                        is_duplicate = True
                        break
                    if e_id_num.strip() and emp.get('id_number', "").strip().lower() == e_id_num.strip().lower():
                        st.error(f"Ο Αριθμός Ταυτότητας '{e_id_num}' ανήκει ήδη στον/στην '{emp['name']}'.")
                        is_duplicate = True
                        break
                if not is_duplicate:
                    new_e = {
                        'id': str(uuid.uuid4()),
                        'name': e_name,
                        'position': e_pos.strip(),
                        'id_number': e_id_num.strip(),
                        'phone': e_phone.strip(),
                        'status': e_status,
                        'is_external_crew': e_ext
                    }
                    if _insert_records('employees', new_e):
                        st.session_state.emp_reset_counter += 1
                        _finish_action(f"Ο/Η '{e_name}' προστέθηκε με επιτυχία!")

    with tab_edit:
        if not st.session_state.employees:
            st.info("Δεν υπάρχουν υπάλληλοι προς επεξεργασία.")
        else:
            emp_to_edit_id = st.selectbox(
                "Επιλέξτε Υπάλληλο για Επεξεργασία",
                options=[e['id'] for e in st.session_state.employees],
                format_func=utils.get_employee_name,
                key=f"edit_emp_sel_{erc}"
            )
            emp_to_edit = next(e for e in st.session_state.employees if e['id'] == emp_to_edit_id)

            with st.form(f"edit_emp_form_{emp_to_edit_id}", clear_on_submit=False):
                c1, c2, c3 = st.columns(3)
                with c1:
                    existing_name = emp_to_edit.get('name', '')
                    name_parts = existing_name.split(" ", 1)
                    def_fname = name_parts[0] if len(name_parts) > 0 else ""
                    def_lname = name_parts[1] if len(name_parts) > 1 else ""
                    ed_fname = st.text_input("Όνομα", value=def_fname, key=f"ed_fname_{emp_to_edit_id}")
                    ed_lname = st.text_input("Επώνυμο", value=def_lname, key=f"ed_lname_{emp_to_edit_id}")
                with c2:
                    ed_id_num = st.text_input("Αριθμός Ταυτότητας", value=emp_to_edit.get('id_number', ""), key=f"ed_id_num_{emp_to_edit_id}")
                    ed_phone = st.text_input("Κινητό Τηλέφωνο", value=emp_to_edit.get('phone', ''), key=f"ed_phone_{emp_to_edit_id}")
                with c3:
                    pos_options = ["ΕΡΓΑΤΗΣ", "ΕΠΟΠΤΗΣ", "ΟΔΗΓΟΣ"]
                    current_pos = emp_to_edit.get('position', 'ΕΡΓΑΤΗΣ')
                    pos_index = pos_options.index(current_pos) if current_pos in pos_options else 0
                    ed_pos = st.selectbox("Θέση", pos_options, index=pos_index, key=f"ed_pos_{emp_to_edit_id}")
                    current_status = emp_to_edit.get('status', 'Ενεργός')
                    ed_status = st.selectbox("Κατάσταση", ["Ενεργός", "Ανενεργός"], index=0 if current_status == 'Ενεργός' else 1, key=f"ed_status_{emp_to_edit_id}")
                    ed_ext = st.checkbox("Εξωτερικό Συνεργείο;", value=bool(emp_to_edit.get('is_external_crew', False)), key=f"ed_ext_{emp_to_edit_id}")

                if st.form_submit_button("💾 Αποθήκευση Αλλαγών", type="primary"):
                    ed_name = f"{ed_fname.strip()} {ed_lname.strip()}".strip()
                    if not ed_fname.strip() or not ed_lname.strip():
                        st.error("Τα πεδία 'Όνομα' και 'Επώνυμο' είναι υποχρεωτικά.")
                    else:
                        is_dup = False
                        for e in st.session_state.employees:
                            if e['id'] != emp_to_edit_id:
                                if e['name'].strip().lower() == ed_name.lower():
                                    st.error("Υπάρχει ήδη άλλος υπάλληλος με αυτό το όνομα.")
                                    is_dup = True
                                    break
                                elif ed_id_num.strip() and e.get('id_number', "").strip().lower() == ed_id_num.strip().lower():
                                    st.error("Ο Αριθμός Ταυτότητας ανήκει ήδη σε άλλον υπάλληλο.")
                                    is_dup = True
                                    break
                        if not is_dup:
                            changes = {
                                'name': ed_name,
                                'position': ed_pos.strip(),
                                'id_number': ed_id_num.strip(),
                                'phone': ed_phone.strip(),
                                'status': ed_status,
                                'is_external_crew': ed_ext
                            }
                            if _update_record('employees', emp_to_edit, changes):
                                st.session_state.emp_reset_counter += 1
                                _finish_action("Οι αλλαγές αποθηκεύτηκαν!")

    with tab_import:
        st.write("### 📁 Μαζική Εισαγωγή Υπαλλήλων")
        st.write("Κατεβάστε το Google Sheet σας ως αρχείο Excel (.xlsx) ή CSV και ανεβάστε το εδώ.")
        st.info("Το αρχείο πρέπει να περιέχει οπωσδήποτε μια στήλη με όνομα **'Ονοματεπώνυμο'** (ή 'Name'). Οι υπόλοιπες στήλες ('Θέση', 'Αριθμός Ταυτότητας', 'Κινητό', 'Κατάσταση', 'Εξωτερικό Συνεργείο') θα διαβαστούν αυτόματα εφόσον υπάρχουν.")
        with st.form("import_form", clear_on_submit=True):
            uploaded_file = st.file_uploader("Επιλέξτε αρχείο Excel ή CSV", type=['csv', 'xlsx'])
            submit_import = st.form_submit_button("Εκτέλεση Εισαγωγής", type="primary")
            if submit_import and uploaded_file is not None:
                try:
                    df_import = pd.read_csv(uploaded_file) if uploaded_file.name.endswith('.csv') else pd.read_excel(uploaded_file)
                    success_count, error_count = 0, 0
                    cols = [str(c).lower().strip().replace(".", "").replace("_", "") for c in df_import.columns]
                    name_col = next((orig_col for orig_col, c in zip(df_import.columns, cols) if 'ονομα' in c or 'name' in c or 'υπαλλ' in c or 'υπάλλ' in c), None)

                    if not name_col:
                        st.error("Δεν βρέθηκε στήλη για το Ονοματεπώνυμο.")
                    else:
                        pos_col = next((orig for orig, c in zip(df_import.columns, cols) if 'θεσ' in c or 'θέσ' in c or 'ειδικ' in c or 'ρολο' in c or 'ρόλο' in c or 'position' in c), None)
                        id_col = next((orig for orig, c in zip(df_import.columns, cols) if 'ταυτοτ' in c or 'ταυτότ' in c or 'αδτ' in c or 'id' in c), None)
                        phone_col = next((orig for orig, c in zip(df_import.columns, cols) if 'τηλ' in c or 'κινητ' in c or 'phone' in c), None)
                        status_col = next((orig for orig, c in zip(df_import.columns, cols) if 'καταστ' in c or 'κατάστ' in c or 'status' in c or 'ενεργ' in c or 'active' in c), None)
                        ext_col = next((orig for orig, c in zip(df_import.columns, cols) if 'εξωτερικ' in c or 'συνεργει' in c or 'external' in c), None)

                        new_employees_batch = []
                        known_employees = list(st.session_state.employees)
                        with st.spinner("Εισαγωγή Δεδομένων..."):
                            for _, row in df_import.iterrows():
                                e_name = str(row[name_col]).strip() if pd.notna(row[name_col]) else ""
                                if not e_name or e_name.lower() == 'nan':
                                    continue

                                e_pos = str(row[pos_col]).strip().upper() if pos_col and pd.notna(row[pos_col]) else "ΕΡΓΑΤΗΣ"
                                if e_pos not in ["ΕΡΓΑΤΗΣ", "ΕΠΟΠΤΗΣ", "ΟΔΗΓΟΣ"]:
                                    e_pos = "ΕΡΓΑΤΗΣ"

                                e_id_num = str(row[id_col]).strip() if id_col and pd.notna(row[id_col]) else ""
                                if e_id_num.lower() == 'nan':
                                    e_id_num = ""
                                if e_id_num.endswith('.0'):
                                    e_id_num = e_id_num[:-2]

                                e_phone = str(row[phone_col]).strip() if phone_col and pd.notna(row[phone_col]) else ""
                                if e_phone.lower() == 'nan':
                                    e_phone = ""
                                if e_phone.endswith('.0'):
                                    e_phone = e_phone[:-2]

                                e_status = "Ενεργός"
                                if status_col and pd.notna(row[status_col]):
                                    val = str(row[status_col]).strip().lower()
                                    if any(kw in val for kw in ["ανενεργ", "inactive", "false", "0", "οχι", "όχι", "no", "αποχωρ", "παραιτ"]):
                                        e_status = "Ανενεργός"

                                e_ext = False
                                if ext_col and pd.notna(row[ext_col]):
                                    val = str(row[ext_col]).strip().lower()
                                    if any(kw in val for kw in ["ναι", "yes", "true", "1"]):
                                        e_ext = True

                                is_duplicate = False
                                for emp in known_employees:
                                    if emp['name'].strip().lower() == e_name.lower() or (e_id_num and emp.get('id_number', "").strip().lower() == e_id_num.lower()):
                                        is_duplicate = True
                                        break

                                if not is_duplicate:
                                    new_e = {
                                        'id': str(uuid.uuid4()),
                                        'name': e_name,
                                        'position': e_pos,
                                        'id_number': e_id_num,
                                        'phone': e_phone,
                                        'status': e_status,
                                        'is_external_crew': e_ext
                                    }
                                    new_employees_batch.append(new_e)
                                    known_employees.append(new_e)
                                    success_count += 1
                                else:
                                    error_count += 1

                        skipped = f"Παραλείφθηκαν {error_count} υπάλληλοι επειδή υπήρχαν ήδη στη λίστα."
                        if new_employees_batch and _insert_records('employees', new_employees_batch):
                            message = f"Εισήχθησαν επιτυχώς {success_count} υπάλληλοι!"
                            _finish_action(f"{message} {skipped}" if error_count else message)
                        if error_count > 0:
                            st.warning(skipped)
                except Exception as e:
                    st.error(f"Υπήρξε πρόβλημα με την ανάγνωση του αρχείου: {e}")

    with tab_list:
        st.write("### 📋 Συνολική Λίστα Υπαλλήλων")
        search_query = st.text_input("🔍 Αναζήτηση", placeholder="Ψάξε με Όνομα, Θέση, Ταυτότητα ή Τηλέφωνο...", key="emp_search_bar")
        filtered_emps = st.session_state.employees
        if search_query:
            q = search_query.strip().lower()
            filtered_emps = [
                e for e in st.session_state.employees
                if q in str(e.get('name', '')).lower()
                or q in str(e.get('position', '')).lower()
                or q in str(e.get('id_number', '')).lower()
                or q in str(e.get('phone', '')).lower()
            ]

        with st.expander("🗑️ Μαζική Διαγραφή"):
            emps_to_delete = st.multiselect(
                "Επιλέξτε τους υπαλλήλους που θέλετε να διαγράψετε:",
                options=[e['id'] for e in filtered_emps],
                format_func=utils.get_employee_name,
                key="bulk_delete_emps"
            )
            if st.button("Οριστική Διαγραφή", type="primary", key="btn_bulk_del"):
                if emps_to_delete:
                    deleted_emps = [e for e in st.session_state.employees if e['id'] in emps_to_delete]
                    if utils.db_delete_in('employees', 'id', emps_to_delete, deleted_records=deleted_emps):
                        st.session_state.employees = [emp for emp in st.session_state.employees if emp['id'] not in emps_to_delete]
                        st.rerun()
                else:
                    st.warning("Δεν έχετε επιλέξει κανέναν υπάλληλο.")
        st.divider()

        if not filtered_emps:
            st.info("Δεν βρέθηκαν υπάλληλοι που να ταιριάζουν στα κριτήρια αναζήτησης.")
        else:
            hc1, hc2, hc3, hc4, hc5, hc6, hc7 = st.columns([2, 1.5, 1.5, 1.5, 1.5, 1.5, 1])
            hc1.write("**Ονοματεπώνυμο**")
            hc2.write("**Θέση**")
            hc3.write("**Αρ. Ταυτότητας**")
            hc4.write("**Κινητό**")
            hc5.write("**Κατάσταση**")
            hc6.write("**Εξωτ. Συνεργείο**")
            hc7.write("")
            st.divider()

            for e in filtered_emps:
                col1, col2, col3, col4, col5, col6, col7 = st.columns([2, 1.5, 1.5, 1.5, 1.5, 1.5, 1])
                col1.write(e['name'])
                col2.write(f"*{e.get('position', '')}*")
                col3.write(e.get('id_number') or '-')
                col4.write(e.get('phone') or '-')
                status_val = e.get('status', 'Ενεργός')
                status_color = "#16a34a" if status_val == 'Ενεργός' else "#dc2626"
                col5.markdown(f"<span style='color:{status_color}; font-weight:bold;'>{status_val}</span>", unsafe_allow_html=True)
                col6.write("Ναι" if e.get('is_external_crew', False) else "Όχι")
                if col7.button("❌", key=f"del_emp_{e['id']}"):
                    if utils.db_delete('employees', 'id', e['id'], deleted_records=[e]):
                        st.session_state.employees = [emp for emp in st.session_state.employees if emp['id'] != e['id']]
                        st.rerun()

# --- VIEW: LEAVES ---
elif menu == "Άδειες":
    leave_management.render(active_employee_ids, _insert_records, _update_record, _finish_action)

# --- VIEW: LEAVE SUMMARY ---
elif menu == "Σύνολο Αδειών":
    st.title("📊 Σύνολο Αδειών")
    current_year = date.today().year
    years = list(range(2020, 2036))
    months = [
        "Όλο το έτος",
        "Ιανουάριος",
        "Φεβρουάριος",
        "Μάρτιος",
        "Απρίλιος",
        "Μάιος",
        "Ιούνιος",
        "Ιούλιος",
        "Αύγουστος",
        "Σεπτέμβριος",
        "Οκτώβριος",
        "Νοέμβριος",
        "Δεκέμβριος",
    ]

    col1, col2, col3 = st.columns([1, 1, 1.4])
    with col1:
        selected_year = st.selectbox(
            "Επιλογή Έτους",
            years,
            index=years.index(current_year),
            key="leave_summary_year",
        )
    with col2:
        selected_month_name = st.selectbox(
            "Επιλογή Μήνα",
            months,
            index=0,
            key="leave_summary_month",
        )
    with col3:
        annual_regular_leave_allowance = st.number_input(
            "Ετήσιο δικαίωμα κανονικής άδειας",
            min_value=0,
            max_value=60,
            value=20,
            step=1,
            key="annual_regular_leave_allowance",
            help="Χρησιμοποιείται για τον υπολογισμό πραγματικού υπολοίπου. Η αναρρωτική δεν αφαιρείται.",
        )

    selected_month = months.index(selected_month_name)

    if selected_month == 0:
        period_start = date(selected_year, 1, 1)
        period_end = date(selected_year, 12, 31)
        period_label = f"το έτος: {selected_year}"
    else:
        last_day = calendar.monthrange(selected_year, selected_month)[1]
        period_start = date(selected_year, selected_month, 1)
        period_end = date(selected_year, selected_month, last_day)
        period_label = f"{selected_month_name} {selected_year}"

    st.divider()

    regular_leave_days, sick_leave_days, annual_regular_days = leave_management.leave_totals(
        st.session_state.leaves, period_start, period_end,
    )

    table_data = []
    for emp in st.session_state.employees:
        emp_id = emp['id']
        used_regular = regular_leave_days.get(emp_id, 0)
        used_sick = sick_leave_days.get(emp_id, 0)
        remaining_regular = annual_regular_leave_allowance - annual_regular_days.get(emp_id, 0)

        table_data.append({
            "Ονοματεπώνυμο": emp['name'],
            "Θέση": emp.get('position', ''),
            "Κατάσταση": emp.get('status', 'Ενεργός'),
            "Κανονική Άδεια": used_regular,
            "Αναρρωτική Άδεια": used_sick,
            "Πραγματικό Υπόλοιπο": remaining_regular,
        })

    st.write(f"### Σύνολο Αδειών για: {period_label}")
    st.caption(f"Περίοδος υπολογισμού: {period_start.strftime('%d/%m/%Y')} - {period_end.strftime('%d/%m/%Y')}")
    st.info(f"Οι ημέρες άδειας αφορούν την επιλεγμένη περίοδο. Το υπόλοιπο υπολογίζεται με όλες τις κανονικές άδειες του {selected_year}. Κάθε ημέρα μετρά μία φορά ανά είδος άδειας.")
    st.dataframe(pd.DataFrame(table_data), width="stretch", hide_index=True)


elif menu == "Αντίστροφος Προγραμματισμός" and is_full_admin and config.REVERSE_SCHEDULE_ENABLED:
    import reverse_schedule_ui
    reverse_schedule_ui.render(utils.supabase, get_local_today())

# --- VIEW: WORK HOURS ---
elif menu == "Ώρες Εργασιών":
    st.title("⏱️ Ώρες Εργασιών ανά Μήνα")
    months = ["Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος", "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος"]
    col1, col2, col3 = st.columns([1, 1, 2])
    with col1:
        selected_month_name = st.selectbox("Επιλογή Μήνα", months, index=date.today().month - 1)
    selected_month = months.index(selected_month_name) + 1
    with col2:
        selected_year = st.selectbox("Επιλογή Έτους", list(range(2020, 2036)), index=list(range(2020, 2036)).index(date.today().year))
    st.divider()

    def build_report(*, first_render):
        employees = st.session_state.employees
        employee_hours, needs_review = placement_hours.monthly_employee_hours(
            st.session_state.assignments, (emp["id"] for emp in employees), selected_year, selected_month,
        )
        table_data = [
            {
                "Ονοματεπώνυμο": emp["name"],
                "Θέση": emp.get("position", ""),
                "Κατάσταση": emp.get("status", "Ενεργός"),
                "Συνολικές Ώρες": employee_hours[emp["id"]],
            }
            for emp in employees
        ]
        table = pd.DataFrame(table_data).style.format({"Συνολικές Ώρες": "{:.2f}"})
        names = ", ".join(emp["name"] for emp in employees if emp["id"] in needs_review)

        def draw():
            st.write(f"### Σύνολο Ωρών για: {selected_month_name} {selected_year}")
            if names:
                st.warning(f"Οι βάρδιες με αντικρουόμενες πραγματικές ώρες εξαιρέθηκαν από τα σύνολα για {names}.")
            st.dataframe(table, width="stretch", hide_index=True)

        return draw

    gantt_live_sync.render_live_view(
        utils.supabase, build=build_report, refresh=gantt_live_sync.refresh_schedule,
    )

# --- VIEW: RECURRING ---
elif menu == periodic_visits.MENU:
    periodic_visits.render_management(is_full_admin)

elif menu == background_saves.RECURRING_MENU:
    st.title("🔄 Επαναλαμβανόμενες Εργασίες")
    if not is_full_admin:
        st.info("🔒 Έχετε δικαιώματα μόνο για ανάγνωση.")
    else:
        st.write("Προσθέστε ή επεξεργαστείτε εργασίες που επαναλαμβάνονται «για πάντα» (επεκτείνονται αυτόματα κάθε χρόνο).")

        if "rec_reset_counter" not in st.session_state:
            st.session_state.rec_reset_counter = 0
        rc = st.session_state.rec_reset_counter

        failed_save = background_saves.selected_failure(st.session_state)
        if failed_save:
            background_saves.render_failure(st, failed_save, utils.get_employee_name)

        new_tab = "➕ Νέα Καταχώρηση"
        edit_tab = "⚙️ Διαχείριση/Επεξεργασία Υπαρχουσών"
        tab_new, tab_edit = st.tabs([new_tab, edit_tab], default=edit_tab if failed_save else new_tab)

        with tab_new:
            r_col1, r_col2 = st.columns(2)
            with r_col1:
                r_proj = st.selectbox("Επιλογή Έργου (Από Λίστα)", options=[p['id'] for p in st.session_state.projects], format_func=utils.get_project_name, key=f"new_r_proj_{rc}")
                r_custom_proj_name = st.text_input("Ή πληκτρολογήστε Νέο Έργο", key=f"new_r_custom_proj_{rc}")
                r_address = st.text_input("Διεύθυνση (προαιρετικό)", key=f"new_r_address_{rc}",
                                          placeholder="Οδός, αριθμός, περιοχή")
                c_r_color, c_r_notes = st.columns(2)
                with c_r_color:
                    r_color = st.selectbox("Χρώμα Μπάρας", options=list(config.BASIC_COLORS.keys()), key=f"new_r_color_{rc}")
                with c_r_notes:
                    r_text = st.text_input("Παρατηρήσεις (Προαιρετικό)", key=f"new_r_notes_{rc}")
                r_notes = series_notes(r_text, r_address)
                r_type = st.selectbox("Συχνότητα Επανάληψης", ["Εβδομαδιαία", "Μηνιαία", "Επιλεγμένες Μέρες Εβδομάδας"], key=f"new_r_type_{rc}")

                r_emps, selected_weekdays, selected_weekdays_data = [], [], {}
                if r_type in ["Εβδομαδιαία", "Μηνιαία"]:
                    r_emps = st.multiselect("Προσωπικό (Μόνο Ενεργοί)", options=active_employee_ids, format_func=utils.get_employee_name, key=f"new_r_emps_{rc}")
                else:
                    st.markdown("**Επιλέξτε Μέρες και Προσωπικό (ξεχωριστά ανά μέρα):**")
                    for i, d_name in enumerate(DAY_NAMES):
                        c_chk, c_emp = st.columns([1, 3])
                        if c_chk.checkbox(d_name, value=(i == 0), key=f"new_chk_{i}_{rc}"):
                            selected_weekdays.append(d_name)
                            selected_weekdays_data[d_name] = c_emp.multiselect(
                                f"Προσωπικό ({d_name})",
                                options=active_employee_ids,
                                format_func=utils.get_employee_name,
                                key=f"new_r_emps_day_{i}_{rc}",
                                label_visibility="collapsed"
                            )

            with r_col2:
                r_start_date = st.date_input("Από Ημερομηνία", date.today(), key=f"new_r_start_date_{rc}")
                r_arr, r_start, r_end = st.columns(3)
                with r_arr:
                    use_arr_rec = st.checkbox("Προσέλευση;", key=f"chk_arr_rec_{rc}")
                    r_arrival_time = st.time_input("Ώρα Προσέλευσης", value=datetime.strptime("08:00", "%H:%M").time(), key=f"new_r_arr_{rc}", disabled=not use_arr_rec)
                with r_start:
                    r_start_time = st.time_input("Έναρξη Ώρας", value=datetime.strptime("09:00", "%H:%M").time(), key=f"new_r_start_time_{rc}")
                with r_end:
                    r_end_time = st.time_input("Λήξη Ώρας", value=datetime.strptime("17:00", "%H:%M").time(), key=f"new_r_end_time_{rc}")

            st.info("ℹ️ Η εργασία θα δημιουργήσει βάρδιες για 1 χρόνο. Στη συνέχεια θα επεκτείνεται αυτόματα.")
            col_btn1, col_btn2 = st.columns([1, 1])
            with col_btn1:
                submit_r = st.button("Καταχώρηση Επαναλαμβανόμενης Εργασίας", type="primary", key="btn_new_r", width="stretch")
            with col_btn2:
                if st.button("🧹 Καθαρισμός", key="btn_clear_r", width="stretch"):
                    st.session_state.rec_reset_counter += 1
                    st.rerun()

            if submit_r:
                str_arrival = r_arrival_time.strftime("%H:%M") if use_arr_rec else ""
                str_start, str_end = r_start_time.strftime("%H:%M"), r_end_time.strftime("%H:%M")
                if str_start >= str_end:
                    st.error("Η ώρα λήξης πρέπει να είναι μετά την ώρα έναρξης.")
                elif r_type == "Επιλεγμένες Μέρες Εβδομάδας" and not selected_weekdays:
                    st.error("Επιλέξτε τουλάχιστον μία μέρα της εβδομάδας.")
                elif not r_custom_proj_name.strip() and not r_proj:
                    st.error("Παρακαλώ επιλέξτε ή πληκτρολογήστε ένα Έργο.")
                else:
                    try:
                        recurring_context = load_recurring_context(
                            utils.supabase, selected_weekdays_data if r_type == "Επιλεγμένες Μέρες Εβδομάδας" else r_emps,
                            r_start_date, r_start_date + timedelta(days=365),
                        )
                    except Exception as exc:
                        st.error(f"Δεν έγινε αποθήκευση: αδυναμία ελέγχου διαθεσιμότητας ({exc}).")
                        st.stop()
                    actions = []
                    if r_custom_proj_name.strip():
                        c_name = r_custom_proj_name.strip()
                        existing_p = next((p for p in st.session_state.projects if p['name'].strip().lower() == c_name.lower()), None)
                        if existing_p:
                            final_r_proj_id = existing_p['id']
                        else:
                            final_r_proj_id = str(uuid.uuid4())
                            new_p = {'id': final_r_proj_id, 'name': c_name, 'color': config.BASIC_COLORS[r_color]}
                            if not utils.db_insert('projects', new_p, track=False):
                                st.stop()
                            st.session_state.projects.append(new_p)
                            actions.append({'type': 'insert', 'table': 'projects', 'records': [new_p]})
                    else:
                        final_r_proj_id = r_proj

                    pattern_id = str(uuid.uuid4())
                    r_end_date = r_start_date + timedelta(days=365)
                    dates_to_assign = recurring_dates(
                        r_type, r_start_date, r_start_date, r_end_date, selected_weekdays,
                    )

                    new_assignments_batch = []
                    with st.spinner('Υπολογισμός και καταχώρηση βαρδιών...'):
                        success_count, conflict_count, conflict_details = 0, 0, []
                        for d in dates_to_assign:
                            emps_to_process = selected_weekdays_data.get(DAY_NAMES[d.weekday()], []) if r_type == "Επιλεγμένες Μέρες Εβδομάδας" else r_emps
                            emps_to_process = emps_to_process if emps_to_process else [""]

                            for eid in emps_to_process:
                                final_eid = eid
                                final_start = str_start
                                final_end = str_end
                                final_notes = r_notes

                                new_assign = {
                                    'id': str(uuid.uuid4()),
                                    'recurring_id': pattern_id,
                                    'employeeId': final_eid,
                                    'projectId': final_r_proj_id,
                                    'date': d,
                                    'arrivalTime': str_arrival,
                                    'startTime': final_start,
                                    'endTime': final_end,
                                    'colorName': r_color,
                                    'colorHex': config.BASIC_COLORS[r_color],
                                    'notes': final_notes,
                                    'is_cancelled': False,
                                    'cancel_reason': "",
                                    'is_general': False,
                                }
                                new_assign, unavailable_reason = recurring_assignment(
                                    new_assign, recurring_context, new_assignments_batch,
                                )
                                if unavailable_reason:
                                    conflict_count += 1
                                    conflict_details.append(f"{d:%d/%m/%Y} · {utils.get_employee_name(eid)} · {unavailable_reason} → Χωρίς προσωπικό")
                                new_assignments_batch.append(new_assign)
                                success_count += 1

                        final_employee_ids = selected_weekdays_data if r_type == "Επιλεγμένες Μέρες Εβδομάδας" else r_emps
                        new_pattern = {
                            'id': pattern_id,
                            'projectId': final_r_proj_id,
                            'employeeIds': final_employee_ids,
                            'colorName': r_color,
                            'notes': r_notes,
                            'type': r_type,
                            'weekdays': selected_weekdays,
                            'arrivalTime': str_arrival,
                            'startDate': r_start_date,
                            'startTime': str_start,
                            'endTime': str_end
                        }
                        if not utils.db_insert('recurring_patterns', new_pattern, track=False):
                            if actions:
                                utils.add_transaction(actions)
                                st.warning("Το έργο αποθηκεύτηκε χωριστά. Έλεγξε τη σειρά πριν επαναλάβεις την καταχώρηση.")
                            st.stop()
                        st.session_state.recurring_patterns.append(new_pattern)
                        actions.append({'type': 'insert', 'table': 'recurring_patterns', 'records': [new_pattern]})

                        if new_assignments_batch:
                            st.session_state.assignments.extend(new_assignments_batch)
                            utils.db_insert_bulk_background(
                                'assignments', new_assignments_batch,
                                title=r_custom_proj_name.strip() or utils.get_project_name(final_r_proj_id),
                                recurring_id=pattern_id,
                            )
                            actions.append({'type': 'insert', 'table': 'assignments', 'records': new_assignments_batch})

                    utils.add_transaction(actions)
                    st.session_state.rec_reset_counter += 1
                    if success_count > 0:
                        st.rerun()
                    if conflict_count > 0:
                        st.warning(f"{conflict_count} ανάθεση/εις δεν ήταν διαθέσιμες και καταχωρήθηκαν ως 'Χωρίς προσωπικό'.")
                        with st.expander("Δείτε τις συγκρούσεις"):
                            for c in conflict_details:
                                st.write(f"⚠️ {c}")

        with tab_edit:
            scheduled_patterns = [p for p in st.session_state.recurring_patterns if not periodic_visits.is_target(p)]
            if not scheduled_patterns:
                st.info("Δεν υπάρχουν ενεργές επαναλαμβανόμενες εργασίες.")
            else:
                c_ref1, c_ref2 = st.columns([4, 1])
                with c_ref1:
                    st.caption("💡 Η αυτόματη ανανέωση είναι προσωρινά ανενεργή για να μην διακόπτεται η πληκτρολόγηση σας. Αν περιμένετε αλλαγές από άλλον χρήστη, πατήστε ανανέωση.")
                with c_ref2:
                    if st.button("🔄 Ανανέωση Λίστας", width="stretch", key=f"btn_sync_rec_{rc}"):
                        st.session_state.last_sync_time = None
                        st.rerun()

                pattern_options = {}
                for p in scheduled_patterns:
                    _, details = placement_details.split_notes(p.get('notes'))
                    label = placement_details.project_label(utils.get_project_name(p['projectId']),
                                                            {'address': details['address']})
                    pattern_options[p['id']] = (f"{label} | {p['type']} | Από: {p['startDate']:%d/%m/%Y} "
                                                f"({p['startTime']}-{p['endTime']})")
                selector_key = f"edit_pat_sel_{rc}"
                if save_target and failed_save and failed_save.recurring_id in pattern_options:
                    st.session_state[selector_key] = failed_save.recurring_id
                selected_pattern_id = st.selectbox(
                    "Επιλέξτε Σειρά Εργασιών",
                    options=list(pattern_options),
                    format_func=pattern_options.__getitem__,
                    key=selector_key,
                )

                if selected_pattern_id:
                    pat = next(p for p in st.session_state.recurring_patterns if p['id'] == selected_pattern_id)
                    pat_emp_ids = safe_eval(pat.get('employeeIds'), [])
                    pat_weekdays = safe_eval(pat.get('weekdays'), [])

                    original_text, original_details = placement_details.split_notes(pat.get('notes'))
                    st.warning("Αν αλλάξεις μόνο τη διεύθυνση, ενημερώνονται οι ενεργές βάρδιες από σήμερα "
                               "που έχουν τη διεύθυνση της σειράς. Άλλες αλλαγές επαναδημιουργούν τις βάρδιες "
                               "από την επιλεγμένη «Από Ημερομηνία» και μετά.")

                    r_col1, r_col2 = st.columns(2)
                    with r_col1:
                        proj_ids = [p['id'] for p in st.session_state.projects]
                        def_proj_idx = proj_ids.index(pat['projectId']) if pat['projectId'] in proj_ids else 0
                        e_r_proj = st.selectbox("Επιλογή Έργου (Από Λίστα)", options=proj_ids, index=def_proj_idx, format_func=utils.get_project_name, key=f"er_proj_{selected_pattern_id}_{rc}")
                        e_r_custom_proj_name = st.text_input("Ή πληκτρολογήστε Νέο Έργο (προαιρετικό)", key=f"er_cproj_{selected_pattern_id}_{rc}")
                        e_r_address = st.text_input("Διεύθυνση (προαιρετικό)", value=original_details['address'],
                                                    key=f"er_address_{selected_pattern_id}_{rc}",
                                                    placeholder="Οδός, αριθμός, περιοχή").strip()

                        c_r_color, c_r_notes = st.columns(2)
                        with c_r_color:
                            def_color_idx = list(config.BASIC_COLORS.keys()).index(pat.get('colorName', 'Μπλε')) if pat.get('colorName') in config.BASIC_COLORS else 0
                            e_r_color = st.selectbox("Χρώμα Μπάρας", options=list(config.BASIC_COLORS.keys()), index=def_color_idx, key=f"er_color_{selected_pattern_id}_{rc}")
                        with c_r_notes:
                            e_r_text = st.text_input("Παρατηρήσεις (Προαιρετικό)", value=original_text, key=f"er_notes_{selected_pattern_id}_{rc}")
                        e_r_notes = series_notes(e_r_text, e_r_address, pat.get('notes'))

                        type_opts = ["Εβδομαδιαία", "Μηνιαία", "Επιλεγμένες Μέρες Εβδομάδας"]
                        def_type_idx = type_opts.index(pat['type']) if pat['type'] in type_opts else 0
                        e_r_type = st.selectbox("Συχνότητα Επανάληψης", type_opts, index=def_type_idx, key=f"er_type_{selected_pattern_id}_{rc}")

                        e_r_emps, e_selected_weekdays, e_selected_weekdays_data = [], [], {}
                        crew_changed = False
                        if e_r_type in ["Εβδομαδιαία", "Μηνιαία"]:
                            def_emps = pat_emp_ids if isinstance(pat_emp_ids, list) else []
                            valid_def_emps = [e for e in def_emps if e in active_employee_ids]
                            e_r_emps = st.multiselect("Προσωπικό (Μόνο Ενεργοί)", options=active_employee_ids, default=valid_def_emps, format_func=utils.get_employee_name, key=f"er_emps_{selected_pattern_id}_{rc}")
                            crew_changed = e_r_emps != valid_def_emps
                        else:
                            st.markdown("**Επιλέξτε Μέρες και Προσωπικό (ξεχωριστά ανά μέρα):**")
                            day_names = ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή", "Σάββατο", "Κυριακή"]
                            existing_weekdays = pat_weekdays if isinstance(pat_weekdays, list) else []
                            default_days = [name for i, name in enumerate(day_names)
                                            if name in existing_weekdays or i in existing_weekdays]
                            existing_emp_data = pat_emp_ids if isinstance(pat_emp_ids, dict) else {}

                            for i, d_name in enumerate(day_names):
                                c_chk, c_emp = st.columns([1, 3])
                                is_checked = d_name in default_days
                                if c_chk.checkbox(d_name, value=is_checked, key=f"er_chk_{i}_{selected_pattern_id}_{rc}"):
                                    e_selected_weekdays.append(d_name)
                                    def_emps = existing_emp_data.get(d_name, [])
                                    valid_def_emps = [e for e in def_emps if e in active_employee_ids]
                                    e_selected_weekdays_data[d_name] = c_emp.multiselect(
                                        f"Προσωπικό ({d_name})",
                                        options=active_employee_ids,
                                        default=valid_def_emps,
                                        format_func=utils.get_employee_name,
                                        key=f"er_emps_day_{i}_{selected_pattern_id}_{rc}",
                                        label_visibility="collapsed"
                                    )
                                    crew_changed |= e_selected_weekdays_data[d_name] != valid_def_emps
                            crew_changed |= e_selected_weekdays != default_days

                    with r_col2:
                        e_r_start_date = st.date_input("Από Ημερομηνία", value=pat['startDate'], key=f"er_sdate_{selected_pattern_id}_{rc}")
                        r_arr, r_start, r_end = st.columns(3)

                        existing_arr = str(pat.get('arrivalTime') or '')[:5]
                        with r_arr:
                            e_use_arr_rec = st.checkbox("Προσέλευση;", value=bool(existing_arr), key=f"er_use_arr_{selected_pattern_id}_{rc}")
                            def_arr = datetime.strptime(existing_arr, "%H:%M").time() if existing_arr else datetime.strptime(str(pat['startTime'])[:5], "%H:%M").time()
                            e_r_arrival_time = st.time_input("Ώρα Προσέλευσης", value=def_arr, disabled=not e_use_arr_rec, key=f"er_arr_time_{selected_pattern_id}_{rc}")
                        with r_start:
                            e_r_start_time = st.time_input("Έναρξη Ώρας", value=datetime.strptime(str(pat['startTime'])[:5], "%H:%M").time(), key=f"er_start_{selected_pattern_id}_{rc}")
                        with r_end:
                            e_r_end_time = st.time_input("Λήξη Ώρας", value=datetime.strptime(str(pat['endTime'])[:5], "%H:%M").time(), key=f"er_end_{selected_pattern_id}_{rc}")

                    st.markdown("---")
                    col_b1, col_b2 = st.columns(2)
                    with col_b1:
                        save_rec = st.button("💾 Αποθήκευση Αλλαγών", type="primary", width="stretch", key=f"btn_save_rec_{selected_pattern_id}_{rc}")
                    with col_b2:
                        del_rec = st.button(
                            "🛑 Διακοπή επαναλήψεων (διατήρηση ιστορικού)",
                            width="stretch",
                            key=f"btn_del_rec_{selected_pattern_id}_{rc}"
                        )

                    if del_rec:
                        # ΔΙΑΚΟΠΗ ΣΕΙΡΑΣ: Το ιστορικό μέχρι και σήμερα ΠΑΡΑΜΕΝΕΙ.
                        # Μόνο οι μελλοντικές βάρδιες αυτής της σειράς διαγράφονται.
                        # Οι ιστορικές αποσυνδέονται πρώτα από το recurring_patterns,
                        # ώστε να μην κινδυνεύσουν από ON DELETE CASCADE στη βάση.
                        try:
                            from zoneinfo import ZoneInfo
                            stop_date = datetime.now(ZoneInfo("Europe/Athens")).date()
                        except Exception:
                            stop_date = date.today()

                        series_assigns = [
                            a for a in st.session_state.assignments
                            if a.get('recurring_id') == selected_pattern_id
                        ]
                        dated_assigns = [
                            (a, utils.safe_date_parse(a.get('date')))
                            for a in series_assigns
                        ]

                        if any(d is None for _, d in dated_assigns):
                            st.error(
                                "Η διακοπή ακυρώθηκε: υπάρχουν βάρδιες της σειράς "
                                "χωρίς έγκυρη ημερομηνία. Δεν διαγράφηκε τίποτα."
                            )
                        elif not utils.supabase:
                            st.error(
                                "Η διακοπή δεν μπορεί να αποθηκευτεί: "
                                "δεν υπάρχει σύνδεση με τη Supabase."
                            )
                        else:
                            past_assigns = [a for a, d in dated_assigns if d <= stop_date]
                            future_assigns = [a for a, d in dated_assigns if d > stop_date]
                            past_before = [dict(a) for a in past_assigns]
                            past_after = [
                                {**a, 'recurring_id': None}
                                for a in past_assigns
                            ]
                            cutoff = stop_date.isoformat()

                            try:
                                # 1. Κρατάμε τις παλιές βάρδιες αποσυνδέοντάς τις
                                # από τη σειρά (χωρίς να πειράξουμε καμία άλλη τιμή).
                                utils.supabase.table('assignments').update(
                                    {'recurring_id': None}
                                ).eq('recurring_id', selected_pattern_id).lte(
                                    'date', cutoff
                                ).execute()

                                # Επιβεβαίωση ότι δεν απέμειναν ιστορικές βάρδιες
                                # δεμένες με τη σειρά πριν τη διαγράψουμε.
                                remaining_past = (
                                    utils.supabase.table('assignments')
                                    .select('id')
                                    .eq('recurring_id', selected_pattern_id)
                                    .lte('date', cutoff)
                                    .limit(1)
                                    .execute()
                                )
                                if remaining_past.data:
                                    raise RuntimeError(
                                        "Δεν ολοκληρώθηκε η αποσύνδεση του ιστορικού."
                                    )

                                # 2. Αφαιρούμε μόνο τις βάρδιες από αύριο και μετά.
                                utils.supabase.table('assignments').delete().eq(
                                    'recurring_id', selected_pattern_id
                                ).gt('date', cutoff).execute()

                                # 3. Τερματίζουμε τη σειρά για να μην επανεμφανιστούν.
                                utils.supabase.table('recurring_patterns').delete().eq(
                                    'id', selected_pattern_id
                                ).execute()

                            except Exception as exc:
                                st.error(
                                    "Δεν ολοκληρώθηκε η διακοπή στη βάση: "
                                    f"{exc}. Το ιστορικό δεν διαγράφηκε."
                                )
                            else:
                                # Ενημέρωση του τοπικού state ΜΟΝΟ αφού πετύχει
                                # ο χειρισμός στη βάση.
                                future_ids = {
                                    a['id'] for a in future_assigns if a.get('id')
                                }
                                for a in past_assigns:
                                    a['recurring_id'] = None
                                st.session_state.assignments = [
                                    a for a in st.session_state.assignments
                                    if a.get('id') not in future_ids
                                ]
                                st.session_state.recurring_patterns = [
                                    p for p in st.session_state.recurring_patterns
                                    if p.get('id') != selected_pattern_id
                                ]

                                # Διατήρηση ιστορικού Undo / Redo και συγχρονισμού.
                                actions = []
                                if past_assigns:
                                    actions.append({
                                        'type': 'update',
                                        'table': 'assignments',
                                        'old_records': past_before,
                                        'new_records': past_after
                                    })
                                if future_assigns:
                                    actions.append({
                                        'type': 'delete',
                                        'table': 'assignments',
                                        'records': future_assigns
                                    })
                                actions.append({
                                    'type': 'delete',
                                    'table': 'recurring_patterns',
                                    'records': [dict(pat)]
                                })
                                utils.add_transaction(actions)

                                for a in future_assigns:
                                    if a.get('id'):
                                        utils.track_deletion('assignments', a['id'])
                                utils.track_deletion('recurring_patterns', selected_pattern_id)
                                utils.mark_data_changed()
                                utils.touch_app_sync_state()
                                utils.log_activity(
                                    'ΔΙΑΚΟΠΗ ΣΕΙΡΑΣ',
                                    'recurring_patterns',
                                    f"Διακοπή από {stop_date.strftime('%d/%m/%Y')}: "
                                    f"διατηρήθηκαν {len(past_assigns)} ιστορικές "
                                    f"και αφαιρέθηκαν {len(future_assigns)} μελλοντικές βάρδιες"
                                )

                                st.session_state.rec_reset_counter += 1
                                _finish_action(
                                    f"Η σειρά σταμάτησε. Διατηρήθηκαν "
                                    f"{len(past_assigns)} βάρδιες έως "
                                    f"{stop_date.strftime('%d/%m/%Y')} και "
                                    f"αφαιρέθηκαν {len(future_assigns)} μελλοντικές."
                                )

                    if save_rec:
                        str_arrival = e_r_arrival_time.strftime("%H:%M") if e_use_arr_rec else ""
                        str_start, str_end = e_r_start_time.strftime("%H:%M"), e_r_end_time.strftime("%H:%M")
                        other_fields_unchanged = (
                            e_r_text == original_text
                            and not e_r_custom_proj_name.strip() and e_r_proj == pat['projectId']
                            and e_r_color == list(config.BASIC_COLORS)[def_color_idx]
                            and e_r_type == type_opts[def_type_idx] and not crew_changed
                            and e_r_start_date == pat['startDate'] and str_arrival == (existing_arr or '')
                            and str_start == str(pat['startTime'])[:5] and str_end == str(pat['endTime'])[:5]
                        )
                        if other_fields_unchanged and e_r_address != original_details['address']:
                            _save_series_address(pat, e_r_address, e_r_notes)
                        elif other_fields_unchanged and not failed_save and any(
                                a.get('recurring_id') == selected_pattern_id for a in st.session_state.assignments):
                            st.info("Η διεύθυνση και τα υπόλοιπα στοιχεία της σειράς είναι ήδη αποθηκευμένα.")
                        elif str_start >= str_end:
                            st.error("Η ώρα λήξης πρέπει να είναι μετά την ώρα έναρξης.")
                        elif e_r_type == "Επιλεγμένες Μέρες Εβδομάδας" and not e_selected_weekdays:
                            st.error("Επιλέξτε τουλάχιστον μία μέρα της εβδομάδας.")
                        elif not e_r_custom_proj_name.strip() and not e_r_proj:
                            st.error("Παρακαλώ επιλέξτε ή πληκτρολογήστε ένα Έργο.")
                        else:
                            try:
                                recurring_context = load_recurring_context(
                                    utils.supabase, e_selected_weekdays_data if e_r_type == "Επιλεγμένες Μέρες Εβδομάδας" else e_r_emps,
                                    e_r_start_date, e_r_start_date + timedelta(days=365),
                                )
                            except Exception as exc:
                                st.error(f"Δεν έγινε αποθήκευση: αδυναμία ελέγχου διαθεσιμότητας ({exc}).")
                                st.stop()
                            actions = []
                            if e_r_custom_proj_name.strip():
                                c_name = e_r_custom_proj_name.strip()
                                existing_p = next((p for p in st.session_state.projects if p['name'].strip().lower() == c_name.lower()), None)
                                if existing_p:
                                    final_r_proj_id = existing_p['id']
                                else:
                                    final_r_proj_id = str(uuid.uuid4())
                                    new_p = {'id': final_r_proj_id, 'name': c_name, 'color': config.BASIC_COLORS[e_r_color]}
                                    if not utils.db_insert('projects', new_p, track=False):
                                        st.stop()
                                    st.session_state.projects.append(new_p)
                                    actions.append({'type': 'insert', 'table': 'projects', 'records': [new_p]})
                            else:
                                final_r_proj_id = e_r_proj

                            edit_effective_date = e_r_start_date

                            def _assignment_date_for_recurring_edit(assign):
                                try:
                                    return utils.safe_date_parse(assign.get('date'))
                                except Exception:
                                    return assign.get('date') if isinstance(assign.get('date'), date) else None

                            def _is_current_series_on_or_after_effective_date(assign):
                                if assign.get('recurring_id') != selected_pattern_id:
                                    return False

                                assign_date = _assignment_date_for_recurring_edit(assign)
                                return bool(assign_date and assign_date >= edit_effective_date)

                            # Κρατάμε ανέπαφες όλες τις παλιότερες βάρδιες της σειράς.
                            # Αν μια μπάρα επαναλαμβανόμενου έργου έχει αλλαχθεί χειροκίνητα
                            # σε προηγούμενη ημερομηνία, δεν διαγράφεται και δεν ξαναγράφεται.
                            old_assigns_to_replace = [
                                a for a in st.session_state.assignments
                                if _is_current_series_on_or_after_effective_date(a)
                            ]
                            old_assign_ids = [a['id'] for a in old_assigns_to_replace if a.get('id')]
                            recurring_context['assignments'] = [a for a in recurring_context['assignments'] if a['id'] not in old_assign_ids]

                            # Ασφαλής σειρά:
                            # Πρώτα υπολογίζουμε τις νέες βάρδιες σε προσωρινές λίστες.
                            # Μόνο αφού ολοκληρωθεί ο υπολογισμός, διαγράφουμε τις βάρδιες
                            # από την επιλεγμένη ημερομηνία και μετά, και γράφουμε τις νέες.
                            assignments_without_current_series = [
                                a for a in st.session_state.assignments
                                if not _is_current_series_on_or_after_effective_date(a)
                            ]

                            # Ζωντανό index χωρίς την παλιά σειρά,
                            # ώστε η σειρά να μη συγκρούεται με τον εαυτό της.
                            live_assignments_by_date = {}
                            for _a in assignments_without_current_series:
                                _d = _a.get('date')
                                if _d is not None:
                                    live_assignments_by_date.setdefault(_d, []).append(_a)

                            r_end_date = e_r_start_date + timedelta(days=365)
                            dates_to_assign = recurring_dates(
                                e_r_type, e_r_start_date, e_r_start_date, r_end_date,
                                e_selected_weekdays,
                            )

                            new_assignments_batch = []
                            with st.spinner('Ενημέρωση και επαναϋπολογισμός βαρδιών...'):
                                success_count, conflict_count, conflict_details = 0, 0, []
                                for d in dates_to_assign:
                                    emps_to_process = e_selected_weekdays_data.get(DAY_NAMES[d.weekday()], []) if e_r_type == "Επιλεγμένες Μέρες Εβδομάδας" else e_r_emps
                                    emps_to_process = emps_to_process if emps_to_process else [""]
                                    for eid in emps_to_process:
                                        final_eid = eid
                                        final_start = str_start
                                        final_end = str_end
                                        final_notes = e_r_notes

                                        new_assign = {
                                            'id': str(uuid.uuid4()),
                                            'recurring_id': selected_pattern_id,
                                            'employeeId': final_eid,
                                            'projectId': final_r_proj_id,
                                            'date': d,
                                            'arrivalTime': str_arrival,
                                            'startTime': final_start,
                                            'endTime': final_end,
                                            'colorName': e_r_color,
                                            'colorHex': config.BASIC_COLORS[e_r_color],
                                            'notes': final_notes,
                                            'is_cancelled': False,
                                            'cancel_reason': "",
                                            'is_general': False,
                                        }
                                        new_assign, unavailable_reason = recurring_assignment(
                                            new_assign, recurring_context, new_assignments_batch,
                                        )
                                        if unavailable_reason:
                                            conflict_count += 1
                                            conflict_details.append(f"{d:%d/%m/%Y} · {utils.get_employee_name(eid)} · {unavailable_reason} → Χωρίς προσωπικό")
                                        new_assignments_batch.append(new_assign)
                                        live_assignments_by_date.setdefault(d, []).append(new_assign)
                                        success_count += 1

                                final_employee_ids = e_selected_weekdays_data if e_r_type == "Επιλεγμένες Μέρες Εβδομάδας" else e_r_emps

                                old_pat = dict(pat)
                                updated_pat = dict(pat)
                                updated_pat.update({
                                    'projectId': final_r_proj_id,
                                    'employeeIds': final_employee_ids,
                                    'colorName': e_r_color,
                                    'notes': e_r_notes,
                                    'type': e_r_type,
                                    'weekdays': e_selected_weekdays,
                                    'arrivalTime': str_arrival,
                                    'startDate': e_r_start_date,
                                    'startTime': str_start,
                                    'endTime': str_end
                                })

                                # Από εδώ και κάτω κάνουμε πραγματικές αλλαγές στη βάση/session.
                                # Ο υπολογισμός έχει ήδη ολοκληρωθεί.
                                # A rejected pattern update must leave the existing shifts intact.
                                if not utils.db_update('recurring_patterns', selected_pattern_id, updated_pat,
                                                       old_data=old_pat, track=False, confirm=True):
                                    st.stop()
                                pat.update(updated_pat)
                                if old_assign_ids and not utils.db_delete_in(
                                    'assignments', 'id', old_assign_ids,
                                    deleted_records=old_assigns_to_replace, track=False,
                                ):
                                    st.warning("Η σειρά ενημερώθηκε αλλά η αντικατάσταση των βαρδιών δεν ολοκληρώθηκε. Έλεγξε το πρόγραμμα.")
                                    st.stop()
                                st.session_state.assignments = assignments_without_current_series

                                if new_assignments_batch:
                                    st.session_state.assignments.extend(new_assignments_batch)
                                    utils.db_insert_bulk_background(
                                        'assignments', new_assignments_batch,
                                        title=e_r_custom_proj_name.strip() or utils.get_project_name(final_r_proj_id),
                                        recurring_id=selected_pattern_id,
                                    )
                                    actions.append({'type': 'insert', 'table': 'assignments', 'records': new_assignments_batch})

                            utils.add_transaction(actions)
                            st.session_state.rec_reset_counter += 1
                            if success_count > 0:
                                st.rerun()
                            if conflict_count > 0:
                                st.warning(f"{conflict_count} ανάθεση/εις δεν ήταν διαθέσιμες και καταχωρήθηκαν ως 'Χωρίς προσωπικό'.")
                                with st.expander("Δείτε τις συγκρούσεις"):
                                    for c in conflict_details:
                                        st.write(f"⚠️ {c}")

# --- VIEW: EVALUATIONS ---
elif menu == "Αξιολόγηση Προσωπικού":
    st.markdown(
        """<style>div[data-testid="stFormSubmitButton"] {position: fixed !important; bottom: 40px !important; right: 40px !important; z-index: 99999 !important;} div[data-testid="stFormSubmitButton"] button {box-shadow: 0px 8px 24px rgba(0, 0, 0, 0.4) !important; border: 3px solid #16a34a !important; border-radius: 50px !important; font-weight: bold !important; padding: 15px 30px !important; background-color: white !important; color: #16a34a !important;} div[data-testid="stForm"] {padding-bottom: 120px !important;}</style>""",
        unsafe_allow_html=True
    )
    st.title("⭐ Αξιολόγηση Προσωπικού")

    months = ["Ιανουάριος", "Φεβρουάριος", "Μάρτιος", "Απρίλιος", "Μάιος", "Ιούνιος", "Ιούλιος", "Αύγουστος", "Σεπτέμβριος", "Οκτώβριος", "Νοέμβριος", "Δεκέμβριος"]
    col1, col2 = st.columns(2)
    with col1:
        selected_month_name = st.selectbox("Επιλογή Μήνα", months, index=date.today().month - 1, key="eval_month")
    eval_month = months.index(selected_month_name) + 1
    with col2:
        eval_year = st.selectbox("Επιλογή Έτους", list(range(2020, 2036)), index=list(range(2020, 2036)).index(date.today().year), key="eval_year")
    st.divider()

    month_evals = [e for e in st.session_state.evaluations if e['month'] == eval_month and e['year'] == eval_year]
    if month_evals:
        for ev in month_evals:
            ev['avg'] = (ev.get('cooperation', 0) + ev.get('willingness', 0) + ev.get('behavior', 0)) / 3.0
        max_avg = max([ev['avg'] for ev in month_evals])
        top_evals = [ev for ev in month_evals if ev['avg'] == max_avg]
        st.markdown("### 🏆 Υπάλληλος του Μήνα")
        if max_avg > 0:
            for ev in top_evals:
                st.success(f"🏅 **{utils.get_employee_name(ev['employeeId'])}** — Υψηλότερος Μέσος Όρος: **{max_avg:.2f} / 5**")
        else:
            st.info("Οι βαθμολογίες για αυτόν τον μήνα είναι στο 0.")
    else:
        st.info("Δεν υπάρχουν ακόμα αποθηκευμένες βαθμολογίες για τον επιλεγμένο μήνα.")
    st.divider()

    col_title, col_reset = st.columns([3, 1])
    with col_title:
        st.write("### Φόρμα Βαθμολόγησης")
    with col_reset:
        if is_full_admin:
            if st.button("🔄 Επαναφορά Βαθμολογιών", width="stretch"):
                import database
                database.sync_data_incremental()
                evals_to_delete = [e['id'] for e in month_evals]
                if evals_to_delete:
                    if utils.db_delete_in('evaluations', 'id', evals_to_delete, deleted_records=month_evals):
                        st.session_state.evaluations = [e for e in st.session_state.evaluations if e['id'] not in evals_to_delete]
                        st.rerun()

    if not is_full_admin:
        st.info("🔒 Έχετε δικαιώματα μόνο για ανάγνωση.")

    with st.form("evaluations_form"):
        hc1, hc2, hc3, hc4, hc5 = st.columns([2, 1.5, 1.5, 1.5, 1])
        hc1.write("**Ονοματεπώνυμο**")
        hc2.write("**Συνεργασία**")
        hc3.write("**Προθυμία**")
        hc4.write("**Συμπεριφορά**")
        hc5.write("**Μ.Ό.**")
        st.markdown("---")

        eval_inputs = {}
        is_readonly = not is_full_admin
        for emp in active_employee_ids:
            emp_info = next(e for e in st.session_state.employees if e['id'] == emp)
            existing_eval = next((e for e in month_evals if e['employeeId'] == emp), None)
            dc = existing_eval['cooperation'] if existing_eval else 3
            dw = existing_eval['willingness'] if existing_eval else 3
            db = existing_eval['behavior'] if existing_eval else 3

            c1, c2, c3, c4, c5 = st.columns([2, 1.5, 1.5, 1.5, 1])
            c1.write(f"\n**{emp_info['name']}**")
            eval_inputs[emp] = {
                'coop': c2.selectbox("Συνεργασία", [1, 2, 3, 4, 5], index=dc - 1, key=f"coop_{emp}", label_visibility="collapsed", disabled=is_readonly),
                'will': c3.selectbox("Προθυμία", [1, 2, 3, 4, 5], index=dw - 1, key=f"will_{emp}", label_visibility="collapsed", disabled=is_readonly),
                'behav': c4.selectbox("Συμπεριφορά", [1, 2, 3, 4, 5], index=db - 1, key=f"behav_{emp}", label_visibility="collapsed", disabled=is_readonly),
                'existing_id': existing_eval['id'] if existing_eval else None
            }
            c5.write(f"\n**{((dc + dw + db) / 3.0):.2f}**")

        st.markdown("---")
        submit_eval = st.form_submit_button("💾 Αποθήκευση Αξιολογήσεων", type="primary", width="stretch", disabled=is_readonly)

        if submit_eval and not is_readonly:
            failures, actions = 0, []
            with st.spinner("Αποθήκευση αξιολογήσεων..."):
                for emp_id, data in eval_inputs.items():
                    if data['existing_id']:
                        ev_to_update = next(e for e in st.session_state.evaluations if e['id'] == data['existing_id'])
                        if ev_to_update['cooperation'] != data['coop'] or ev_to_update['willingness'] != data['will'] or ev_to_update['behavior'] != data['behav']:
                            old_ev = dict(ev_to_update)
                            old_payload = {k: v for k, v in old_ev.items() if k != 'avg'}
                            payload = {**old_payload, 'cooperation': data['coop'], 'willingness': data['will'], 'behavior': data['behav']}
                            if not utils.db_update('evaluations', data['existing_id'], payload, track=False, confirm=True):
                                failures += 1
                                break
                            ev_to_update.update(payload)
                            actions.append({'type': 'update', 'table': 'evaluations', 'old_records': [old_payload], 'new_records': [payload]})
                    else:
                        new_eval = {
                            'id': str(uuid.uuid4()),
                            'employeeId': emp_id,
                            'month': eval_month,
                            'year': eval_year,
                            'cooperation': data['coop'],
                            'willingness': data['will'],
                            'behavior': data['behav']
                        }
                        if not utils.db_insert('evaluations', new_eval, track=False):
                            failures += 1
                            break
                        st.session_state.evaluations.append(new_eval)
                        actions.append({'type': 'insert', 'table': 'evaluations', 'records': [new_eval]})
            if actions:
                utils.add_transaction(actions)
            if failures:
                st.warning(f"Η αποθήκευση σταμάτησε. Επιβεβαιώθηκαν {len(actions)} αλλαγές.")
            elif actions:
                _finish_action("Οι αξιολογήσεις αποθηκεύτηκαν επιτυχώς!")

# --- VIEW: AUDIT LOG ---
elif menu == "Καταγραφή Κινήσεων":
    st.title("🛡️ Καταγραφή Κινήσεων (Audit Log)")

    # ΠΡΟΣΘΗΚΗ ΑΣΦΑΛΕΙΑΣ: Φόρτωση ιστορικού on-demand για να μην "σκάει" η εφαρμογή
    if "activity_logs" not in st.session_state:
        with st.spinner("Ανάκτηση ιστορικού..."):
            st.session_state.activity_logs = utils.fetch_paginated("activity_logs")

    col_b1, col_b2 = st.columns([1, 4])
    with col_b1:
        if st.button("🔄 Ανανέωση Ιστορικού", width="stretch"):
            import database
            st.session_state.last_sync_time = None
            database.sync_data_incremental()
            st.session_state.activity_logs = utils.fetch_paginated("activity_logs")
            st.session_state.global_db_ts = "force_refresh"
            st.rerun()
    with col_b2:
        if st.button("🗑️ Καθαρισμός Ιστορικού", type="primary"):
            if utils.supabase and st.session_state.get('activity_logs'):
                try:
                    log_ids = [l['id'] for l in st.session_state.activity_logs]
                    for i in range(0, len(log_ids), 500):
                        utils.supabase.table('activity_logs').delete().in_('id', log_ids[i:i + 500]).execute()
                    st.session_state.activity_logs = []
                    st.session_state.global_db_ts = "force_refresh"
                    _finish_action("Το ιστορικό καθαρίστηκε!")
                except Exception as e:
                    st.error(f"Σφάλμα καθαρισμού: {e}")

    if not st.session_state.get('activity_logs'):
        st.info("Δεν υπάρχουν καταγεγραμμένες κινήσεις ακόμα.")
    else:
        sorted_logs = sorted(st.session_state.activity_logs, key=lambda x: x.get('timestamp', ''), reverse=True)
        TABLE_NAMES_GR = {
            'employees': 'Προσωπικό',
            'projects': 'Έργα',
            'assignments': 'Βάρδιες',
            'leaves': 'Άδειες',
            'recurring_patterns': 'Επαν. Εργασίες',
            'evaluations': 'Αξιολογήσεις'
        }
        log_data = []
        for log in sorted_logs:
            try:
                dt_str = datetime.fromisoformat(log.get('timestamp', '')).strftime("%d/%m/%Y %H:%M:%S")
            except:
                dt_str = log.get('timestamp', '')
            log_data.append({
                "Ημερομηνία/Ώρα": dt_str,
                "Χρήστης": log.get('username', '-'),
                "Ενέργεια": log.get('action_type', '-'),
                "Πίνακας": TABLE_NAMES_GR.get(log.get('table_name', ''), log.get('table_name', '-')),
                "Λεπτομέρειες": utils.parse_old_log_details(log.get('table_name', ''), log.get('details', '-'))
            })
        st.dataframe(pd.DataFrame(log_data), width="stretch", hide_index=True)

