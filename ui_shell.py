import streamlit as st
import streamlit.components.v1 as components
from datetime import date, timedelta, datetime
import json
from base64 import b64encode
from html import escape
from pathlib import Path
from urllib.parse import quote


_ARIS_BADGE = b64encode((Path(__file__).parent / "assets" / "aris_badge.png").read_bytes()).decode("ascii")
_TRUEWORK_LOGO = b64encode((Path(__file__).parent / "assets" / "truework_logo.webp").read_bytes()).decode("ascii")

_SIDEBAR_NAV = '[data-testid="stSidebarNav"]'
_MANAGEMENT_RADIO = '.st-key-management_menu [role="radiogroup"]'
_ARIS_LINK = ':is([href*="ΑΡΗΣ_ΓΗΠΕΔΟ"], [href*="' + quote("ΑΡΗΣ_ΓΗΠΕΔΟ") + '" i])'
_TRUEWORK_LINK = ':is([href$="/TRUEWORK" i], [href="TRUEWORK" i])'

_NAV_ICONS = {
    "page": '<path d="M6 3.5h8l4 4v13H6zM14 3.5v4h4M9 12h6m-6 4h6"/>',
    "home": '<path d="m4 10 8-6 8 6M6 9v11h12V9m-8 11v-6h4v6"/>',
    "menu": '<path d="M5 7h14M5 12h14M5 17h14"/>',
    "gantt": '<path d="M4 4v16h16M8 8h7m-4 4h8m-5 4h4"/>',
    "management": '<path d="M5 7h14M5 12h14M5 17h14M9 5v4m6 1v4m-5 1v4"/>',
    "message": '<path d="M5 5h14v11H9l-4 4zM8 9h8m-8 4h5"/>',
    "mobile": '<rect x="7" y="3.5" width="10" height="17" rx="2"/><path d="M11 17h2"/>',
    "people": '<circle cx="9" cy="8" r="3"/><path d="M3 19v-1a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v1m2-14a3 3 0 0 1 0 6m4 8v-1a4 4 0 0 0-3-3.9"/>',
    "leave": '<rect x="4" y="6" width="16" height="14" rx="2"/><path d="M8 4v4m8-4v4M4 10h16m-11 5 2 2 4-4"/>',
    "hours": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "replacement": '<path d="M4 8h15m-4-4 4 4-4 4m5 4H5m4-4-4 4 4 4"/>',
    "bulk": '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 10h16M4 14.5h16M9 5v14"/>',
    "availability": '<circle cx="9" cy="7.5" r="3"/><path d="M3.5 19v-1.5a4 4 0 0 1 4-4h3a4 4 0 0 1 2.5.9m1.5 2.6 2 2 4-5"/>',
    "absence": '<path d="M5 6h14a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zm3-2v4m8-4v4M4 10h16m-8 3v2.5m0 2.2h.01"/>',
    "projects": '<path d="M4 7h6l2 2h8v9a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM4 11h16"/>',
    "leave_total": '<path d="M7 3.5h11.5v13M5.5 6.5h10v14h-10zM8.5 11h4m-4 3h4m-4 3h4"/>',
    "repeat": '<path d="M5 10V8a2 2 0 0 1 2-2h12m-3-3 3 3-3 3m3 5v2a2 2 0 0 1-2 2H5m3-3-3 3 3 3"/>',
    "periodic": '<path d="M13 20H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v3M8 4v4m8-4v4M4 10h16m-12 4h2"/><circle cx="17" cy="16.5" r="3.5"/><path d="M17 15v1.5l1 .7"/>',
    "review": '<path d="M9 5H6v15h12V5h-3M9 3.5h6v4H9zM8.5 14l2 2 4.5-4.5"/>',
    "history": '<path d="M4 11a8 8 0 1 1 1.7 6M4 6v5h5m3-3v4l3 2"/>',
}

