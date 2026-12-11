"""Download client email drafts for the periodic visits saved in a calendar month."""

from functools import partial
from io import BytesIO
from math import ceil
import re

from availability_rules import mins
from gantt_email import day_with_article
from periodic_visits import calendar_month_visits


_CLEANING_TASK = re.compile(
    r"(?:εργασίες )?(?:καθαρισμός|καθαρισμού|καθαριότητα|καθαριότητας)(?: (.+))?",
    re.IGNORECASE,
)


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
        if description.casefold() in ('υαλοπίνακες', 'υαλοπινάκων'):
            work = 'καθαριότητας υαλοπινάκων'
        elif cleaning and 'και' not in description.casefold().split():
            work = 'καθαριότητας' + (f' {cleaning[1]}' if cleaning[1] else '')
        else:
            work = ''
        subject_work = work or f'εργασίας «{description}»'
        body_work = (f'έχουν προγραμματιστεί εργασίες {work} της εγκατάστασης' if work else
                     f'έχει προγραμματιστεί η εργασία «{description}» στην εγκατάστασή σας')

        for (day, _), crew_rows in calendar_month_visits(task, by_project.get(project_id, ()), month):
            start = min((value for row in crew_rows if (value := mins(row.get('startTime'))) is not None),
                        default=None)
            start_text = (f' με ώρα έναρξης {start // 60:02d}:{start % 60:02d}.' if start is not None else
                          '. Η ώρα έναρξης θα επιβεβαιωθεί.')
            subject = f'Προγραμματισμός {subject_work} // {project} {day.day}/{day.month}/{day.year}'
            intro = f'Θα θέλαμε να σας ενημερώσουμε ότι {day_with_article(day)} {body_work}{start_text}'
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
    st.download_button(
        f'Εξαγωγή email σε Excel · {month:%m/%Y}',
        data=partial(workbook_bytes, rows),
        file_name=f'Περιοδικές_Εργασίες_Email_{month:%Y-%m}.xlsx',
        mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        key='periodic_email_export',
        disabled=not rows,
        on_click='ignore',
    )
