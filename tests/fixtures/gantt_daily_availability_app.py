"""Use the real Gantt and availability dialog with an in-memory rules table."""
import base64
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import sys
from types import SimpleNamespace

import streamlit as st
from st_click_detector import click_detector

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from availability_rules import matches, rule_window
import gantt_daily_availability as daily
from gantt_engine import generate_gantt_chart
from test_regression_smoke import get_source_functions


st.set_page_config(layout="wide")
st.caption("Δοκιμή έξω από το διάγραμμα")
state = st.session_state
state.authenticated = True
state.current_user = "test"
state.employees = [{"id": "worker", "name": "Άννα", "is_external_crew": True}]
state.leaves = []
state.projects = [{"id": "p", "name": "Έργο δοκιμής"}]
state.setdefault("rules", [])
week = date(2026, 11, 16)
state.setdefault("assignments", [
    dict(id="a", employeeId="worker", projectId="p", date=week.isoformat(), startTime="13:00",
         endTime="17:00", notes="Ίδιες οδηγίες"),
])


def rpc(name, params):
    def execute():
        if name == "assignment_validation_context":
            return SimpleNamespace(data={
                "rules": list(state.rules),
                "assignments": [row for row in state.assignments
                                if row["employeeId"] in params["p_employee_ids"]
                                and params["p_first"] <= row["date"] <= params["p_last"]],
            })
        assert name == "save_gantt_daily_availability"
        employee_id, day = params["p_employee_id"], params["p_day"]
        rows = [dict(row, employeeId="") for row in params["p_expected_rows"]]
        reason = params["p_reason"]
        state.rules = [r for r in state.rules if (r["employee_id"], r["rule_date"]) != (employee_id, day)]
        if reason is not None:
            state.rules.append(dict(employee_id=employee_id, rule_date=day, note=reason,
                                    scope="date", kind="unavailable", is_active=True))
        return SimpleNamespace(data={"request_id": params["p_request_id"], "changed": True, "rows": rows})
    return SimpleNamespace(execute=execute)


def on_change(name, day, unavailable, rows):
    updated = {row["id"]: row for row in rows}
    state.assignments = [updated.get(row["id"], row) for row in state.assignments]


client = SimpleNamespace(rpc=rpc, get_project_name=lambda _: "Έργο δοκιμής")
daily.show_pending(client, on_change)
state.assignments_by_date = {week: [dict(row, date=week) for row in state.assignments]}
_, groups, _ = generate_gantt_chart(
    week, 1, False, 0, state.assignments_by_date, state.leaves, state.employees, state.projects,
    {"worker": state.employees[0]}, {"p": state.projects[0]},
)
functions = get_source_functions(ROOT / "gantt_html.py", ("build_html_gantt", "get_local_today"), {
    "datetime": datetime, "timedelta": timedelta, "html_utils": html, "base64": base64,
    "st": st, "utils": SimpleNamespace(supabase=client, get_project_name=client.get_project_name),
    "config": SimpleNamespace(BLUE_STACK_HEX="#0000ff"),
    "fetch_rules": lambda _: (state.rules, ""), "matches": matches, "rule_window": rule_window,
})
chart = functions["build_html_gantt"](groups, week, 1, {key: "bar-fixture" for key in groups}, 650,
                                      daily_availability=True)
daily.handle_click(click_detector(chart, key="daily_chart"), week, enabled=True)
