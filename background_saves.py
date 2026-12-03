from dataclasses import dataclass, field
from html import escape
from threading import Lock
from time import monotonic
from uuid import uuid4


JOBS_KEY = "background_save_jobs"
TARGET_KEY = "background_save_target"
DETAIL_KEY = "background_save_detail"
MANAGEMENT_PAGE = "pages/2_Management.py"
RECURRING_MENU = "Επαναλαμβανόμενες Εργασίες"


@dataclass(frozen=True)
class SaveProgress:
    saved: int
    unconfirmed: tuple
    finished_at: float | None


@dataclass
class BackgroundSave:
    title: str
    recurring_id: str
    total: int
    id: str = field(default_factory=lambda: str(uuid4()))
    _saved: int = field(default=0, init=False)
    _unconfirmed: list = field(default_factory=list, init=False)
    _finished_at: float | None = field(default=None, init=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def record(self, *, saved=0, unconfirmed=()):
        with self._lock:
            self._saved += saved
            self._unconfirmed.extend(unconfirmed)

    def finish(self):
        with self._lock:
            self._finished_at = monotonic()

    def snapshot(self):
        with self._lock:
            return SaveProgress(self._saved, tuple(self._unconfirmed), self._finished_at)


def visible_jobs(jobs, *, now):
    visible = []
    for job_id, job in list(jobs.items()):
        status = job.snapshot()
        if status.finished_at is not None and not status.unconfirmed and now - status.finished_at >= 8:
            del jobs[job_id]
        else:
            visible.append((job, status))
    return visible


def progress_html(job, status):
    if status.finished_at is None:
        label, tone = "Αποθήκευση βαρδιών", "running"
    elif status.unconfirmed:
        label = "Μερική αποθήκευση" if status.saved else "Αποτυχία αποθήκευσης"
        tone = "failed"
    else:
        label, tone = "Ολοκληρώθηκε", "done"

    counts = f"{status.saved}/{job.total} βάρδιες αποθηκεύτηκαν"
    if status.unconfirmed:
        counts += f" · {len(status.unconfirmed)} χωρίς επιβεβαίωση"

    value = f' value="{status.saved}"' if status.saved or tone != "running" else ""
    return f"""
    <section class="staff-save-progress staff-save-{tone}" aria-label="{label}">
        <div class="staff-save-title">{label}</div>
        <div class="staff-save-project">{escape(job.title)}</div>
        <progress max="{job.total}"{value} aria-label="Αποθηκευμένες βάρδιες"></progress>
        <div class="staff-save-count" role="status">{counts}</div>
    </section>
    """


_PROGRESS_CSS = """
<style>
.st-key-background_save_panel {
    position: fixed !important;
    top: 3.65rem;
    right: max(0.75rem, env(safe-area-inset-right));
    z-index: 999990;
    width: min(21rem, calc(100vw - 1.5rem)) !important;
    max-height: min(55vh, 23rem);
    overflow: auto;
    gap: 0.45rem;
    padding: 0.75rem 0.9rem;
    border: 1px solid var(--staff-line, #e2e8f0);
    border-radius: 0.8rem;
    background: var(--staff-surface, #fff);
    color: var(--staff-heading, #1e293b);
    box-shadow: 0 8px 26px rgb(15 23 42 / 14%);
}
.staff-save-progress {
    --progress-color: #2563eb;
    display: grid;
    gap: 0.2rem;
    text-align: left;
}
.staff-save-done { --progress-color: #16a34a; }
.staff-save-failed { --progress-color: #dc2626; }
.staff-save-title { font-weight: 750; font-size: 0.86rem; }
.staff-save-project { font-size: 0.8rem; overflow-wrap: anywhere; }
.staff-save-count { font-size: 0.75rem; color: var(--staff-text, #475569); }
.staff-save-progress progress {
    width: 100%;
    height: 0.55rem;
    margin: 0.14rem 0;
    appearance: none;
    overflow: hidden;
    border: none;
    border-radius: 999px;
    background: var(--staff-line, #e2e8f0);
    accent-color: var(--progress-color);
}
.staff-save-progress progress::-webkit-progress-bar {
    background: var(--staff-line, #e2e8f0);
    border-radius: 999px;
}
.staff-save-progress progress::-webkit-progress-value {
    background: var(--progress-color);
    border-radius: 999px;
}
.staff-save-progress progress::-moz-progress-bar {
    background: var(--progress-color);
    border-radius: 999px;
}
.staff-save-running progress:indeterminate {
    background: repeating-linear-gradient(
        105deg, var(--staff-line, #e2e8f0) 0 0.6rem, #60a5fa 0.6rem 1.15rem
    );
}
.staff-save-running progress:indeterminate::-webkit-progress-bar { background: transparent; }
</style>
"""


def render_progress(st):
    jobs = st.session_state.get(JOBS_KEY)
    if not jobs:
        return
    visible = visible_jobs(jobs, now=monotonic())
    if not visible:
        return

    st.html(_PROGRESS_CSS)

    def render():
        current = visible_jobs(jobs, now=monotonic())
        if not current:
            return
        with st.container(key="background_save_panel"):
            for job, status in reversed(current):
                st.html(progress_html(job, status))
                if status.finished_at is not None and status.unconfirmed:
                    if st.button("Άνοιγμα εργασίας", key=f"failed_save_{job.id}", width="stretch"):
                        st.session_state[TARGET_KEY] = job.id
                        st.switch_page(MANAGEMENT_PAGE)

    # Read in-memory progress without re-running the page or querying Supabase.
    if any(status.finished_at is None or not status.unconfirmed for _, status in visible):
        st.fragment(render, run_every=1)()
    else:
        render()


def selected_failure(session):
    job_id = session.get(DETAIL_KEY)
    job = session.get(JOBS_KEY, {}).get(job_id)
    if job is not None and job.snapshot().unconfirmed:
        return job
    return None


def render_failure(st, job, employee_name):
    status = job.snapshot()
    st.error(f"**{job.title}** · Επιβεβαιώθηκαν {status.saved} από {job.total} βάρδιες.")
    st.dataframe(
        [
            {
                "Ημερομηνία": row["date"].strftime("%d/%m/%Y"),
                "Ώρες": f"{str(row['startTime'])[:5]}–{str(row['endTime'])[:5]}",
                "Προσωπικό": employee_name(row["employeeId"]) if row.get("employeeId") else "Χωρίς προσωπικό",
            }
            for row in status.unconfirmed
        ],
        hide_index=True,
        width="stretch",
    )
    if st.button("Κλείσιμο λεπτομερειών", key=f"dismiss_failed_save_{job.id}"):
        st.session_state[JOBS_KEY].pop(job.id, None)
        st.session_state.pop(DETAIL_KEY, None)
        st.rerun()
