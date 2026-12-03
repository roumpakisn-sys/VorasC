from pathlib import Path


_PROGRESS_SCRIPT = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")


def install_progress():
    import streamlit.components.v1 as components

    components.html(f"<script>{_PROGRESS_SCRIPT}</script>", height=0, width=0)
