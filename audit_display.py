"""Human-readable descriptions for structured and older Gantt audit entries."""

import re

from assignment_audit import decode_bar_activity
import placement_details
import placement_roles


_EMPTY = "(κενό)"
_UNSTAFFED = "Χωρίς προσωπικό"
_DAY = r"\d{2}/\d{2}/\d{4}"
_CLOCK = r"\d{2}:\d{2}"
_ACTIONS = "Αλλαγή|Προσθήκη|Αφαίρεση"
_HEADER = re.compile(rf"^({_ACTIONS}): (.+?) \(({_DAY}), ({_CLOCK})–({_CLOCK})\)(?:; |$)")
_ENTRY_SEPARATOR = re.compile(rf" \| (?=(?:{_ACTIONS}): (?:(?! \| ).)+? \({_DAY}, {_CLOCK}–{_CLOCK}\)(?:; |$))")
_FIELDS = (
    "Εργαζόμενος", "Έργο", "Ημερομηνία", "Έναρξη", "Λήξη", "Προσέλευση", "Χρώμα",
    "Κωδικός χρώματος", "Ακύρωση", "Αιτία ακύρωσης", "Γενικός καθαρισμός",
    "Επαναλαμβανόμενη σειρά", "Παρατηρήσεις", "Εταιρεία υαλοπινάκων",
    "Επιβεβαίωση πελάτη", "Επανεπικοινωνία", "Περιοδική εργασία", "Πραγματικές ώρες",
    *placement_roles.LABELS.values(), *placement_details.LABELS.values(),
)
_FIELD_SEPARATOR = re.compile(r"; (?=(?:" + "|".join(map(re.escape, _FIELDS)) + r"): )")


def _describe_change(field, before, after):
    if field == "Ακύρωση":
        if before == "Ναι" and after == "Όχι":
            return "Η βάρδια ενεργοποιήθηκε ξανά."
        if before == "Όχι" and after == "Ναι":
            return "Η βάρδια ακυρώθηκε."
    if field == "Εργαζόμενος":
        if before == _UNSTAFFED:
            return f"Ανάθεση σε {after}."
        if after == _UNSTAFFED:
            return f"Αφαίρεση από τη βάρδια «{before}»."
        return f"Αντικατάσταση «{before}» με «{after}»."
    if field == "Αιτία ακύρωσης" and after == _EMPTY:
        return f"Προηγούμενη αιτία ακύρωσης «{before}»."
    if before == _EMPTY:
        return f"{field} · «{after}»."
    if after == _EMPTY:
        return f"Αφαιρέθηκε η τιμή «{before}» από το πεδίο «{field}»."
    return f"{field} από «{before}» σε «{after}»."


def _parse_line(line):
    header = _HEADER.match(line)
    if not header:
        return None
    action, label, day, start, end = header.groups()
    project, separator, employee = label.rpartition(" — ")
    if not separator:
        return None
    heading = f"{project} · {day} · {start}–{end}"
    tail = line[header.end():]
    fields = [part.partition(": ") for part in _FIELD_SEPARATOR.split(tail)] if tail else []
    if (any(field not in _FIELDS or not sep for field, sep, _ in fields)
            or len(fields) != len({field for field, _, _ in fields})):
        return None
    fields = [(field, value) for field, _, value in fields]
    if action == "Αλλαγή":
        if not fields or any(" → " not in value for _, value in fields):
            return None
        fields.sort(key=lambda item: item[0] != "Ακύρωση")
    return action, heading, employee, fields


def _describe_edit(field, value):
    if value.count(" → ") == 1:
        before, after = value.split(" → ")
        return _describe_change(field, before, after)
    return f"{field} · {value}"


def _describe_line(line):
    parsed = _parse_line(line)
    if not parsed:
        return line, []

    action, heading, employee, fields = parsed
    if action != "Αλλαγή":
        verb = "Προστέθηκε" if action == "Προσθήκη" else "Αφαιρέθηκε"
        staff = "χωρίς προσωπικό" if employee == _UNSTAFFED else f"με προσωπικό «{employee}»"
        return heading, [
            f"{verb} βάρδια {staff}.",
            *(f"{field} · «{value}»." for field, value in fields),
        ]

    if employee != _UNSTAFFED and all(field != "Εργαζόμενος" for field, _ in fields):
        heading += f" · {employee}"
    return heading, [_describe_edit(field, value) for field, value in fields]


def grouped_bar_activity(lines):
    """Group identical field changes across employees within one saved entry."""
    groups = {}
    for line in lines:
        parsed = _parse_line(line)
        if not parsed:
            groups.setdefault((line, None), {})
            continue
        action, heading, employee, fields = parsed
        group = groups.setdefault((heading, action), {})
        if action != "Αλλαγή":
            fields = [("Εργαζόμενος", ""), *fields]
        for field, value in fields:
            employees = group.setdefault((field, value), {})
            if action != "Αλλαγή" or field != "Εργαζόμενος":
                employees[employee] = None

    for (heading, action), group in groups.items():
        if action in ("Προσθήκη", "Αφαίρεση"):
            heading = f"{heading} · {action}"
        changes = []
        for (field, value), employees in group.items():
            if action == "Αλλαγή":
                description = _describe_edit(field, value)
            elif field == "Εργαζόμενος":
                description = "Προσωπικό"
            else:
                description = f"{field} · «{value}»."
            changes.append((description, list(employees)))
        yield heading, changes


def readable_assignment_activity(details, *, multiline=False):
    if not isinstance(details, str):
        return details
    entry = decode_bar_activity(details)
    if entry:
        lines = [text for _, text in entry["changes"]]
    else:
        lines = _ENTRY_SEPARATOR.split(details)

    descriptions = []
    for line in lines:
        heading, changes = _describe_line(line)
        if changes and multiline:
            descriptions.append("\n".join([heading, *(f"• {change}" for change in changes)]))
        elif changes:
            descriptions.append(f"{heading} — {' '.join(changes)}")
        else:
            descriptions.append(heading)
    return ("\n\n" if multiline else " | ").join(descriptions)
