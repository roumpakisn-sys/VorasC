"""Company selection for blue glass-cleaning placements."""
from base64 import b64encode
from functools import lru_cache
from pathlib import Path
import re

import config


COMPANIES = {
    "truework": "TRUEWORK",
    "next_step": "The Next Step",
    "globe_williams": "Globe Williams",
    "manifest": "Manifest",
}
FROM_PERIODIC_TASK = "from_periodic_task"
_TAG = re.compile(r"\[Εταιρεία υαλοπινάκων:\s*(" + "|".join(COMPANIES) + r")\]")


def for_blue(company, color):
    blue = config.BLUE_STACK_HEX.lstrip("#").casefold()
    if company in COMPANIES and str(color or "").strip().lstrip("#").casefold() == blue:
        return company
    return ""


def for_placement(company, color, task_id, patterns):
    if company == FROM_PERIODIC_TASK:
        from periodic_visits import get_targets

        task = next((task for task in get_targets(patterns) if task["id"] == task_id), {})
        company = task.get("placement_defaults", {}).get("company")
    return for_blue(company, color)


def split_notes(notes):
    text = notes or ""
    matches = _TAG.findall(text)
    return (_TAG.sub("", text).strip(), matches[-1]) if matches else (text, "")


def combine_notes(notes, company):
    clean, _ = split_notes(notes)
    if company in COMPANIES:
        return f"{clean.rstrip()} [Εταιρεία υαλοπινάκων: {company}]".strip()
    return clean


def inputs(*, key, default="", allow_periodic_default=False):
    import streamlit as st

    labels = {"": "Χωρίς εταιρεία", **COMPANIES}
    if allow_periodic_default:
        labels[FROM_PERIODIC_TASK] = "Από την περιοδική εργασία"
    options = list(labels)
    return st.selectbox(
        "Εταιρεία υαλοπινάκων", options,
        index=options.index(default) if default in labels else 0,
        format_func=labels.__getitem__,
        key=key, help="Η επιλογή αποθηκεύεται στις μπλε μπάρες.",
    )


@lru_cache(maxsize=len(COMPANIES))
def logo_url(company):
    if company not in COMPANIES:
        return ""
    logo = Path(__file__).with_name("assets") / f"{company}_logo.webp"
    return "data:image/webp;base64," + b64encode(logo.read_bytes()).decode("ascii")
