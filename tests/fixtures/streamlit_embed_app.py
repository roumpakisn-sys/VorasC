"""Browser fixture: real clock, placement scroll and DEE editor; no database."""
import ast
from datetime import date
from pathlib import Path
import sys
import uuid

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import gantt_dee
import streamlit_embeds
from ui_shell import render_clock


st.set_page_config(layout="wide")
case = st.query_params.get("case", "scripts")
if case == "scripts":
    render_clock()
    st.button("Επανεκτέλεση", key="clock_rerun")
    jump = st.button("Μετάβαση στη φόρμα", key="jump")
    st.html('<div style="height:1400px">Πριν από τη φόρμα</div>')
    with st.container(key="gantt_tools"):
        st.write("Εργαλεία Gantt")
    st.html('<header id="gantt-edit-placement">Επεξεργασία Μπάρας της Εβδομάδας</header>')
    if jump:
        # Use the actual function without importing the live scheduling page.
        path = ROOT / "pages" / "1_Gantt_Dashboard.py"
        fn = next(node for node in ast.parse(path.read_text(encoding="utf-8")).body
                  if isinstance(node, ast.FunctionDef) and node.name == "_scroll_to_placement_form")
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), globals())
        _scroll_to_placement_form("gantt-edit-placement")
    st.html('<div style="height:1200px">Μετά τη φόρμα</div>')
elif case == "search":
    from gantt_search import render_schedule_search
    from gantt_export import render_gantt_html_export

    state = st.session_state
    state.runs = state.get("runs", 0) + 1
    state.local_gantt_version = 1
    state.proj_map = {"p": {"name": "Δοκιμή"}}
    state.emp_map = {"e": {"name": "Μαρία"}}
    day = date(2026, 12, 21)
    state.assignments_by_date = {day: [
        {"id": "a", "projectId": "p", "employeeId": "e", "startTime": "09:00", "endTime": "12:00"},
    ]}
    st.caption(f"Full renders {state.runs}")
    st.caption(f"Selected {state.get('selected', 'none')}")

    def select(day, ident):
        state.selected = ident

    render_schedule_search(state, day, select, key="desk", label="Αναζήτηση βάρδιας")
    render_gantt_html_export("<p>Test chart</p><aside class='gantt-day-notes'>Private note</aside>", day)
else:
    variant = st.query_params.get("variant", gantt_dee.TRUEWORK)
    assert variant in gantt_dee.TITLES
    st.session_state["emp_map"] = {
        "e1": {"name": "Δοκιμή Α"},
        "e2": {"name": "Δοκιμή Β"},
        "e3": {"name": "Δοκιμή Γάμμα"},
        "e4": {"name": "Παλαιός Γάμμα", "status": "Ανενεργός"},
    }
    group = {
        "Project": "ΜΑΣΟΥΤΗΣ (259)" if variant == gantt_dee.MASOUTIS else "Δοκιμή",
        "ProjectDetails": {"address": "Εγνατία 10"},
        "Date": date(2026, 12, 18),
        "EmployeeIds": ["e1", "e2"],
        "StartTime": "07:00",
        "EndTime": "09:00",
        "SupportRoles": {"supervisor": "Υπεύθυνος Α, Υπεύθυνος Β"},
        "IsGeneral": True,
    }
    if st.button("Άνοιγμα ΔΕΕ"):
        gantt_dee.handle_click(
            f"{gantt_dee.EVENT_PREFIX}safe:{variant}:{uuid.uuid4()}",
            {"safe": "bar"}, {"bar": group}, enabled=True,
        )
