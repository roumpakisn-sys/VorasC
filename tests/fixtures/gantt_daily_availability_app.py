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
from test_regression_smoke import get_source_functions


class Rules:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.operation = "select"
        self.values = {}

    def select(self, columns):
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def is_(self, field, value):
        assert value == "null"
        return self.eq(field, None)

    def insert(self, values):
        self.operation, self.values = "insert", values
        return self

    def update(self, values):
        self.operation, self.values = "update", values
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def execute(self):
        if self.operation == "insert":
            row = dict(self.values, created_at="2026-11-01T00:00:00+00:00")
            self.rows.append(row)
            return SimpleNamespace(data=[dict(row)])
        selected = [row for row in self.rows if all(row.get(k) == v for k, v in self.filters.items())]
        if self.operation == "update":
            for row in selected:
                row.update(self.values)
        if self.operation == "delete":
            for row in selected:
                self.rows.remove(row)
        return SimpleNamespace(data=[dict(row) for row in selected])


st.set_page_config(layout="wide")
st.caption("Δοκιμή έξω από το διάγραμμα")
state = st.session_state
state.authenticated = True
state.current_user = "test"
state.employees = [{"id": "worker", "name": "Άννα", "is_external_crew": True}]
state.leaves = []
state.assignments_by_date = {}
state.setdefault("rules", [])
client = SimpleNamespace(table=lambda _: Rules(state.rules))
week = date(2026, 11, 16)

daily.show_pending(client, lambda *_: None)
functions = get_source_functions(ROOT / "gantt_html.py", ("build_html_gantt", "get_local_today"), {
    "datetime": datetime, "timedelta": timedelta, "html_utils": html, "base64": base64,
    "st": st, "utils": SimpleNamespace(supabase=client),
    "config": SimpleNamespace(BLUE_STACK_HEX="#0000ff"),
    "fetch_rules": lambda _: (state.rules, ""), "matches": matches, "rule_window": rule_window,
})
chart = functions["build_html_gantt"]({}, week, 1, {}, 650, daily_availability=True)
daily.handle_click(click_detector(chart, key="daily_chart"), week, enabled=True)
