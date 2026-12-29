"""Presentation-only links for existing recurring series."""

import re
import unicodedata

import placement_details


FIELD = "common_project_link"
SHIFTS = ("Πρωινή", "Μεσημεριανή", "Βραδινή")
DASHES = str.maketrans("‐‑‒–—―−", "-------")
SHIFT_WORDS = (
    "πρωι", "πρωινο", "πρωινη", "πρωινος", "μεσημερι", "μεσημεριανο", "μεσημεριανη",
    "βραδυ", "βραδινο", "βραδινη", "βραδυνο",
)
SHIFT_SUFFIX = re.compile(rf"(?:\s+|-)(?:{'|'.join(SHIFT_WORDS)})(?:[ -]+\d+)?$")


def _name(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(char for char in value if unicodedata.category(char) != "Cf").split())


def _name_key(value):
    folded = "".join(char for char in unicodedata.normalize("NFKD", _name(value).casefold())
                     if not unicodedata.combining(char))
    return re.sub(r"\s*-\s*", "-", folded.translate(DASHES))


def site_key(address, project_id):
    normalized = " ".join(_name_key(address).replace(",", " ").split())
    return ("address", normalized) if normalized else ("project", project_id)


def series_link(pattern):
    link = pattern.get(FIELD)
    if (isinstance(link, dict) and _name(link.get("name")) and link.get("shift") in SHIFTS
            and isinstance(link.get("source_project_id"), str) and link["source_project_id"]):
        return link
    return None


def index_links(patterns):
    """Keep a series link on its original and current project after a reassignment."""
    links = {}
    names = {}
    for pattern in patterns or ():
        if isinstance(pattern, dict) and (link := series_link(pattern)) and pattern.get("id"):
            name = _name(link["name"])
            name = names.setdefault(_name_key(name), name)
            for project_id in (link["source_project_id"], pattern.get("projectId")):
                if project_id:
                    links[pattern["id"], project_id] = (name, link["shift"])
    return links


def common_project_names(projects, patterns):
    links = index_links(patterns)
    names = {_name_key(name): name for name, _ in links.values()}
    sources = {link["source_project_id"] for pattern in patterns or ()
               if isinstance(pattern, dict) and (link := series_link(pattern))}
    project_names = {}
    for project in projects:
        if isinstance(project, dict) and (name := _name(project.get("name"))):
            if project.get("id") not in sources:
                project_names.setdefault(_name_key(name), name)
    available = names.keys() | project_names.keys()
    for key, name in project_names.items():
        suffix = SHIFT_SUFFIX.search(key)
        if not suffix or key[:suffix.start()].rstrip(" -") not in available:
            names.setdefault(key, name)
    return sorted(names.values(), key=str.casefold)


def save_link(client, pattern, link):
    """Update just the link, guarded by the version of the series shown in the editor."""
    if client is None:
        raise ValueError("Απαιτείται σύνδεση στη βάση για την αποθήκευση της σύνδεσης.")
    try:
        request = (client.table("recurring_patterns").update({FIELD: link})
                   .eq("id", pattern["id"]).eq("projectId", pattern["projectId"]))
        stamp = pattern.get("updated_at")
        request = request.eq("updated_at", stamp) if stamp else request.is_("updated_at", "null")
        saved = request.execute().data
    except Exception as exc:
        raise ValueError("Η αποθήκευση της σύνδεσης δεν επιβεβαιώθηκε. Ανανέωσε τη λίστα και έλεγξε τη σειρά.") from exc
    if (not isinstance(saved, list) or len(saved) != 1 or not isinstance(saved[0], dict)
            or saved[0].get("id") != pattern["id"] or saved[0].get(FIELD) != link):
        raise ValueError("Η σειρά άλλαξε στο μεταξύ. Ανανέωσε τη λίστα και άνοιξέ την ξανά.")
    return saved[0]


def render(pattern, revision):
    import streamlit as st
    import utils

    state = st.session_state
    current = series_link(pattern)
    names = common_project_names(state.projects, state.recurring_patterns)
    selected_name = _name(current["name"]) if current else ""
    index = next((i for i, name in enumerate(names) if _name_key(name) == _name_key(selected_name)), None)
    prefix = f"common_project_{pattern['id']}_{revision}"

    notice = state.pop(f"{prefix}_notice", None)
    if notice:
        st.success(notice)
    with st.expander("Σύνδεση με κοινό έργο"):
        _, details = placement_details.split_notes(pattern.get("notes"))
        address = details["address"]
        if address:
            st.text(f"Διεύθυνση εγκατάστασης · {address}")
        st.caption("Οι βάρδιες του κοινού έργου συγκρίνονται ανά διεύθυνση. "
                   "Για σειρές της ίδιας εγκατάστασης, χρησιμοποίησε την ίδια διεύθυνση στο πεδίο παρακάτω. "
                   "Με κενή διεύθυνση, η σύγκριση περιορίζεται στην ίδια καρτέλα έργου.")
        with st.form(f"{prefix}_{pattern.get('updated_at')}", enter_to_submit=False):
            name = st.selectbox(
                "Κοινό έργο", names, index=index, accept_new_options=True,
                placeholder="Επίλεξε ή γράψε ένα κοινό όνομα",
            )
            shift = st.selectbox("Βάρδια", SHIFTS, index=SHIFTS.index(current["shift"]) if current else None)
            save = st.form_submit_button("Αποθήκευση σύνδεσης", type="primary")
            unlink = st.form_submit_button("Αφαίρεση σύνδεσης", disabled=current is None)
        if not (save or unlink):
            return
        if unlink:
            link = None
        else:
            name = _name(name)
            if not name or shift not in SHIFTS:
                st.error("Επίλεξε κοινό έργο και βάρδια.")
                return
            name = next((option for option in names if _name_key(option) == _name_key(name)), name)
            link = {"name": name, "shift": shift, "source_project_id": pattern["projectId"]}
            if link == current:
                st.info("Η σύνδεση είναι ήδη αποθηκευμένη.")
                return
        try:
            saved = save_link(utils.supabase, pattern, link)
        except ValueError as exc:
            st.error(str(exc))
            return
        pattern[FIELD] = saved.get(FIELD)
        pattern["updated_at"] = saved.get("updated_at")
        utils.mark_data_changed()
        utils.touch_app_sync_state()
        utils.log_activity("ΣΥΝΔΕΣΗ ΣΕΙΡΑΣ", "recurring_patterns",
                           f"{utils.get_project_name(pattern['projectId'])} · {name} · {shift}"
                           if link else f"{utils.get_project_name(pattern['projectId'])} · Αφαίρεση σύνδεσης")
        state[f"{prefix}_notice"] = "Η σύνδεση αποθηκεύτηκε." if link else "Η σύνδεση αφαιρέθηκε."
        st.rerun()
