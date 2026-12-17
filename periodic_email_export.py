"""Download client email drafts for the periodic visits saved in a calendar month."""

from base64 import b64encode
from io import BytesIO
from math import ceil
import re
from unicodedata import combining, normalize

from availability_rules import mins
from gantt_email import day_with_article
from periodic_visits import calendar_month_visits, task_address
import placement_details


_CLEANING_TASK = re.compile(
    r"(?:εργασίες )?(?:καθαρισμός|καθαρισμού|καθαριότητα|καθαριότητας)(?: (.+))?",
    re.IGNORECASE,
)


def _visit_address(task, rows):
    addresses = {
        " ".join(details["address"].split()) for row in rows
        if (details := placement_details.split_notes(row.get("notes"))[1])["address"]
    }
    if not addresses:
        return " ".join(task_address(task).split())
    return addresses.pop() if len(addresses) == 1 else ""


def email_rows(tasks, assignments, month, project_names, employees):
    employee_by_id = {employee['id']: employee for employee in employees}
    by_project = {}
    for row in assignments:
        by_project.setdefault(row.get('projectId'), []).append(row)

    drafts = []
    for task in tasks:
        project_id = task['project_id']
        description = ' '.join(task['name'].split())
        project = ' '.join(project_names.get(project_id, 'Άγνωστο έργο').split())
        cleaning = _CLEANING_TASK.fullmatch(description)
        if cleaning and 'και' not in description.casefold().split():
            work = 'καθαριότητας' + (f' {cleaning[1]}' if cleaning[1] else '')
        else:
            work = ''
        subject_work = work or f'εργασίας «{description}»'
        body_work = (f'έχουν προγραμματιστεί εργασίες {work} της εγκατάστασης' if work else
                     f'έχει προγραμματιστεί η εργασία «{description}» στην εγκατάστασή σας')
        task_label = ''.join(char for char in normalize('NFD', description.upper()) if not combining(char))
        is_glass = task_label in (
            'ΥΑΛΟΠΙΝΑΚΕΣ', 'ΥΑΛΟΠΙΝΑΚΩΝ', 'ΚΑΘΑΡΙΣΜΟΣ ΥΑΛΟΠΙΝΑΚΩΝ', 'ΚΑΘΑΡΙΟΤΗΤΑ ΥΑΛΟΠΙΝΑΚΩΝ',
            'ΕΡΓΑΣΙΕΣ ΚΑΘΑΡΙΣΜΟΥ ΥΑΛΟΠΙΝΑΚΩΝ', 'ΕΡΓΑΣΙΕΣ ΚΑΘΑΡΙΟΤΗΤΑΣ ΥΑΛΟΠΙΝΑΚΩΝ',
        )
        is_general = task_label in ('ΓΕΝΙΚΟΣ', 'ΓΕΝΙΚΟΣ ΚΑΘΑΡΙΣΜΟΣ', 'ΓΕΝΙΚΗ ΚΑΘΑΡΙΟΤΗΤΑ')

        for (day, _), crew_rows in calendar_month_visits(task, by_project.get(project_id, ()), month):
            if is_glass:
                visit_subject = 'καθαριότητας υαλοπινάκων'
                visit_work = 'έχει προγραμματιστεί καθαρισμός υαλοπινάκων στην εγκατάσταση'
            elif is_general or any(row.get('is_general') for row in crew_rows):
                visit_subject = 'γενικού'
                visit_work = 'έχει προγραμματιστεί γενικός στην εγκατάσταση'
            else:
                visit_subject, visit_work = subject_work, body_work
            start = min((value for row in crew_rows if (value := mins(row.get('startTime'))) is not None),
                        default=None)
            start_text = (f' με ώρα έναρξης {start // 60:02d}:{start % 60:02d}.' if start is not None else
                          '. Η ώρα έναρξης θα επιβεβαιωθεί.')
            address = _visit_address(task, crew_rows)
            location = f'{project} ({address})' if address else project
            subject = f'Προγραμματισμός {visit_subject} // {location} {day.day}/{day.month}/{day.year}'
            intro = f'Θα θέλαμε να σας ενημερώσουμε ότι {day_with_article(day)} {visit_work}{start_text}'
            if address:
                intro += f'\nΔιεύθυνση καταστήματος: {address}'
            crew = []
            for employee_id in dict.fromkeys(row.get('employeeId') for row in crew_rows):
                record = employee_by_id.get(employee_id, {})
                name = str(record.get('name') or '').strip()
                if name:
                    card = str(record.get('id_number') or '').strip()
                    crew.append(f'- {name}' + (f' με Α.Δ.Τ.: {card}' if card else ''))
            if not crew:
                crew.append('Η ομάδα θα επιβεβαιωθεί.')
            body = '\n'.join((intro, '', 'Ομάδα Εργαζομένων:', *crew))
            drafts.append((day, start if start is not None else 24 * 60, subject, body))

    return [(subject, body) for _, _, subject, body in sorted(drafts)]


def workbook_bytes(rows):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font

    book = Workbook()
    sheet = book.active
    sheet.title = 'Email επισκέψεων'
    sheet.append(('Θέμα mail', 'Σώμα mail'))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    wrap = Alignment(vertical='top', wrap_text=True)
    for index, (subject, body) in enumerate(rows, start=2):
        for column, value in enumerate((subject, body), start=1):
            cell = sheet.cell(index, column, ILLEGAL_CHARACTERS_RE.sub('', value))
            cell.data_type = 's'
            cell.alignment = wrap
        lines = sum(max(1, ceil(len(line) / 95)) for line in body.split('\n'))
        sheet.row_dimensions[index].height = min(409, 16 * lines)
    sheet.column_dimensions['A'].width = 65
    sheet.column_dimensions['B'].width = 100
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def render_download(tasks, assignments, month, project_names, employees):
    import streamlit as st

    rows = email_rows(tasks, assignments, month, project_names, employees)
    label = f'Εξαγωγή email σε Excel · {month:%m/%Y}'
    if not rows:
        st.button(label, key='periodic_email_export', disabled=True)
        return

    # Send the small workbook with this page so downloading does not depend on a /media request.
    payload = b64encode(workbook_bytes(rows)).decode('ascii')
    mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    filename = f'Περιοδικές_Εργασίες_Email_{month:%Y-%m}.xlsx'
    st.html('''<style>
        .stMarkdown a.periodic-email-download {
            display: inline-flex;
            align-items: center;
            min-height: 2.5rem;
            padding: 0.25rem 0.75rem;
            color: var(--staff-text, inherit);
            background: var(--staff-surface-muted, #ECEAF5);
            border: 1px solid var(--staff-line, #DCD8E9);
            border-radius: var(--staff-control-radius, 999px);
            box-shadow: var(--staff-control-raised, none);
            text-decoration: none;
        }
        .stMarkdown a.periodic-email-download:hover {
            color: var(--staff-nav-accent, #5D578F);
            border-color: currentColor;
        }
        .stMarkdown a.periodic-email-download:focus-visible {
            outline: 2px solid var(--staff-nav-accent, #5D578F);
            outline-offset: 2px;
        }
        .stMarkdown a.periodic-email-download:active {
            box-shadow: var(--staff-control-pressed, none);
        }
    </style>''')
    st.markdown(
        f'<a class="periodic-email-download" href="data:{mime};base64,{payload}" '
        f'download="{filename}">{label}</a>',
        unsafe_allow_html=True,
    )
