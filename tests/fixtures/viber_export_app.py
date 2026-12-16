"""Real Viber page with synthetic data, no connection to production services."""
from datetime import date, datetime, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))
import placement_roles
import placement_details
import viber_changes
today = date.today()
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
    get_project_info=lambda pid: {"name": "Έργο"},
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
                               message_blocks=viber_changes.message_blocks)
with patch.dict(sys.modules, {"utils": fake_utils, "viber_changes": fake_changes}):
    exec(compile(path.read_text(), str(path), "exec"), globals())
