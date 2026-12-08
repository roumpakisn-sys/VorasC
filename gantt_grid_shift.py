from datetime import date, time


EVENT_PREFIX = "gantt_grid_shift:"
PREFILL_KEY = "gantt_grid_placement_prefill"
FIRST_MINUTE = 4 * 60
LAST_MINUTE = 24 * 60
STEP_MINUTES = 5


def prefill(state, event, start_of_week):
    """Apply a new grid click to the existing placement form."""
    if not event.startswith(EVENT_PREFIX) or event == state.get("last_gantt_grid_event"):
        return False
    fields = event.removeprefix(EVENT_PREFIX).split(":")
    if len(fields) != 3 or not fields[2]:
        return False
    try:
        day = date.fromisoformat(fields[0])
        minute = int(fields[1])
    except ValueError:
        return False
    if not (0 <= (day - start_of_week).days < 7 and
            FIRST_MINUTE <= minute < LAST_MINUTE and minute % STEP_MINUTES == 0):
        return False

    form_id = state.get("qa_rc", 0)
    state[PREFILL_KEY] = (day, time(*divmod(minute, 60)))
    state["last_gantt_grid_event"] = event
    if (state.get("periodic_spacing_review") or (None,))[0] == f"desktop_add_{form_id}":
        state.pop("periodic_spacing_review", None)
    return True
