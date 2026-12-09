import streamlit as st
from base64 import b64encode
from datetime import timedelta
from pathlib import Path

from gantt_helpers import get_local_today


_GANTT_PAGE_BANNER = b64encode(
    (Path(__file__).with_name("assets") / "gantt-page-banner.webp").read_bytes()
).decode("ascii")


def go_to_today(clear_bar_selection):
    new_date = get_local_today()
    st.session_state.view_week_date = new_date
    st.session_state.date_picker = new_date
    clear_bar_selection()


def render_current_week_button(clear_bar_selection):
    st.button(
        "Τρέχουσα εβδομάδα",
        key="gantt_current_week",
        help="Επιστροφή στην τρέχουσα εβδομάδα",
        on_click=go_to_today,
        args=(clear_bar_selection,),
        width="stretch",
    )


def render_gantt_controls(clear_bar_selection):
    """
    Render του πάνω control panel του Gantt.

    Επιστρέφει:
    start_of_week, zoom_level, zoom_factor, presentation_mode, gantt_height_px
    """

    def sync_from_widget():
        st.session_state.view_week_date = st.session_state.date_picker
        clear_bar_selection()

    def go_prev_week():
        new_date = st.session_state.view_week_date - timedelta(days=7)
        st.session_state.view_week_date = new_date
        st.session_state.date_picker = new_date
        clear_bar_selection()

    def go_next_week():
        new_date = st.session_state.view_week_date + timedelta(days=7)
        st.session_state.view_week_date = new_date
        st.session_state.date_picker = new_date
        clear_bar_selection()

    # --- ΣΥΜΠΙΕΣΗ ΤΟΥ ΠΑΝΩ ΜΕΡΟΥΣ ΣΕ ΜΙΑ ΣΥΜΠΑΓΗ ΓΡΑΜΜΗ (Compact UI) ---
    st.html(
        """
    <style>
    .block-container, [data-testid="block-container"] {
        max-width: 98% !important;
        padding-top: 3.75rem !important;
        padding-bottom: 0.5rem !important;
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }
    div[data-testid="stNotification"], .stAlert {
        padding: 2px 10px !important;
        margin-top: 0px !important;
        margin-bottom: 2px !important;
    }
    div[data-testid="stNotification"] p, .stAlert p {
        margin: 0 !important;
        font-size: 13px !important;
    }
    </style>
    """,
    )

    st.html(f'<img class="gantt-page-banner" src="data:image/webp;base64,{_GANTT_PAGE_BANNER}" alt="">')

    with st.container(key="gantt_overview"):
        st.html("""
            <header class="gantt-overview-heading">
                <span class="gantt-overview-symbol" aria-hidden="true"></span>
                <h3>Εβδομαδιαίο Χρονοδιάγραμμα Πόρων</h3>
            </header>
        """)

        with st.container(key="gantt_overview_controls"):
            previous, week, following, zoom, height = st.columns(
                [1, 4, 1, 4, 4], gap="small", vertical_alignment="center",
            )
            previous.button(
                "Προηγούμενη εβδομάδα", key="gantt_week_previous",
                help="Προηγούμενη εβδομάδα", on_click=go_prev_week, width="stretch",
            )
            week.date_input(
                "Εβδομάδα",
                value=st.session_state.view_week_date,
                key="date_picker",
                on_change=sync_from_widget,
                label_visibility="collapsed",
            )
            following.button(
                "Επόμενη εβδομάδα", key="gantt_week_next",
                help="Επόμενη εβδομάδα", on_click=go_next_week, width="stretch",
            )
            if "gantt_zoom_level" not in st.session_state:
                st.session_state.gantt_zoom_level = 100
            zoom_level = zoom.slider(
                "Ζουμ",
                min_value=50,
                max_value=200,
                value=st.session_state.gantt_zoom_level,
                step=5,
                key="gantt_zoom_slider",
            )
            st.session_state.gantt_zoom_level = zoom_level
            if "gantt_height_px" not in st.session_state:
                st.session_state.gantt_height_px = 650
            gantt_height_px = height.slider(
                "Ύψος Gantt",
                min_value=400,
                max_value=1200,
                value=st.session_state.gantt_height_px,
                step=25,
                help="Αυξομείωση του κάθετου μεγέθους του παραθύρου Gantt.",
                key="gantt_height_slider",
            )

    start_of_week = st.session_state.view_week_date - timedelta(days=st.session_state.view_week_date.weekday())
    # Όταν αλλάζει το ύψος, ανανεώνουμε το component key του Gantt.
    # Το st_click_detector μερικές φορές κρατάει παλιό iframe αν το key μείνει ίδιο.
    if st.session_state.get("last_gantt_height_px") != gantt_height_px:
        st.session_state.gantt_height_px = gantt_height_px
        st.session_state.last_gantt_height_px = gantt_height_px
        st.session_state.detector_version = st.session_state.get("detector_version", 0) + 1
    else:
        st.session_state.gantt_height_px = gantt_height_px

    zoom_factor = zoom_level / 100.0

    return start_of_week, zoom_level, zoom_factor, False, gantt_height_px

