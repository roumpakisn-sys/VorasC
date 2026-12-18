"""Compatibility for VorasC's three trusted, HTML-only embeds.

The interactive Gantt component is deliberately unchanged. These helpers are
only for app-owned scripts and templates with safely serialized field values.
"""

_HIDDEN_TITLES = {
    "clock": "vorasc_internal_clock",
    "placement_scroll": "vorasc_internal_placement_scroll",
}


def render_hidden_script(markup, *, kind):
    """Run an app-owned script in an iframe, with no visible layout element."""
    import streamlit as st

    title = _HIDDEN_TITLES[kind]
    iframe = getattr(st, "iframe", None)
    if callable(iframe):
        # The current API requires positive pixel dimensions. Hide the precise
        # element container, not other iframes or their parent column.
        st.html(f'<style>[data-testid="stElementContainer"]:has(iframe[title="{title}"])'
                '{display:none!important}</style>')
        return iframe(markup, width=1, height=1, tab_index=-1, alt=title)

    # Compatibility with the supported minimum Streamlit 1.52.
    from streamlit.components.v1 import html
    return html(markup, width=0, height=0)


def render_document(markup, *, title, height=680):
    """Keep the editor isolated, interactive and scrollable for printing/PDF."""
    import streamlit as st

    iframe = getattr(st, "iframe", None)
    if callable(iframe):
        return iframe(markup, width="stretch", height=height, alt=title)

    from streamlit.components.v1 import html
    return html(markup, height=height, scrolling=True)
