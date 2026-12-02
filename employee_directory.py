"""Read-only employee lookup embedded in the Gantt dashboard."""

import json
from pathlib import Path


_FIELDS = ("name", "position", "phone", "id_number", "status")
_TEMPLATE = Path(__file__).with_suffix(".html")


def build_directory_html(employees):
    rows = []
    for employee in employees:
        if not isinstance(employee, dict) or not str(employee.get("name") or "").strip():
            continue
        row = {field: str(employee.get(field) or "").strip() for field in _FIELDS}
        row["status"] = row["status"] or "Ενεργός"
        row["is_external_crew"] = bool(employee.get("is_external_crew", False))
        rows.append(row)

    # Keep JSON inside its script element even when a value contains HTML.
    payload = (json.dumps(rows, ensure_ascii=False)
               .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return _TEMPLATE.read_text(encoding="utf-8").replace("<!--DIRECTORY_DATA-->", payload)


def render(employees):
    import streamlit as st
    from streamlit.components.v1 import html

    with st.expander("Ευρετήριο υπαλλήλων"):
        html(build_directory_html(employees), height=340, scrolling=True)
