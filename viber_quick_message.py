"""Mount the selectable preview for the daily Viber message."""

import json
from pathlib import Path

import placement_details

KEY = "viber_quick_branches"
ASSETS = Path(__file__).with_name("assets")
HTML = """
<div class="viber-quick">
    <div class="viber-copy">
        <button type="button">Αντιγραφή για Viber</button>
        <span role="status"></span>
    </div>
    <textarea hidden readonly aria-label="Μήνυμα για αντιγραφή"></textarea>
    <div class="viber-content"></div>
</div>
"""
CSS = """
.viber-quick {
    padding: .8rem 1rem;
    border-radius: .55rem;
    background: var(--st-secondary-background-color, #f3f4f6);
    color: var(--st-text-color, #233047);
}
.viber-copy {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: .6rem;
}
.viber-copy button {
    border: 1px solid var(--st-border-color, #c0c6d1);
    border-radius: .45rem;
    background: var(--st-background-color, #fff);
    color: inherit;
    padding: .32rem .65rem;
    font: inherit;
    cursor: pointer;
}
.viber-quick :is(button, input):focus-visible {
    outline: 2px solid var(--st-primary-color, #6d4aae);
    outline-offset: 2px;
}
.viber-quick textarea { width: 100%; box-sizing: border-box; margin-top: .5rem; }
.viber-content { font: .9rem/1.5 ui-monospace, monospace; overflow-wrap: anywhere; }
.viber-content p { margin: .7rem 0 0; white-space: pre-wrap; }
.viber-content article { margin-top: .7rem; }
.viber-content label { display: flex; align-items: start; gap: .45rem; cursor: pointer; }
.viber-content input { flex: none; margin: .25em 0 0; accent-color: var(--st-primary-color, #6d4aae); }
.viber-content article p { margin: 0 0 0 1.4rem; }
.viber-content article[data-excluded] { opacity: .65; }
"""


def branch_key(project_id, details):
    address = placement_details.normalize(details)["address"]
    return json.dumps([str(project_id), address], ensure_ascii=False, separators=(",", ":"))


def render(data, day):
    import streamlit as st

    widget_key = f"{KEY}_{day.isoformat()}"

    def remember_selection():
        st.session_state[KEY] = {"excluded": st.session_state[widget_key].get("excluded", [])}

    component = st.components.v2.component(
        "staffpro_viber_quick", html=HTML, css=CSS,
        js=(ASSETS / "viber_quick_message.js").read_text(encoding="utf-8"),
    )
    component(data=data, key=widget_key, default={"excluded": data["excluded"]}, on_excluded_change=remember_selection)