_PAGE_ICONS = {
    "Gantt_Dashboard": "gantt",
    "Management": "management",
    "Viber_Export": "message",
    "Mobile_Gantt": "mobile",
    "Employee_Hours": "hours",
    "Smart_Replacement": "replacement",
    "Bulk_Gantt": "bulk",
    "Employee_Availability": "availability",
    "Sudden_Absence": "absence",
}
_MANAGEMENT_ICONS = {
    "Διαχείριση Έργων": "projects",
    "Προσωπικό": "people",
    "Άδειες": "leave",
    "Σύνολο Αδειών": "leave_total",
    "Επαναλαμβανόμενες Εργασίες": "repeat",
    "Περιοδικές Εργασίες": "periodic",
    "Ώρες Εργασιών": "hours",
    "Αξιολόγηση Προσωπικού": "review",
    "Καταγραφή Κινήσεων": "history",
}


def _sidebar_icon_styles(menu_options):
    selectors = {
        f"{_SIDEBAR_NAV} a, {_MANAGEMENT_RADIO} label": "page",
        f'{_SIDEBAR_NAV} [data-testid="stSidebarNavItems"] li:first-child a': "home",
        f'{_SIDEBAR_NAV} [data-testid="stSidebarNavViewButton"]': "menu",
    }
    for route, icon in _PAGE_ICONS.items():
        selectors[f'{_SIDEBAR_NAV} a:is([href$="/{route}"], [href="{route}"])'] = icon
    for index, option in enumerate(menu_options or ()):
        icon = _MANAGEMENT_ICONS.get(option, "page")
        selectors[f'{_MANAGEMENT_RADIO} label:has(input[value="{index}"])'] = icon

    rules = []
    for selector, icon in selectors.items():
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
            'fill="none" stroke="black" stroke-width="1.6" stroke-linecap="round" '
            f'stroke-linejoin="round">{_NAV_ICONS[icon]}</svg>'
        )
        rules.append(f'{selector} {{ --staff-nav-icon: url("data:image/svg+xml,{quote(svg, safe="")}"); }}')
    return "\n".join(rules)


def render_page_title_with_background(title, asset, *, key, position, badge=None):
    path = Path(__file__).parent / "assets" / asset
    photo = b64encode(path.read_bytes()).decode("ascii")
    main = f'[data-testid="stMain"]:has(.st-key-{key})'
    st.html(f"""
        <style>
        {main} {{
            isolation: isolate;
            --page-background-tint: 255 255 255;
        }}

        :root[data-staff-theme="dark"] {main} {{
            --page-background-tint: 15 23 42;
        }}

        {main}::before {{
            content: "";
            position: fixed;
            inset: -12px;
            z-index: -1;
            pointer-events: none;
            background-image:
                linear-gradient(105deg, rgb(var(--page-background-tint) / 0.90),
                                rgb(var(--page-background-tint) / 0.81) 55%,
                                rgb(var(--page-background-tint) / 0.70)),
                url("data:image/webp;base64,{photo}");
            background-position: center, {position};
            background-size: cover;
            background-repeat: no-repeat;
            filter: blur(6px);
        }}
        </style>
    """)
    with st.container(key=key):
        if badge is None:
            st.title(title)
        else:
            st.html(f"""
                <div class="page-heading-with-badge">
                    <img src="{escape(badge, quote=True)}" alt="" width="54" height="54">
                    <h1>{escape(title)}</h1>
                </div>
            """)


