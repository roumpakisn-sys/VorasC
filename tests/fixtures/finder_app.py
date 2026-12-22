"""Synthetic browser fixture for the HTML schedule finder. No database connection."""
from datetime import date
from pathlib import Path
import sys
from unittest.mock import patch

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_reverse_schedule import data, reader, shift, DAY
from reverse_schedule_ui import render

st.set_page_config(layout="wide")
context = data()
context["employees"][0]["is_external_crew"] = True
context["employees"][1]["is_external_crew"] = True
context["employees"].append(dict(id="e4", name="Άτομο 4", is_external_crew=True))
if st.query_params.get("crew") == "large":
    context["employees"].extend(dict(id=f"e{i}", name=f"Ομάδα {i}", is_external_crew=True)
                                for i in range(5, 12))
context["assignments"] = [dict(shift("e3", "14:00", "16:00"), projectId="p2")]
context["leaves"] = [dict(employeeId="e4", startDate=date(2027, 1, 12), endDate=date(2027, 1, 13))]
st.session_state.update(authenticated=True, current_user="test",
                        projects=[dict(id="p1", name="Δοκιμαστικό έργο")], employees=context["employees"])
client = reader(context)
with patch("streamlit.switch_page") as switch:
    render(client, DAY)
    if switch.called:
        payload = st.session_state.reverse_placement
        st.success(f"Μεταφορά {payload['start_time']}–{payload['end_time']} · " + ", ".join(payload["employee_ids"]))
        details = payload["project_details"]
        st.text(" | ".join([payload["custom_project"], details["address"], details["contact_phone"], payload["notes"]]))
