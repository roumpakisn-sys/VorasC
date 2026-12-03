from pathlib import Path


_PROGRESS_SCRIPT = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")


def progress_markup():
    return f"<script>{_PROGRESS_SCRIPT}</script>"


def install_progress():
    import streamlit.components.v1 as components

    components.html(progress_markup(), height=0, width=0)