def render_aris_stadium_header():
    render_page_title_with_background(
        "ΑΡΗΣ ΓΗΠΕΔΟ", "aris-stadium-background.webp",
        key="aris_stadium_title", position="center 60%",
        badge=f"data:image/png;base64,{_ARIS_BADGE}",
    )
    main = '.stMain[data-testid="stMain"]:has(.st-key-aris_stadium_title)'
    st.html(f"""
        <style>
        {main} {{
            --page-background-tint: 255 249 225;
            --aris-soft: rgb(255 249 222 / 90%);
            --aris-line: #e4cb74;
            --aris-ink: #513900;
            --aris-gold: #facc15;
        }}
        :root[data-staff-theme="dark"] {main} {{
            --page-background-tint: 34 29 16;
            --aris-soft: rgb(54 45 21 / 91%);
            --aris-line: #786026;
            --aris-ink: #fde68a;
        }}
        {main} .page-heading-with-badge {{
            display:flex; align-items:center; gap:clamp(.65rem, 2vw, 1.15rem);
            padding:clamp(.85rem, 2vw, 1.35rem);
            border:1px solid #6f5622; border-inline-start:5px solid var(--aris-gold);
            border-radius:14px;
            background:linear-gradient(112deg, #1a1711 16%, #392d16 100%);
            box-shadow:0 6px 18px rgb(34 27 9 / 16%);
        }}
        {main} .page-heading-with-badge img {{
            flex:none; width:clamp(2.4rem, 6vw, 3.4rem); height:auto;
            object-fit:contain; filter:drop-shadow(0 1px 3px rgb(0 0 0 / 55%));
        }}
        {main} .page-heading-with-badge h1 {{
            margin:0; padding:0; min-width:0; color:#ffe37a;
            font-size:clamp(1.3rem, 3.5vw, 2.2rem); line-height:1.15;
        }}
        {main} [data-testid="stTab"] {{
            border-radius:8px 8px 0 0;
            padding-inline:.65rem;
        }}
        {main} [data-testid="stTab"]:hover {{
            background:var(--aris-soft);
            color:var(--aris-ink);
        }}
        {main} [data-testid="stTab"][aria-selected="true"],
        {main} [data-testid="stBaseButton-primary"] {{
            background:#facc15; border-color:#af810a; color:#241b06;
        }}
        {main} [data-testid="stBaseButton-primary"]:hover {{
            background:#fde047; border-color:#997009; color:#241b06;
        }}
        {main} :is([data-testid="stTab"], [data-testid="stBaseButton-primary"]):focus-visible {{
            outline:2px solid var(--aris-ink); outline-offset:-3px;
        }}
        {main} [data-baseweb="tab-highlight"] {{
            background-color:var(--aris-gold);
        }}
        {main} [data-testid="stMetric"] {{
            padding:.7rem .85rem;
            border:1px solid var(--aris-line); border-radius:11px;
            background:var(--aris-soft);
        }}
        {main} [data-testid="stMetricValue"] {{
            color:var(--aris-ink);
        }}
        </style>
    """)


