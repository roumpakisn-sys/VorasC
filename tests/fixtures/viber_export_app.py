"""Real Viber page with synthetic data, no connection to production services."""
from datetime import date, datetime, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st

if st.config.get_option("global.appTest"):
    # AppTest's runtime has a mock registry in Streamlit 1.52.
    from streamlit.components.v2.component_manager import BidiComponentManager
    from streamlit.runtime import Runtime

    Runtime.instance().bidi_component_registry = BidiComponentManager()

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
import placement_roles
import placement_details
import viber_changes
today = date.today()
chain = st.session_state.get("fixture_chain") or st.query_params.get("sites") == "chain"
empty = {"id": "empty", "employeeId": "", "projectId": "p1", "date": today,
         "startTime": "09:00", "endTime": "12:00", "arrivalTime": "",
         "notes": "[Άδεια: Μαρία]"}
assignments = [empty]
if st.session_state.get("fixture_covered", True):
    assignments.append({**empty, "id": "replacement", "employeeId": "e2",
                        "notes": placement_details.combine_notes(placement_roles.combine_notes(
                            st.session_state.get("fixture_notes", "Κλειδιά στη ρεσεψιόν"),
                            st.session_state.get("fixture_contacts", {})),
                            st.session_state.get("fixture_project_details", {}))})
    if st.session_state.get("fixture_duplicate_worker"):
        assignments.append({**assignments[-1], "id": "second", "employeeId": "e3"})
if st.session_state.get("fixture_more_projects") or st.query_params.get("projects") == "many":
    assignments.extend([
        {**empty, "id": "evening", "employeeId": "e3", "startTime": "13:00", "endTime": "16:00"},
        {**empty, "id": "second-project", "employeeId": "e2", "projectId": "p2",
         "startTime": "15:00", "endTime": "17:00", "notes": "Κλειδιά δεύτερου έργου"},
    ])
if chain:
    assignments = [
        {**empty, "id": "egnatia-am", "employeeId": "e2",
         "notes": placement_details.combine_notes("", {"address": "Εγνατία 10"})},
        {**empty, "id": "tsimiski", "employeeId": "e3",
         "notes": placement_details.combine_notes("", {"address": "Τσιμισκή 20"})},
        {**empty, "id": "egnatia-pm", "employeeId": "e2", "startTime": "13:00", "endTime": "16:00",
         "notes": placement_details.combine_notes("", {"address": "Εγνατία 10", "contact_phone": "2310 123456"})},
        {**empty, "id": "no-address", "employeeId": "e3", "projectId": "p2", "notes": "",
         "startTime": "15:00", "endTime": "17:00"},
    ]
st.session_state.setdefault("authenticated", True)
st.session_state.setdefault("current_user", "Admin")
st.session_state.setdefault("fixture_publications", {})
st.session_state.setdefault("assignments", assignments)
st.session_state.setdefault("leaves", [{"id": "leave", "employeeId": "e1",
    "startDate": today, "endDate": today, "substituteId": "e2"}])
names = {"e1": "Μαρία", "e2": "Άννα", "e3": "Ελένη"}
fake_utils = SimpleNamespace(
    supabase=object(),
    init_data_and_sync=lambda: None, setup_shared_ui=lambda **kwargs: None,
    get_project_info=lambda pid: {"name": "Δεύτερο έργο" if pid == "p2" else "EVEREST" if chain else "Έργο"},
    get_employee_name=lambda eid: names.get(eid, "Χωρίς Προσωπικό"),
)

def load_publications(client, owner, start, end):
    return {day: row for day, row in st.session_state.fixture_publications.items()
            if start.isoformat() <= day <= end.isoformat()}


def save_publication(client, owner, day, snapshot, previous):
    rows = st.session_state.fixture_publications
    key = day.isoformat()
    if rows.get(key) is not previous:
        return False
    rows[key] = {"work_date": key, "snapshot": snapshot, "revision": str(len(rows)),
                 "sent_at": datetime.now(timezone.utc).isoformat()}
    return True


path = root / "pages/3_Viber_Export.py"
fake_changes = SimpleNamespace(load_publications=load_publications, save_publication=save_publication,
                               compare_publication=viber_changes.compare_publication)
with patch.dict(sys.modules, {"utils": fake_utils, "viber_changes": fake_changes}):
    exec(compile(path.read_text(), str(path), "exec"), globals())
