"""Synthetic browser fixture for the HTML schedule finder. No database connection."""
from datetime import date, datetime
from pathlib import Path
import sys
from types import SimpleNamespace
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
                        projects=[dict(id="p1", name="Δοκιμαστικό έργο"), dict(id="p2", name="Γραφεία"),
                                  dict(id="p3", name="Αποθήκη"), dict(id="p4", name="Σχολείο")],
                        employees=context["employees"], assignments_by_date={DAY: [
                            dict(shift("", "06:00", "09:00"), projectId="p3"),
                            dict(shift("", "13:00", "17:00"), projectId="p4"),
                            dict(shift("", "17:00", "21:00"), projectId="p3"),
                            shift("", "23:00", "23:30", is_cancelled=True)]})
client = reader(context)
blocked = date(2027, 1, 15)
all_day = shift("", "06:00", "21:00", blocked)
st.session_state.assignments_by_date[blocked] = [all_day]
client.table.return_value.execute.return_value = SimpleNamespace(data=[all_day], count=1)
if st.query_params.get("message"):
    from time import sleep
    from message_planner import launch
    from ui_styles import install_stylesheet

    controls = Path(__file__).resolve().parents[2] / "staff_controls.css"
    install_stylesheet("controls", controls.read_text(encoding="utf-8"))

    # Give the frontend time to paint intermediate fragment updates.
    read_context = client.rpc.side_effect

    def delayed_read(*args, **kwargs):
        sleep(0.35)
        return read_context(*args, **kwargs)

    client.rpc.side_effect = delayed_read

    def fake_save(before, rows, project, extra_validation):
        assert not before and not extra_validation(rows, context)
        st.session_state.setdefault("fake_saves", []).append(rows)
        return rows

    today = (datetime(2026, 12, 24, 6) if st.query_params.get("message") == "past"
             else datetime(2027, 1, 11, 6))
    if st.query_params.get("message") == "past":
        st.session_state.projects.append(dict(id="eko", name="ΕΚΟ Γεωργικής Σχολής"))
    launch(client, fake_save, lambda: today)
    for batch in st.session_state.get("fake_saves", []):
        st.text(f"Δοκιμή · {len(batch)} · {batch[0]['startTime']} · {batch[0]['notes']}")
    st.stop()

with patch("streamlit.switch_page") as switch:
    render(client, DAY)
    if switch.called:
        payload = st.session_state.reverse_placement
        st.success(f"Μεταφορά {payload['start_time']}–{payload['end_time']} · " + ", ".join(payload["employee_ids"]))
        details = payload["project_details"]
        st.text(" | ".join([payload["custom_project"], details["address"], details["contact_phone"], payload["notes"]]))
