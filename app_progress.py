from pathlib import Path


_PROGRESS_SCRIPT = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")


def install_progress():
    import streamlit as st

    st.html(
        '<style>[data-testid="stElementContainer"]:has(#staff-progress-mount) { display: none; }</style>'
        '<span id="staff-progress-mount" hidden></span>'
        f"<script>{_PROGRESS_SCRIPT}</script>",
        unsafe_allow_javascript=True,
    )
