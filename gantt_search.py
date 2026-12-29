"""Search scheduled assignments and open their existing Gantt bar."""

import unicodedata

from recurring_project_links import index_links


def _search_text(value):
    return ''.join(c for c in unicodedata.normalize('NFD', str(value or '').casefold())
                   if not unicodedata.combining(c))


def _name_masks(names, words):
    # A query may match partly in the project name and partly in the worker name.
    masks = {}
    for key, name in names.items():
        text = _search_text(name)
        masks[key] = sum(1 << i for i, word in enumerate(words) if word in text)
    return masks


def _matching_rows(assignments_by_date, projects, employees, query, from_date, recurring_patterns=()):
    words = _search_text(query).split()
    if not words:
        return []
    project_names = {pid: row.get('name') or 'Άγνωστο έργο' for pid, row in projects.items()}
    employee_names = {eid: row.get('name') or 'Άγνωστος εργαζόμενος' for eid, row in employees.items()}
    project_masks = _name_masks(project_names, words)
    employee_masks = _name_masks(employee_names, words)
    links = index_links(recurring_patterns)
    link_names = {key: f"{name} · {shift}" for key, (name, shift) in links.items()}
    link_masks = _name_masks(link_names, words)
    required = (1 << len(words)) - 1
    results = []
    for day in sorted(assignments_by_date):
        if from_date is not None and day < from_date:
            continue
        matches = []
        for row in assignments_by_date[day]:
            assignment_id = row.get('id')
            if not assignment_id:
                continue
            pid, eid = row.get('projectId'), row.get('employeeId')
            series_key = (row.get('recurring_id'), pid)
            if (project_masks.get(pid, 0) | employee_masks.get(eid, 0) | link_masks.get(series_key, 0)) != required:
                continue
            project = link_names.get(series_key) or project_names.get(pid, 'Άγνωστο έργο')
            employee = employee_names.get(eid, 'Άγνωστος εργαζόμενος' if eid else 'Χωρίς προσωπικό')
            start = str(row.get('startTime') or '')[:5]
            end = str(row.get('endTime') or '')[:5]
            matches.append((start, project.casefold(), employee.casefold(), str(assignment_id),
                            project, employee, end, bool(row.get('is_cancelled'))))
        for start, _, _, ident, project, employee, end, cancelled in sorted(matches):
            results.append((day, ident, start, end, project, employee, cancelled))
    return results


def _labelled(rows):
    for day, ident, start, end, project, employee, cancelled in rows:
        suffix = ' · Ακυρωμένη' if cancelled else ''
        yield day, ident, f'{day:%d/%m/%Y} · {start}–{end} · {project} · {employee}{suffix}'


def find_placements(assignments_by_date, projects, employees, query, from_date=None, *, recurring_patterns=()):
    rows = _matching_rows(assignments_by_date, projects, employees, query, from_date, recurring_patterns)
    return list(_labelled(rows))


def _session_matches(state, query, from_date):
    # Keep one result set per session. Page changes only format the 12 visible rows.
    version = state.get('local_gantt_version')
    key = (state.get('current_user'), version, query, from_date)
    cached = state.get('schedule_search_cache')
    if version is not None and cached is not None and cached[0] == key:
        return cached[1]
    matches = _matching_rows(state.assignments_by_date, state.proj_map, state.emp_map, query, from_date,
                             state.get('recurring_patterns', ()))
    if version is not None:
        state['schedule_search_cache'] = (key, matches)
    return matches


def reveal_search_project(filtered, unfiltered, target):
    """Temporarily show the project on the selected date if its bar is hidden."""
    if not target:
        return filtered
    day, assignment_id = target
    if any(str(row.get('id')) == assignment_id for row in filtered.get(day, ())):
        return filtered
    original = unfiltered.get(day, ())
    match = next((row for row in original if str(row.get('id')) == assignment_id), None)
    if match is None:
        return filtered

    visible_ids = {row.get('id') for row in filtered.get(day, ())}
    return {**filtered, day: [row for row in original if row.get('id') in visible_ids
                              or row.get('projectId') == match.get('projectId')]}


def find_search_bar(groups, target):
    if not target:
        return None
    day, assignment_id = target
    return next((key for key, group in groups.items() if group['Date'] == day and
                 any(str(row_id) == assignment_id for row_id in group['AssignmentIds'])), None)


def render_schedule_search(state, today, on_open, *, key, label='🔎 Αναζήτηση σε όλο το πρόγραμμα'):
    import streamlit as st

    opened = f'{key}_opened'

    def select(day, ident):
        on_open(day, ident)
        state[opened] = True

    @st.fragment
    def search():
        # A result changes the week and editor outside the fragment. Query/page edits don't.
        if state.pop(opened, False):
            st.rerun()
        _render_results(st, state, today, select, key, label)

    search()


def _render_results(st, state, today, on_open, key, label):
    page_key = f'{key}_page'

    def reset_page():
        state[page_key] = 1

    with st.expander(label):
        query = st.text_input('Εργαζόμενος ή έργο', placeholder='π.χ. Μαρία ή ISOMAT',
                              key=f'{key}_query', on_change=reset_page)
        if not query.strip():
            state.pop('schedule_search_cache', None)
            return
        include_past = st.checkbox('Να εμφανίζονται και παλιότερες τοποθετήσεις',
                                   key=f'{key}_past', on_change=reset_page)
        matches = _session_matches(state, query, None if include_past else today)
        if not matches:
            st.info('Δεν βρέθηκαν τοποθετήσεις για αυτή την αναζήτηση.')
            return

        page_size = 12
        page_count = (len(matches) + page_size - 1) // page_size
        st.caption(f'Τοποθετήσεις που βρέθηκαν: {len(matches)}')
        if page_count > 1:
            if not 1 <= state.get(page_key, 1) <= page_count:
                state[page_key] = 1
            page = st.number_input('Σελίδα αποτελεσμάτων', min_value=1, max_value=page_count,
                                   step=1, key=page_key)
        else:
            page = 1
        first = (page - 1) * page_size
        for day, assignment_id, label in _labelled(matches[first:first + page_size]):
            st.button(label, key=f'{key}_result_{assignment_id}', width="stretch",
                      on_click=on_open, args=(day, assignment_id))
