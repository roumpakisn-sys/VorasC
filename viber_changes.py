"""Compare the day's Viber export with the user's last confirmed publication."""

from datetime import datetime, timezone
from uuid import uuid4


TABLE = "viber_publications"


def load_publications(client, owner, start, end):
    rows = (client.table(TABLE).select("work_date, snapshot, revision, sent_at")
            .eq("owner", owner).gte("work_date", start.isoformat())
            .lte("work_date", end.isoformat()).execute().data)
    return {row["work_date"]: row for row in rows}


def save_publication(client, owner, day, snapshot, previous):
    revision = str(uuid4())
    data = {"snapshot": snapshot, "revision": revision, "sent_at": datetime.now(timezone.utc).isoformat()}
    work_date = day.isoformat()
    query = client.table(TABLE)
    if previous is None:
        query = query.insert({"owner": owner, "work_date": work_date, **data})
    else:
        query = (query.update(data).eq("owner", owner).eq("work_date", work_date)
                 .eq("revision", previous["revision"]))
    rows = query.execute().data
    return bool(rows and rows[0]["revision"] == revision)


def compare_publication(previous, current, excluded_branches):
    """Compare the selected portion of the last publication and prepare its correction."""
    scope = previous["scope"]
    partial_legacy = False
    if "branch_keys" in scope:
        selected = set(scope["branch_keys"]) - excluded_branches
        field = "branch_key"
    else:
        # A project-wide publication cannot be split among locations after the fact.
        published = set(scope.get("project_ids", ()))
        skipped = {shift["project_id"] for shift in current["shifts"].values()
                   if shift["project_id"] in published and shift["branch_key"] in excluded_branches}
        selected = published - skipped
        field = "project_id"
        partial_legacy = any(
            shift["project_id"] in skipped and shift["branch_key"] not in excluded_branches
            for shift in current["shifts"].values()
        )

    before = {slot: shift for slot, shift in previous["shifts"].items() if shift.get(field) in selected}
    after = {slot: shift for slot, shift in current["shifts"].items() if shift.get(field) in selected}
    blocks = message_blocks({**previous, "shifts": before}, {**current, "shifts": after})
    unchanged = {slot: shift for slot, shift in previous["shifts"].items() if slot not in before}
    corrected = {**previous, "shifts": {**unchanged, **after}, "leaves": current["leaves"]}
    return blocks, corrected, partial_legacy


def _shared_assignments(old, new):
    return old["project_id"] == new["project_id"] and bool(set(old["ids"]).intersection(new["ids"]))


def _pair_shifts(before, after):
    """Match unchanged slots first and only pair moved shifts with a unique ID match."""
    remaining = dict(after)
    matches = {slot: remaining.pop(slot) for slot in before if slot in remaining}
    unmatched = {slot: old for slot, old in before.items() if slot not in matches}
    for slot, old in unmatched.items():
        candidates = [key for key, new in remaining.items() if _shared_assignments(old, new)]
        if len(candidates) != 1:
            continue
        key = candidates[0]
        if sum(_shared_assignments(item, remaining[key]) for item in unmatched.values()) == 1:
            matches[slot] = remaining.pop(key)
    return matches, remaining


def message_blocks(previous, current):
    blocks = []
    before, after = previous["shifts"], current["shifts"]
    pairs, additions = _pair_shifts(before, after)
    for slot, old in before.items():
        new = pairs.get(slot)
        if new is None:
            blocks.append(f"➖ *Αφαιρέθηκε από το πρόγραμμα* | {old['label']}\n"
                          f"⏰ {old['fields']['Ωράριο']}\n👥 {old['fields']['Προσωπικό']}")
            continue
        fields = dict.fromkeys((*old["fields"], *new["fields"]))
        changes = [
            f"• {field}: {old['fields'].get(field, '—')} → {new['fields'].get(field, '—')}"
            for field in fields if old["fields"].get(field) != new["fields"].get(field)
        ]
        if old["label"] != new["label"]:
            changes.insert(0, f"• Στοιχεία έργου: {old['label']} → {new['label']}")
        if changes:
            heading = f"✏️ *Αλλαγή βάρδιας* | {new['label']}"
            if old["fields"]["Ωράριο"] == new["fields"]["Ωράριο"]:
                heading += f" | {new['fields']['Ωράριο']}"
            blocks.append("\n".join([heading, *changes]))

    for shift in additions.values():
        lines = [f"➕ *Νέα βάρδια* | {shift['label']}"]
        lines.extend(f"• {label}: {value}" for label, value in shift["fields"].items())
        blocks.append("\n".join(lines))

    old_leaves, new_leaves = previous["leaves"], current["leaves"]
    for employee_id in dict.fromkeys((*old_leaves, *new_leaves)):
        old = old_leaves.get(employee_id)
        new = new_leaves.get(employee_id)
        if old != new:
            blocks.append(f"🌴 *Άδεια / Απουσία* | {' · '.join(old) if old else '—'} → "
                          f"{' · '.join(new) if new else '—'}")
    return blocks
