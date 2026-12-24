"""Employee directory with synthetic employees and a status-only in-memory writer."""
from datetime import date
from pathlib import Path
import sys
from unittest.mock import Mock

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_employee_directory import PERSON
from employee_directory import render
from reverse_schedule import Search, find_slots

st.set_page_config(layout="wide")
state = st.session_state
state.update(authenticated=True, current_user="test")
state.setdefault("employees", [dict(PERSON), dict(PERSON, id="other", name="Νίκος Δείγμα",
                                                 phone="", id_number="", status="Ανενεργός")])
state.setdefault("changes", 0)
day = date(2027, 1, 11)
history = [dict(employeeId=PERSON["id"], date=day, startTime="06:00", endTime="07:00")]


def update(values):
    assert set(values) == {"status"}
    state.changes += 1
    current = next(row for row in state.employees if row["id"] == PERSON["id"])
    query = Mock()
    query.eq.return_value = query
    query.execute.return_value.data = [dict(current, **values)]
    return query


# This fixture runs alone in its own Streamlit process, including during callbacks.
table = Mock()
table.update.side_effect = update
table.select.return_value.eq.return_value.limit.return_value.execute.return_value.data = [
    row for row in state.employees if row["id"] == PERSON["id"]
]
services = Mock()
services.supabase.table.return_value = table
sys.modules["utils"] = services
st.html('<style>:root { --gantt-directory-content-display: block; }</style>')
render(state.employees)
data = dict(employees=state.employees, assignments=history, leaves=[], rules=[])
slot, = find_slots(Search("p1", (day,), 1, 60, 540, 600, 30, 480), data, [])
st.text(f"Μεταβολές {state.changes} · Καρτέλες {len(state.employees)} · Προτάσεις {len(slot.people)}")