def setup_shared_ui(show_menu=False, menu_options=None):
    import utils
    import background_saves
    from app_progress import progress_markup

    st.markdown("""
    <style>
    /* =========================================================
       STAFF.PRO sidebar HTML/CSS skin
       Αλλάζει μόνο εμφάνιση. Δεν αλλάζει καθόλου λειτουργικότητα.
       ========================================================= */

    :root[data-staff-theme="dark"] {
        --staff-surface: #1e293b;
        --staff-surface-muted: #162135;
        --staff-line: #334155;
        --staff-border: #475569;
        --staff-border-strong: #64748b;
        --staff-hover: #29384f;
        --staff-text: #cbd5e1;
        --staff-text-strong: #f8fafc;
        --staff-heading: #e2e8f0;
        --staff-nav-accent: #93c5fd;
        --staff-nav-current: #263d5e;
    }

    [data-testid="stSidebar"] {
        background: var(--staff-surface-muted, #f8fafc) !important;
        border-right: 1px solid var(--staff-line, #e2e8f0) !important;
        box-shadow: 8px 0 24px rgba(15, 23, 42, 0.08) !important;
    }

    [data-testid="stSidebar"] > div:first-child {
        padding-top: 1.1rem !important;
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }

    /* Streamlit multipage menu */
    [data-testid="stSidebarNav"] {
        padding-top: 0.3rem !important;
        padding-bottom: 0.8rem !important;
        border-bottom: 1px solid var(--staff-line, #e2e8f0) !important;
        margin-bottom: 1rem !important;
    }

    [data-testid="stSidebarNav"] ul {
        padding-left: 0 !important;
        gap: 0.25rem !important;
    }

    [data-testid="stSidebarNav"] li {
        margin: 0.15rem 0 !important;
    }

    [data-testid="stSidebarNav"] a {
        position: relative;
        border-radius: 9px !important;
        padding: 0.50rem 0.60rem !important;
        color: var(--staff-text, #334155) !important;
        font-weight: 600 !important;
        text-decoration: none !important;
        transition: background 0.15s ease, color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease !important;
    }

    [data-testid="stSidebarNav"] a:hover {
        background: var(--staff-hover, #e2e8f0) !important;
        color: var(--staff-text-strong, #0f172a) !important;
        transform: translateX(2px) !important;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08) !important;
    }

    [data-testid="stSidebarNav"] a[aria-current="page"] {
        background: var(--staff-nav-current, #e2edff) !important;
        color: var(--staff-text-strong, #0f172a) !important;
        font-weight: 800 !important;
    }

    [data-testid="stSidebarNav"] [data-testid="stSidebarNavViewButton"] {
        display: flex;
        align-items: center;
    }

    [data-testid="stSidebarNav"] a::before,
    [data-testid="stSidebarNav"] [data-testid="stSidebarNavViewButton"]::before,
    .st-key-management_menu [role="radiogroup"] label::before {
        content: "";
        width: 1.15rem;
        height: 1.15rem;
        flex: none;
        margin-inline-end: 0.55rem;
        background: currentColor;
        mask: var(--staff-nav-icon) center / contain no-repeat;
    }

    [data-testid="stSidebarNav"] a[aria-current="page"]::after,
    .st-key-management_menu [role="radiogroup"] label:has(input:checked)::after,
    [data-testid="stSidebar"]:has([data-testid="stSidebarNav"] a[aria-current="page"]__ARIS_LINK__)
        .st-key-sidebar_signatures a__ARIS_LINK__::after,
    [data-testid="stSidebar"]:has([data-testid="stSidebarNav"] a[aria-current="page"]__TRUEWORK_LINK__)
        .st-key-sidebar_signatures a__TRUEWORK_LINK__::after {
        content: "";
        position: absolute;
        inset-block: 0.4rem;
        inset-inline-start: 0;
        width: 3px;
        border-radius: 3px;
        background: var(--staff-nav-accent, #2765c2);
        box-shadow: 0 0 7px var(--staff-nav-accent, #2765c2);
        pointer-events: none;
    }

    [data-testid="stSidebar"]:has(.st-key-management_menu)
        [data-testid="stSidebarNav"] a:is([href$="/Management"], [href="Management"])::after {
        content: none;
    }

    /* Keep the native links as a fallback until the two branded links render. */
    [data-testid="stSidebar"]:has(.st-key-sidebar_signatures)
        [data-testid="stSidebarNav"] li:has(a__ARIS_LINK__, a__TRUEWORK_LINK__) {
        display: none;
    }

    .st-key-sidebar_signatures {
        border-block-start: 1px solid var(--staff-line, #e2e8f0);
        padding-block-start: 0.7rem;
    }

    .st-key-sidebar_signatures a {
        position: relative;
        gap: 0.6rem;
        min-height: 2.65rem;
        padding: 0.4rem 0.7rem;
        border: 1px solid var(--signature-border);
        border-radius: 9px;
        background: var(--signature-bg);
        color: var(--staff-text);
    }

    .st-key-sidebar_signatures a:is(:hover, :focus-visible) {
        background: var(--signature-bg);
        border-color: var(--staff-nav-accent);
    }

    .st-key-sidebar_signatures a:focus-visible,
    .st-key-management_menu [role="radiogroup"] label:has(input:focus-visible) {
        outline: 2px solid var(--staff-nav-accent, #2765c2);
        outline-offset: 1px;
    }

    .st-key-sidebar_signatures a p {
        color: var(--staff-text);
        font-weight: 750;
        letter-spacing: 0.025em;
    }

    .st-key-sidebar_signatures a__ARIS_LINK__ {
        --staff-text: #ffe083;
        --staff-nav-accent: #ffda59;
        --signature-bg: #292419;
        --signature-border: #6a5428;
    }

    .st-key-sidebar_signatures a__TRUEWORK_LINK__ {
        --staff-text: #ffffff;
        --staff-nav-accent: #a4b1ff;
        --signature-bg: #020333;
        --signature-border: #4a5097;
    }

    .st-key-sidebar_signatures a::before {
        content: "";
        width: 1.45rem;
        height: 1.45rem;
        flex: none;
    }

    .st-key-sidebar_signatures a__ARIS_LINK__::before {
        background: url("data:image/png;base64,__ARIS_BADGE_PNG__") center / contain no-repeat;
    }

    .st-key-sidebar_signatures a__TRUEWORK_LINK__::before {
        width: min(9.6rem, 100%);
        height: 1.65rem;
        background: url("data:image/webp;base64,__TRUEWORK_LOGO_WEBP__") center / 116% auto no-repeat;
    }

    .st-key-sidebar_signatures a__TRUEWORK_LINK__ p {
        /* The wordmark already renders the name. Keep the link label for screen readers. */
        position: absolute;
        width: 1px;
        height: 1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
    }

    .st-key-management_menu [role="radiogroup"] {
        gap: 0.35rem !important;
        display: flex !important;
        flex-direction: column !important;
        align-items: stretch !important;
    }

    .st-key-management_menu [role="radiogroup"] label {
        position: relative;
        display: flex;
        align-items: center;
        width: 100%;
        background: var(--staff-surface, #ffffff) !important;
        border: 1px solid var(--staff-border, #cbd5e1) !important;
        border-radius: 9px !important;
        padding: 0.55rem 0.65rem !important;
        margin: 0.05rem 0 !important;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        transition: background 0.15s ease, border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease !important;
        cursor: pointer !important;
    }

    .st-key-management_menu [role="radiogroup"] label:hover {
        background: var(--staff-hover, #f1f5f9) !important;
        border-color: var(--staff-border-strong, #94a3b8) !important;
        transform: translateX(2px) !important;
        box-shadow: 0 4px 10px rgba(15, 23, 42, 0.10) !important;
    }

    .st-key-management_menu [role="radiogroup"] label:has(input:checked) {
        background: var(--staff-nav-current, #e2edff) !important;
        border-color: var(--staff-border-strong, #94a3b8) !important;
    }

    .st-key-management_menu [role="radiogroup"] label:has(input:checked) p {
        color: var(--staff-text-strong, #0f172a) !important;
        font-weight: 800 !important;
    }

    /* The radio marker is a separate element in Base Web and React Aria. */
    .st-key-management_menu [role="radiogroup"] label:not([data-testid="stRadioOption"]) > div:first-child,
    .st-key-management_menu [role="radiogroup"] label[data-testid="stRadioOption"] > div:first-of-type > div:first-child {
        display: none;
    }

    __SIDEBAR_ICONS__

    /* Sidebar titles / text */
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3 {
        color: var(--staff-heading, #1e293b) !important;
        letter-spacing: 0.02em !important;
    }

    [data-testid="stSidebar"] hr {
        margin: 1rem 0 !important;
        border-color: var(--staff-line, #e2e8f0) !important;
    }

    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] label {
        color: var(--staff-text, #334155);
    }

    /* Streamlit buttons μέσα στη sidebar: Undo / Redo / Refresh / Logout */
    [data-testid="stSidebar"] .stButton > button {
        width: 100% !important;
        border-radius: 9px !important;
        border: 1px solid var(--staff-border, #cbd5e1) !important;
        background: var(--staff-surface, #ffffff) !important;
        color: var(--staff-text, #334155) !important;
        font-weight: 700 !important;
        min-height: 2.35rem !important;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06) !important;
        transition: background 0.15s ease, border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease !important;
    }

    [data-testid="stSidebar"] .stButton > button:hover:not(:disabled) {
        background: var(--staff-hover, #f1f5f9) !important;
        border-color: var(--staff-border-strong, #94a3b8) !important;
        transform: translateY(-1px) !important;
        box-shadow: 0 4px 10px rgba(15, 23, 42, 0.10) !important;
    }

    [data-testid="stSidebar"] .stButton > button:disabled {
        opacity: 0.45 !important;
        background: var(--staff-surface-muted, #f8fafc) !important;
        color: var(--staff-border-strong, #94a3b8) !important;
        box-shadow: none !important;
    }

    [data-testid="stSidebar"] [data-testid="stAlert"] {
        border-radius: 10px !important;
        border: 1px solid rgba(148, 163, 184, 0.35) !important;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.06) !important;
    }

    .stPlotlyChart {
        border: 1px solid #cbd5e1;
        border-radius: 8px;
    }

    .leave-conflict-box {
        padding: 12px;
        border-radius: 8px;
        background-color: #fee2e2;
        border: 1px solid #ef4444;
        margin-bottom: 8px;
        color: #b91c1c;
        font-weight: 500;
    }

    .hidden-btn-container {
        display: none !important;
    }
    </style>
    """.replace("__ARIS_BADGE_PNG__", _ARIS_BADGE)
        .replace("__TRUEWORK_LOGO_WEBP__", _TRUEWORK_LOGO)
        .replace("__ARIS_LINK__", _ARIS_LINK)
        .replace("__TRUEWORK_LINK__", _TRUEWORK_LINK)
        .replace("__SIDEBAR_ICONS__", _sidebar_icon_styles(menu_options if show_menu else None)),
        unsafe_allow_html=True,
    )
    
    components.html("""
    <script>
    const doc = window.parent.document;
    
    // 1. Ψηφιακό Ρολόι
    let clockDiv = doc.getElementById("staff_pro_clock");
    if (!clockDiv) {
        clockDiv = doc.createElement("div");
        clockDiv.id = "staff_pro_clock";
        doc.body.appendChild(clockDiv);
        clockDiv.style.cssText = "position: fixed; top: 12px; right: 300px; font-size: 18px; font-weight: bold; color: var(--staff-heading, #1e293b); z-index: 999999; background: var(--staff-surface, #ffffff); padding: 6px 14px; border-radius: 8px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1), 0 2px 4px -1px rgba(0,0,0,0.06); border: 1px solid var(--staff-border, #cbd5e1); font-family: 'Courier New', Courier, monospace; letter-spacing: 2px;";
    }
    const app = doc.querySelector('[data-testid="stApp"]');
    function updateClock() {
        // Streamlit updates the app's color scheme when the theme setting changes.
        if (app) {
            const scheme = doc.defaultView.getComputedStyle(app).colorScheme;
            if (doc.documentElement.dataset.staffTheme !== scheme) {
                doc.documentElement.dataset.staffTheme = scheme;
            }
        }
        const now = new Date();
        const dateOptions = { day: 'numeric', month: 'long', year: 'numeric' };
        clockDiv.innerHTML = now.toLocaleDateString('el-GR', dateOptions) + " | " + now.toLocaleTimeString('el-GR', {hour12: false});
    }
    updateClock();
    setInterval(updateClock, 1000);

    </script>
    """ + progress_markup(), height=0, width=0)

    background_saves.render_progress(st)

    st.sidebar.title("STAFF.PRO")
    st.sidebar.write("---")
    
    selected_menu = None
    if show_menu and menu_options:
        if st.session_state.get('management_menu') not in menu_options:
            st.session_state.management_menu = menu_options[0]
        selected_menu = st.sidebar.radio("Μενού Επιλογών", menu_options, key="management_menu")
    
    with st.sidebar.container(key="sidebar_signatures"):
        st.page_link("pages/11_ΑΡΗΣ_ΓΗΠΕΔΟ.py", label="ΑΡΗΣ ΓΗΠΕΔΟ")
        st.page_link("pages/12_TRUEWORK.py", label="TRUEWORK")

    col_u, col_r = st.sidebar.columns(2)
    with col_u:
        if st.button("⏪ Undo", disabled=len(st.session_state.get('undo_stack', [])) == 0, use_container_width=True):
            utils.perform_undo()
            st.rerun()
    with col_r:
        if st.button("⏩ Redo", disabled=len(st.session_state.get('redo_stack', [])) == 0, use_container_width=True):
            utils.perform_redo()
            st.rerun()
            
    st.sidebar.write("---")
    st.sidebar.subheader("Κατάσταση Συστήματος")
    if utils.supabase:
        st.sidebar.success("☁️ Cloud Sync (Incremental)")
        
        if st.sidebar.button("🔄 Άμεση Ανανέωση", use_container_width=True):
            # Low-egress refresh με ασφαλές lookback.
            # Δεν κατεβάζουμε όλη τη βάση. Γυρίζουμε προσωρινά το last_sync_time
            # 24 ώρες πίσω, ώστε να πιάνονται σίγουρα οι πρόσφατες αλλαγές
            # μεταξύ χρηστών ακόμη κι αν το session είχε μπερδεμένο timestamp.
            try:
                import database
                st.session_state.last_sync_time = (datetime.utcnow() - timedelta(hours=24)).isoformat() + "Z"
                database.sync_data_incremental()
                utils.mark_data_changed()
                try:
                    st.cache_data.clear()
                except Exception:
                    pass
            except Exception as e:
                st.warning(f"Δεν ολοκληρώθηκε η ανανέωση: {e}")
            st.rerun()
    else:
        st.sidebar.error("🔌 Εκτός Σύνδεσης (Τοπικά)")
        
    if not utils.SUPABASE_INSTALLED:
        st.sidebar.caption("⚠️ **Πρόβλημα:** Λείπει η βιβλιοθήκη 'supabase'. Κάνε Reboot την εφαρμογή.")
    elif not utils.HAS_SECRETS:
        st.sidebar.caption("⚠️ **Πρόβλημα:** Δεν βρέθηκαν τα Secrets (SUPABASE_URL ή SUPABASE_KEY).")

    st.sidebar.write("---")
    st.sidebar.markdown(f"👤 Συνδεδεμένος ως: **{st.session_state.get('current_user', 'Άγνωστος')}**")
    if st.sidebar.button("🚪 Αποσύνδεση", use_container_width=True):
        # Καθαρό logout: δεν αφήνουμε cached δεδομένα/χρόνους sync
        # να περάσουν στον επόμενο χρήστη στο ίδιο browser/session.
        for key in [
            "last_sync_time",
            "full_sync_done_for_user",
            "employees",
            "projects",
            "assignments",
            "leaves",
            "recurring_patterns",
            "evaluations",
            "emp_map",
            "proj_map",
            "assignments_by_date",
            "leaves_by_emp",
            "data_dirty",
            background_saves.JOBS_KEY,
            background_saves.TARGET_KEY,
            background_saves.DETAIL_KEY,
            "gantt_placement_receipt",
        ]:
            st.session_state.pop(key, None)

        st.session_state.authenticated = False
        st.session_state.current_user = None
        st.switch_page("streamlit_app.py")

    today_date = date.today()
    orphan_count = 0
    orphan_details = []
    for i in range(8):
        check_d = today_date + timedelta(days=i)
        day_assigns = st.session_state.get('assignments_by_date', {}).get(check_d, [])
        for a in day_assigns:
            if not a.get('employeeId') and not a.get('is_cancelled', False):
                orphan_count += 1
                proj = utils.get_project_info(a['projectId'])
                proj_name = proj.get('name', "Άγνωστο Έργο") if proj else "Άγνωστο Έργο"
                orphan_details.append(f"🔴 **{check_d.strftime('%d/%m/%Y')}** | Ώρες: {str(a.get('startTime', ''))[:5]}-{str(a.get('endTime', ''))[:5]} | Έργο: **{proj_name}**")
    
    if orphan_count > 0:
        st.error(f"⚠️ **Προσοχή: {orphan_count} βάρδια/ες τις επόμενες 7 ημέρες έμειναν ορφανές (χωρίς προσωπικό)!**")
        with st.expander("🔍 Δείτε αναλυτικά τις ορφανές βάρδιες"):
            for detail in orphan_details:
                st.markdown(detail)
        st.write("---")

    return selected_menu

