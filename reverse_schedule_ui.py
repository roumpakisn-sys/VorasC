"""On-demand Management view. Only the existing Gantt form can save a draft."""
from datetime import time, timedelta
from html import escape
from uuid import uuid4

import streamlit as st

from availability_rules import mins
from reverse_schedule import Search, clock, draft, find_slots, snapshot

DAYS = ("Δευ", "Τρί", "Τετ", "Πέμ", "Παρ", "Σάβ", "Κυρ")


def day_text(day):
    return f"{DAYS[day.weekday()]} {day:%d/%m}"


def timeline(slot, chosen):
    """Render only the selected crew. No external scripts or employee data in CSS."""
    left = max(0, slot.start // 60 - 2)
    right = min(24, (slot.end + 59) // 60 + 2)
    width = (right - left) * 60

    def bar(a, b, css):
        x, y = max(a, left * 60), min(b, right * 60)
        if x >= y:
            return ""
        label = f"{clock(a)}–{clock(b)}"
        style = f"left:{100*(x-left*60)/width:.3f}%;width:{100*(y-x)/width:.3f}%"
        return f'<span class="{css}" style="{style}" title="{label}">{label}</span>'

    ticks = "".join(f"<b>{h:02d}:00</b>" for h in range(left, right))
    rows = [f'<div class="rf-line"><strong>Ομάδα</strong><div class="rf-axis">{ticks}</div></div>']
    for p in slot.people:
        if p.id in chosen:
            busy = "".join(bar(a, b, "rf-busy") for a, b in p.busy)
            rows.append(f'<div class="rf-line"><strong>{escape(p.name)}</strong>'
                        f'<div class="rf-track">{busy}{bar(slot.start, slot.end, "rf-new")}</div></div>')
    return """<style>
    .rf-chart{overflow:auto;max-height:380px;color:#213451;background:white;border:1px solid #dfe4f2;border-radius:12px}
    .rf-line{display:grid;grid-template-columns:175px 1fr;border-bottom:1px solid #edf0f7;align-items:center}
    .rf-line strong{padding:10px 12px;font-size:13px;overflow-wrap:anywhere;position:sticky;left:0;background:white;z-index:1}
    .rf-line:first-child,.rf-line:first-child strong{background:#f4f6fb;color:#586985;position:sticky;top:0;z-index:2}
    .rf-axis{display:flex;font-size:11px}.rf-axis b{flex:1;padding-left:4px}
    .rf-track{position:relative;height:42px;background:linear-gradient(to right,#e9edf6 1px,transparent 1px);
      background-size:var(--rf-step) 100%}
    .rf-track span{position:absolute;top:6px;line-height:28px;border-radius:7px;box-sizing:border-box;
      font-size:12px;font-weight:650;text-align:center;white-space:nowrap;overflow:hidden}
    .rf-busy{background:#dbe3ee;color:#435470}
    .rf-new{border:1px dashed #5847d1;color:#4132ac;background:#ebe9ff}
    </style>""" + (f'<div class="rf-chart"><div style="min-width:{175+58*(right-left)}px;'
                    f'--rf-step:{6000/width:.3f}%">{"".join(rows)}</div></div>')


def _criteria(projects, today):
    with st.container(border=True):
        a, b = st.columns([2, 1])
        project = a.selectbox("Έργο", list(projects), format_func=projects.get, key="rf_project")
        first = b.date_input("Έναρξη επταημέρου", value=today, format="DD/MM/YYYY", key="rf_first")
        if not first:
            return None
        week = [first + timedelta(days=i) for i in range(7)]
        days = st.multiselect("Ημέρες αναζήτησης", week, default=[d for d in week if d.weekday() < 5],
                              format_func=day_text, key=f"rf_days_{first}")
        a, b, c, d = st.columns(4)
        count = a.number_input("Άτομα", 1, 5000, 3, key="rf_count")
        duration = b.number_input("Διάρκεια (ώρες)", 0.25, 23.75, 4.0, 0.25, key="rf_duration")
        start = c.time_input("Από", time(8), step=900, key="rf_start")
        end = d.time_input("Έως", time(18), step=900, key="rf_end")
        a, b = st.columns(2)
        gap = a.number_input("Κενό μετακίνησης (λεπτά)", 0, 240, 30, 5, key="rf_gap",
                             help="Σταθερός χρόνος ανάμεσα σε βάρδιες. Δεν υπολογίζονται διαδρομές.")
        limit = b.number_input("Μέγιστες ώρες ανά ημέρα", 0.25, 24.0, 8.0, 0.25, key="rf_limit")
        if start is None or end is None:
            st.warning("Συμπλήρωσε το ωράριο.")
            return None
        try:
            return Search(project, tuple(sorted(days)), count, round(duration * 60),
                          mins(start), mins(end), gap, round(limit * 60))
        except ValueError as exc:
            st.warning(str(exc))
            return None


def render(client, today):
    state = st.session_state
    owner = state.get("current_user")
    if not state.get("authenticated") or not owner or owner == "TAN":
        return
    st.title("Αντίστροφος Προγραμματισμός")
    st.caption("Βρες κοινό ωράριο για όλη την ομάδα. Η αναζήτηση και η προεπισκόπηση δεν αλλάζουν το πρόγραμμα.")
    projects = {p["id"]: p["name"] for p in state.projects}
    ids = [e["id"] for e in state.employees if e.get("status", "Ενεργός") == "Ενεργός"]
    if not projects or not ids:
        st.info("Χρειάζεται τουλάχιστον ένα έργο και ένας ενεργός εργαζόμενος.")
        return
    query = _criteria(projects, today)
    if state.get("rf_search") != (owner, query):
        state.pop("rf_result", None)
    if not query:
        return
    if st.button("Εύρεση διαθεσιμότητας", icon=":material/search:", type="primary", key="rf_search_btn"):
        state.pop("rf_result", None)
        with st.spinner("Έλεγχος βαρδιών και διαθεσιμότητας…"):
            try:
                options = find_slots(query, *snapshot(client, query, ids))
            except Exception:
                st.error("Δεν διαβάστηκε πλήρες πρόγραμμα. Έλεγξε τη σύνδεση και δοκίμασε ξανά.")
                return
        state.rf_search = (owner, query)
        state.rf_result = (uuid4().hex, [s for s in options if len(s.people) >= query.count],
                           options[0] if options else None)
    if "rf_result" not in state:
        return
    key, matches, best = state.rf_result
    if not matches:
        st.warning("Δεν βρέθηκε κοινό ωράριο για όλη την ομάδα.")
        if best and best.people:
            st.info(f"Καλύτερη κάλυψη · {day_text(best.day)}, {best.hours} · "
                    f"{len(best.people)} από {query.count} άτομα. Δοκίμασε μεγαλύτερο εύρος ωρών.")
        else:
            st.info("Δοκίμασε άλλες ημέρες ή μικρότερη διάρκεια.")
        return

    days = list(dict.fromkeys(s.day for s in matches))
    st.subheader(f"{len(matches)} διαθέσιμα ωράρια")
    st.caption("Πρώτα τα ωράρια με περισσότερους διαθέσιμους. Η ομάδα προτείνεται με βάση τον ημερήσιο φόρτο και τις προτιμήσεις.")
    a, b = st.columns(2)
    day = a.selectbox("Ημέρα", days, format_func=day_text, key=f"rf_day_{key}")
    daily = [s for s in matches if s.day == day]
    idx = b.selectbox("Κοινό ωράριο", range(len(daily)),
                      format_func=lambda i: f"{daily[i].hours} · {len(daily[i].people)} διαθέσιμοι",
                      key=f"rf_time_{key}_{day}")
    slot = daily[idx]
    names = {p.id: f"{p.name} · {p.minutes/60:g} ώρες ήδη" for p in slot.people}
    chosen = st.multiselect("Εργαζόμενοι", list(names), default=list(names)[:query.count],
                            format_func=names.get, key=f"rf_team_{key}_{day}_{idx}")
    st.markdown(f"**{day_text(day)} · {slot.hours}**　 {len(chosen)} / {query.count} άτομα")
    if chosen:
        st.html(timeline(slot, chosen))
        st.caption("Μωβ με διακεκομμένο περίγραμμα · πρόταση　 |　 Γκρι · υπάρχουσα βάρδια")
    if len(chosen) != query.count:
        st.info(f"Επίλεξε ακριβώς {query.count} άτομα για μεταφορά.")
        return
    if state.get("qa_form_prefill") and not st.checkbox("Αντικατάσταση του προηγούμενου προσχεδίου στη Νέα Τοποθέτηση",
                                                       key=f"rf_replace_{key}"):
        return
    st.caption("Η μεταφορά συμπληρώνει τη φόρμα του Gantt. Θα χρειαστεί να πατήσεις «Καταχώρηση» εκεί.")
    if st.button("Μεταφορά στη Νέα Τοποθέτηση", icon=":material/arrow_forward:", type="primary", key="rf_send"):
        try:
            recent = find_slots(query, *snapshot(client, query, chosen))
            current = next(s for s in recent if s.day == day and s.start == slot.start)
            payload = draft(query, current, chosen, owner)
        except Exception:
            state.pop("rf_result", None)
            st.error("Δεν επιβεβαιώθηκε το ωράριο για όλη την ομάδα. Κάνε νέα αναζήτηση.")
            return
        state.reverse_placement = payload
        state.pop("rf_result", None)
        st.switch_page("pages/1_Gantt_Dashboard.py")
