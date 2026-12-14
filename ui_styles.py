"""Install page styles independently of Streamlit's rerendered elements."""

import json


def install_stylesheet(name, css):
    import streamlit as st

    # Keep CSS inside the script string even if it contains HTML syntax.
    payload = json.dumps([f"staff-style-{name}", css]).replace("<", "\\u003c")
    st.html(
        '<style>[data-testid="stElementContainer"]:has(.staff-style-mount) { display: none; }</style>'
        '<span class="staff-style-mount" hidden></span>'
        f"""<script>
        (() => {{
            const [id, css] = {payload};
            const existing = document.getElementById(id);
            if (existing) {{
                if (existing.textContent !== css) existing.textContent = css;
                return;
            }}
            const style = document.createElement("style");
            style.id = id;
            style.textContent = css;
            document.head.append(style);
        }})();
        </script>""",
        unsafe_allow_javascript=True,
    )
