"""Confirm and remove the assignments belonging to a selected Gantt bar."""

import json

from assignment_store import AssignmentSaveError, EDIT_FIELDS, normalized, undo_actions


EVENT_PREFIX = "gantt_bar_delete:"
DELETE_BUTTON = "<button type='button' data-gantt-delete='true'>Διαγραφή μπάρας</button>"
DELETE_LINK = (
    "<a href='javascript:void(0);' id='gantt-delete-event' "
    f"data-gantt-delete-event='{EVENT_PREFIX}' hidden></a>"
)


def can_delete(state):
    return bool(state.get("authenticated") and state.get("current_user") not in (None, "", "TAN"))


def without_delete_menu(html):
    return html.replace(DELETE_BUTTON, "").replace(DELETE_LINK, "")


def handle_click(event, safe_mapping, groups, *, view, enabled):
    if not event or not event.startswith(EVENT_PREFIX):
        return False

    import streamlit as st

    state = st.session_state
    last_key = f"{view}_last_bar_delete_event"
    if not enabled or not can_delete(state) or event == state.get(last_key):
        return True
    state[last_key] = event
    safe_id, _, nonce = event.removeprefix(EVENT_PREFIX).partition(":")
    group = groups.get(safe_mapping.get(safe_id)) if nonce else None
    if not group:
        return True

    ids = {str(row_id) for row_id in group["AssignmentIds"]}
    before = [dict(row) for row in state.get("assignments", ()) if str(row.get("id")) in ids]
    if not ids or len(before) != len(ids):
        st.warning("Η μπάρα έχει αλλάξει. Ενημέρωσε το πρόγραμμα και επίλεξέ την ξανά.")
        return True
    state[f"{view}_pending_bar_delete"] = (
        state.current_user, group.get("ProjectDisplay") or group["Project"], group["Date"],
        group["StartTime"], group["EndTime"], before,
    )
    st.rerun()
    return True


def delete_confirmed_rows(client, before):
    """Delete a single batch guarded by the current record versions."""
    if client is None:
        raise AssignmentSaveError("Δεν υπάρχει σύνδεση στη βάση για τη διαγραφή.")
    expected = {str(row["id"]): row for row in before}
    if not expected or len(expected) != len(before):
        raise AssignmentSaveError("Η επιλεγμένη μπάρα δεν έχει έγκυρες καταχωρίσεις.")

    ids = list(expected)
    try:
        current = client.table("assignments").select("*").in_("id", ids).execute().data
        if not current or {str(row["id"]) for row in current} != set(expected):
            raise AssignmentSaveError("Η μπάρα έχει αλλάξει. Επίλεξέ την ξανά από το Gantt.")
        filters = []
        for row in current:
            original = expected[str(row["id"])]
            if any(normalized(key, original[key]) != normalized(key, row.get(key))
                   for key in (*EDIT_FIELDS, "updated_at") if key in original):
                raise AssignmentSaveError("Η μπάρα έχει αλλάξει. Επίλεξέ την ξανά από το Gantt.")
            version = row.get("updated_at")
            version_filter = "is.null" if version is None else f"eq.{json.dumps(str(version))}"
            filters.append(f'and(id.eq.{json.dumps(str(row["id"]))},updated_at.{version_filter})')

        deleted = client.table("assignments").delete().in_("id", ids).or_(",".join(filters)).execute().data
        if not isinstance(deleted, list) or any(str(row.get("id")) not in expected for row in deleted):
            raise AssignmentSaveError("Η διαγραφή δεν επιβεβαιώθηκε από τη βάση. Ενημέρωσε το πρόγραμμα.")
        return deleted
    except AssignmentSaveError:
        raise
    except Exception as exc:
        raise AssignmentSaveError("Η διαγραφή δεν επιβεβαιώθηκε από τη βάση. Ενημέρωσε το πρόγραμμα.") from exc


def _record_deletion(state, utils, rows):
    from assignment_audit import format_bar_activity

    ids = {str(row["id"]) for row in rows}
    state.assignments = [row for row in state.get("assignments", ()) if str(row["id"]) not in ids]
    restored_rows = [{**row, "date": utils.safe_date_parse(row.get("date"))} for row in rows]
    utils.add_transaction(undo_actions(restored_rows, []))
    for row_id in ids:
        utils.track_deletion("assignments", row_id)
    utils.mark_data_changed()
    utils.touch_app_sync_state()
    details = format_bar_activity(rows, [], state.get("employees", ()), state.get("projects", ()))
    utils.log_activity("ΑΠΟΘΗΚΕΥΣΗ GANTT", "assignments", details, max_length=None)


def show_pending(view, clear_selection, *, enabled):
    import streamlit as st
    import utils

    state = st.session_state
    notice_key = f"{view}_bar_delete_notice"
    notice = state.pop(notice_key, None)
    selection = state.pop(f"{view}_pending_bar_delete", None)
    if not enabled or not can_delete(state):
        return
    if notice:
        success, message = notice
        (st.success if success else st.warning)(message)
    if not selection or selection[0] != state.current_user:
        return

    owner, project, day, start, end, rows = selection

    @st.dialog("Επιβεβαίωση διαγραφής")
    def confirm():
        st.text(f"{project} · {day:%d/%m/%Y} · {start}–{end}")
        st.warning("Θέλεις να διαγράψεις αυτή τη μπάρα και τις τοποθετήσεις που περιλαμβάνει;")
        cancel, remove = st.columns(2)
        if cancel.button("Ακύρωση", width="stretch"):
            st.rerun()
            return
        if not remove.button("Διαγραφή", type="primary", width="stretch"):
            return
        if not can_delete(state) or state.current_user != owner:
            return
        try:
            deleted = delete_confirmed_rows(utils.supabase, rows)
        except AssignmentSaveError as exc:
            state[notice_key] = (False, str(exc))
        else:
            if deleted:
                _record_deletion(state, utils, deleted)
                clear_selection()
            if len(deleted) == len(rows):
                state[notice_key] = (True, "Η μπάρα διαγράφηκε.")
                state.skip_remote_sync_once = True
                st.rerun()
                return
            message = "Η μπάρα έχει αλλάξει. Επίλεξέ την ξανά από το Gantt."
            if deleted:
                message = f"Διαγράφηκαν {len(deleted)} από {len(rows)} καταχωρίσεις. Η μπάρα είχε αλλάξει."
            state[notice_key] = (False, message)
        state.last_sync_time = None
        state.pop("skip_remote_sync_once", None)
        st.rerun()

    confirm()
