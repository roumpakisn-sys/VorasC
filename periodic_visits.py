"""Periodic visit targets and placement links using the existing database schema."""
import base64
import json
import re
import uuid
from datetime import date, datetime, time, timedelta

import config
import placement_company
import placement_details

TARGET_TYPE = 'Μηνιαίος στόχος επισκέψεων'
MENU = 'Περιοδικές Εργασίες'
FREQUENCIES = {1: 'Κάθε μήνα', 2: 'Ανά δίμηνο', 6: 'Ανά εξάμηνο'}
SEMIANNUAL_NOTICE_DAYS = 30
_TAG = re.compile(r'\[Περιοδική επίσκεψη: ([A-Za-z0-9_=-]+)\]')


def is_target(pattern):
    return pattern.get('type') == TARGET_TYPE


def as_day(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def get_targets(patterns):
    tasks = []
    for pattern in patterns:
        if not is_target(pattern):
            continue
        try:
            info = json.loads(pattern.get('notes') or '')
            count = int(info.get('visit_target', info.get('monthly_target')))
            months = int(info.get('period_months', 1))
            if not info['name'].strip() or count < 1 or months not in FREQUENCIES:
                continue
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        tasks.append({**info, 'visit_target': count, 'period_months': months,
                      'id': pattern['id'], 'project_id': pattern['projectId'],
                      'start': as_day(pattern.get('startDate')), 'record': pattern})
    return tasks


def task_address(task):
    return str((task or {}).get('address') or '').strip()


def linked_target(task_id, project_id, targets_by_id):
    task = targets_by_id.get(task_id)
    return task if task and task['project_id'] == project_id else None


def placement_address(task_id, project_id, patterns):
    if not task_id:
        return ''
    targets = {task['id']: task for task in get_targets(patterns)}
    return task_address(linked_target(task_id, project_id, targets))


def task_label(task, project_names):
    project = placement_details.project_label(project_names.get(task['project_id'], 'Έργο'),
                                              {'address': task_address(task)})
    return f"{project} — {task['name']}"


def _task_exists(tasks, project_id, fields, *, exclude_id=None):
    name = fields['name'].strip().casefold()
    address = ' '.join(task_address(fields).casefold().split())
    return any(task['id'] != exclude_id and task['project_id'] == project_id
               and task['name'].strip().casefold() == name
               and ' '.join(task_address(task).casefold().split()) == address for task in tasks)


def split_notes(notes):
    link = None
    text = notes or ''

    def extract(match):
        nonlocal link
        try:
            candidate = json.loads(base64.urlsafe_b64decode(match[1]).decode('utf-8'))
            uuid.UUID(candidate['task_id'])
            uuid.UUID(candidate['visit_id'])
            if not isinstance(candidate['name'], str):
                return match[0]
        except (ValueError, TypeError, KeyError, UnicodeError):
            return match[0]
        link = candidate
        return ''

    clean = _TAG.sub(extract, text)
    return (clean.strip() if clean != text else text), link


def combine_notes(notes, link):
    clean, _ = split_notes(notes)
    if not link:
        return clean
    payload = json.dumps(link, ensure_ascii=False, sort_keys=True).encode('utf-8')
    tag = base64.urlsafe_b64encode(payload).decode('ascii')
    return f'{clean.rstrip()} [Περιοδική επίσκεψη: {tag}]'.strip()


def make_link(task_id, project_id, patterns, previous=None):
    if not task_id:
        return None
    task = next((task for task in get_targets(patterns) if task['id'] == task_id), None)
    if not task or task['project_id'] != project_id:
        raise ValueError('Η περιοδική εργασία πρέπει να ανήκει στο επιλεγμένο έργο.')
    visit_id = previous['visit_id'] if previous else str(uuid.uuid4())
    return {'task_id': task_id, 'visit_id': visit_id, 'name': task['name']}


def group_suffix(notes):
    link = split_notes(notes)[1]
    return f"_visit_{link['task_id']}_{link['visit_id']}" if link else ''


def links_for_dates(task_id, project_id, patterns, days, previous=None):
    return {day: make_link(task_id, project_id, patterns, previous if index == 0 else None)
            for index, day in enumerate(days)}


def _month_start(index):
    year, offset = divmod(index, 12)
    return date(year, offset + 1, 1)


def period_bounds(task, month):
    """Return the start and exclusive end of the cycle containing the selected month."""
    anchor = task['start'] or date(month.year, 1, 1)
    anchor_index = anchor.year * 12 + anchor.month - 1
    month_index = month.year * 12 + month.month - 1
    if month_index < anchor_index:
        return None
    length = task['period_months']
    start_index = anchor_index + ((month_index - anchor_index) // length) * length
    return _month_start(start_index), _month_start(start_index + length)


def _period_key(bounds):
    start, end = bounds
    return f'{start.isoformat()}/{end.isoformat()}'


def period_exception(task, bounds):
    return task.get('period_exceptions', {}).get(_period_key(bounds))


def target_for_period(task, bounds):
    exception = period_exception(task, bounds)
    waived = exception['visits'] if exception else 0
    return max(0, task['visit_target'] - waived)


def updated_exception(task, bounds, visits, reason):
    """Return updated exceptions without changing the recurring target or other periods."""
    exceptions = dict(task.get('period_exceptions', {}))
    key = _period_key(bounds)
    if visits == 0:
        exceptions.pop(key, None)
    elif 1 <= visits <= task['visit_target'] and reason.strip():
        exceptions[key] = {'visits': visits, 'reason': reason.strip()}
    else:
        raise ValueError('Ορίστε πόσες επισκέψεις εξαιρούνται και συμπληρώστε την αιτιολογία.')
    return exceptions


def _gap_limits(task):
    return task.get('min_gap_days', 0), task.get('max_gap_days', 0)


def spacing_warnings(patterns, assignments, before, after):
    """Find newly introduced gaps between consecutive non-cancelled visits."""
    tasks = {task['id']: task for task in get_targets(patterns)
             if task.get('active', True) and any(_gap_limits(task))}
    if not tasks:
        return []

    def occurrence(row):
        if row.get('is_cancelled'):
            return None
        link = split_notes(row.get('notes'))[1]
        task = tasks.get(link['task_id']) if link else None
        if task and row.get('projectId') == task['project_id']:
            day = as_day(row.get('date'))
            if day:
                return task['id'], day, link['visit_id']
        return None

    removed = {visit for row in before if (visit := occurrence(row)) is not None}
    added = {visit for row in after if (visit := occurrence(row)) is not None}
    changed = {task_id for task_id, _, _ in removed ^ added}
    if not changed:
        return []

    replaced_rows = {str(row['id']) for row in before}
    original = {task_id: set() for task_id in changed}
    proposed = {task_id: set() for task_id in changed}
    projects = {tasks[task_id]['project_id'] for task_id in changed}
    for row in assignments:
        if row.get('projectId') not in projects:
            continue
        visit = occurrence(row)
        if visit and visit[0] in changed:
            task_id, day, visit_id = visit
            original[task_id].add((day, visit_id))
            if str(row['id']) not in replaced_rows:
                proposed[task_id].add((day, visit_id))
    for task_id, day, visit_id in added:
        if task_id in changed:
            proposed[task_id].add((day, visit_id))

    warnings = []
    for task_id in sorted(changed):
        task = tasks[task_id]
        minimum, maximum = _gap_limits(task)
        previous = sorted(original[task_id])
        old_pairs = set(zip(previous, previous[1:]))
        visits = sorted(proposed[task_id])
        for first, second in zip(visits, visits[1:]):
            if (first, second) in old_pairs:
                continue
            first_day, second_day = first[0], second[0]
            days = (second_day - first_day).days
            if minimum and days < minimum:
                limit = f'ελάχιστο {minimum}'
            elif maximum and days > maximum:
                limit = f'μέγιστο {maximum}'
            else:
                continue
            warnings.append(f"{task['name']} · {first_day:%d/%m/%Y} → {second_day:%d/%m/%Y} · "
                            f"Απόσταση {days} ημερών ({limit}).")
    return warnings


def spacing_review_control(key, *, in_form=True):
    import streamlit as st

    review = st.session_state.get('periodic_spacing_review')
    if not review or review[0] != key:
        return False
    st.warning('\n\n'.join(review[1]))
    if in_form:
        return st.form_submit_button('Αποθήκευση με απόκλιση')
    return st.checkbox('Επιτρέπω την απόκλιση και επαναλαμβάνω τη μετακίνηση', key=key + '_confirm')


def confirm_spacing(before, after, key, *, override=False):
    import streamlit as st

    state = st.session_state
    warnings = spacing_warnings(state.get('recurring_patterns', []), state.get('assignments', []), before, after)
    if warnings and not (override and state.get('periodic_spacing_review') == (key, warnings)):
        state.periodic_spacing_review = (key, warnings)
        st.rerun()
    if state.get('periodic_spacing_review', (None,))[0] == key:
        state.pop('periodic_spacing_review')


def _linked_visits(task, assignments, start, end):
    """All crew rows sharing an occurrence count once per date, across bar splits."""
    visits = {}
    for row in assignments:
        if row.get('projectId') != task['project_id'] or row.get('is_cancelled'):
            continue
        day = as_day(row.get('date'))
        if not day or not start <= day < end:
            continue
        link = split_notes(row.get('notes'))[1]
        if link and link['task_id'] == task['id']:
            visits.setdefault((day, link['visit_id']), []).append(row)
    return visits


def _scheduled_visits(task, assignments, start, end):
    visits = _linked_visits(task, assignments, start, end)
    return sorted(visits.items(), key=lambda item: (item[0][0], str(item[1][0].get('startTime') or '')))


def count_visits(task, assignments, month):
    bounds = period_bounds(task, month)
    if bounds is None:
        return []
    return _scheduled_visits(task, assignments, *bounds)


def calendar_month_visits(task, assignments, month):
    start = month.replace(day=1)
    end = (start + timedelta(days=32)).replace(day=1)
    return _scheduled_visits(task, assignments, start, end)


def previous_month_visits(task, assignments, month):
    return calendar_month_visits(task, assignments, month.replace(day=1) - timedelta(days=1))


def remaining_visits(tasks, assignments, month):
    remaining = 0
    for task in tasks:
        bounds = period_bounds(task, month)
        if task.get('active', True) and bounds is not None:
            remaining += max(0, target_for_period(task, bounds) - len(_linked_visits(task, assignments, *bounds)))
    return remaining


def semiannual_deadlines(tasks, assignments, today):
    """Return shortfalls for upcoming deadlines and for any past six-month cycle."""
    notices = []
    for task in tasks:
        if task['period_months'] != 6 or not task.get('active', True):
            continue
        current = period_bounds(task, today)
        if current is None:
            continue
        current_start, current_end = current
        start = (task['start'] or current_start).replace(day=1)
        counts = {}
        for day, _ in _linked_visits(task, assignments, start, current_end):
            cycle_start, _ = period_bounds(task, day)
            counts[cycle_start] = counts.get(cycle_start, 0) + 1

        while start <= current_start:
            _, end = period_bounds(task, start)
            deadline = end - timedelta(days=1)
            days_left = (deadline - today).days
            remaining = target_for_period(task, (start, end)) - counts.get(start, 0)
            if days_left <= SEMIANNUAL_NOTICE_DAYS and remaining > 0:
                notices.append({'task': task, 'start': start, 'deadline': deadline,
                                'days_left': days_left, 'remaining': remaining})
            start = end

    return sorted(notices, key=lambda notice: (notice['days_left'] < 0, abs(notice['days_left']),
                                               notice['task']['name'].casefold()))


def inputs(*, key, project_id, default=None):
    import streamlit as st

    tasks = get_targets(st.session_state.get('recurring_patterns', []))
    available = [task for task in tasks if task.get('active', True) or task['id'] == default]
    available.sort(key=lambda task: (task['project_id'] != project_id, task['name'].casefold(),
                                     task_address(task).casefold()))
    projects = {p['id']: p['name'] for p in st.session_state.get('projects', [])}
    names = {task['id']: task_label(task, projects) for task in available}
    if default and default not in names:
        names[default] = 'Προηγούμενη σύνδεση — επιλέξτε εργασία ή Χωρίς σύνδεση'
    if not names:
        return None
    options = ['', *names]
    selected = st.selectbox('Περιοδική εργασία (προαιρετικό)', options,
                            index=options.index(default) if default in options else 0,
                            format_func=lambda value: names.get(value, 'Χωρίς σύνδεση'), key=key)
    return selected or None


def prepare_new_placement(task, month):
    import streamlit as st
    from gantt_helpers import get_local_today

    today = get_local_today()
    first = max(today, month) if (today.year, today.month) == (month.year, month.month) else month
    defaults = task.get('placement_defaults', {})
    if address := task_address(task):
        defaults = {**defaults, 'project_details': placement_details.with_address(defaults.get('project_details'), address)}
    if defaults.get('color') not in config.BASIC_COLORS and defaults.get('company') in placement_company.COMPANIES:
        defaults = {**defaults, 'color': 'Μπλε'}
    st.session_state.qa_form_prefill = {
        **defaults, **({'use_arrival': True} if defaults.get('arrival_time') else {}),
        'first_date': first, 'project_id': task['project_id'], 'periodic_task_id': task['id'],
    }
    st.session_state.qa_rc = st.session_state.get('qa_rc', 0) + 1
    st.session_state.view_week_date = first
    st.session_state.date_picker = first
    st.session_state.gantt_presentation_mode = False
    st.session_state.pop('gantt_search_target', None)
    st.session_state.clicked_key = None
    st.session_state.reset_edit_bar_select_next_run = True
    st.switch_page('pages/1_Gantt_Dashboard.py')


def open_placement(day, assignment_id):
    import streamlit as st

    st.session_state.view_week_date = day
    st.session_state.date_picker = day
    st.session_state.gantt_presentation_mode = False
    st.session_state.gantt_search_target = (day, str(assignment_id))
    st.session_state.gantt_search_pending = True
    st.session_state.pop("gantt_customer_pending_only", None)
    st.session_state.detector_version = st.session_state.get('detector_version', 0) + 1
    st.session_state.pop('edit_form_prefill', None)
    st.switch_page('pages/1_Gantt_Dashboard.py')


def render_deadlines(tasks, assignments, today, project_names, *, is_admin):
    import streamlit as st

    if not any(task['period_months'] == 6 and task.get('active', True) for task in tasks):
        return
    st.subheader('Ειδοποιήσεις εξαμηνιαίων εργασιών')
    notices = semiannual_deadlines(tasks, assignments, today)
    if not notices:
        st.caption('Δεν εκκρεμούν εξαμηνιαίες επισκέψεις με προθεσμία εντός 30 ημερών ή παλαιότερη.')
        return

    def show_period(start):
        st.session_state.periodic_month = start

    for notice in notices:
        task = notice['task']
        deadline = notice['deadline']
        days_left = notice['days_left']
        remaining = notice['remaining']
        label = f"{task_label(task, project_names)} · {remaining} {'επίσκεψη' if remaining == 1 else 'επισκέψεις'} προς προγραμματισμό"
        key = f"periodic_deadline_{task['id']}_{deadline.isoformat()}"
        message, action = st.columns([4, 1.6])
        if days_left < 0:
            message.error(f"**Εκπρόθεσμη** · {label} · Προθεσμία {deadline:%d/%m/%Y}")
            action.button('Δες περίοδο', key=key, on_click=show_period, args=(notice['start'],))
        else:
            if days_left == 0:
                timing = 'Λήγει σήμερα'
            elif days_left == 1:
                timing = 'Λήγει αύριο'
            else:
                timing = f'Λήγει σε {days_left} ημέρες'
            message.warning(f"**{timing}** · {label} · Έως {deadline:%d/%m/%Y}")
            if is_admin and action.button('Προγραμμάτισε', key=key):
                prepare_new_placement(task, today.replace(day=1))


def _work_fields_inputs(task=None):
    import streamlit as st

    task = task or {}
    return {
        'name': st.text_input('Όνομα εργασίας', value=task.get('name', ''),
                              placeholder='π.χ. Καθαρισμός υαλοπινάκων').strip(),
        'address': st.text_input('Διεύθυνση', value=task.get('address') or '',
                                 help='Ξεχωρίζει το κατάστημα και συμπληρώνεται στις συνδεδεμένες μπάρες και στα ΔΕΕ.').strip(),
        'description': st.text_area('Περιγραφή εργασιών', value=task.get('description') or '',
                                     help='Συμπληρώνεται αυτόματα στο ΔΕΕ της συνδεδεμένης μπάρας.').strip(),
    }


def _spacing_inputs(task=None):
    import streamlit as st

    minimum, maximum = _gap_limits(task or {})
    low, high = st.columns(2)
    minimum = low.number_input('Ελάχιστη απόσταση (ημέρες)', min_value=0, value=minimum, step=1)
    maximum = high.number_input('Μέγιστη απόσταση (ημέρες)', min_value=0, value=maximum, step=1)
    st.caption('Βάλτε 0 για να αφήσετε ένα όριο κενό. Μετρούν οι ημέρες ανάμεσα σε διαδοχικές επισκέψεις.')
    return minimum, maximum


def _placement_defaults_inputs(active_employee_names, *, key, defaults=None, employee_names=None):
    import streamlit as st

    defaults = defaults or {}
    first, last = st.columns(2)
    start = first.time_input(
        'Ώρα έναρξης (προαιρετικό)',
        value=time.fromisoformat(defaults['start_time']) if defaults.get('start_time') else None,
        step=300,
    )
    end = last.time_input(
        'Ώρα λήξης (προαιρετικό)',
        value=time.fromisoformat(defaults['end_time']) if defaults.get('end_time') else None,
        step=300,
    )
    default_staff = defaults.get('employee_ids', [])
    staff_names = dict(active_employee_names)
    for employee_id in default_staff:
        staff_names.setdefault(employee_id, f"{(employee_names or {}).get(employee_id, employee_id)} (Ανενεργός)")
    staff = st.multiselect(
        'Προσωπικό (προαιρετικό)', list(staff_names), default=default_staff, format_func=staff_names.get,
    )
    company = placement_company.inputs(key=key, default=defaults.get('company', ''))
    colors = ['', *config.BASIC_COLORS]
    default_color = defaults.get('color')
    appearance, time_options = st.columns(2)
    color = appearance.selectbox(
        'Χρώμα μπάρας (προαιρετικό)', colors, index=colors.index(default_color) if default_color in colors else 0,
        format_func=lambda value: value or 'Αυτόματο',
    )
    arrival = time_options.time_input(
        'Ώρα προσέλευσης (προαιρετικό)',
        value=time.fromisoformat(defaults['arrival_time']) if defaults.get('arrival_time') else None,
        step=300,
    )
    general = appearance.checkbox('Γενικός', value=bool(defaults.get('is_general')),
                                  help='Βάζει κόκκινο περίγραμμα στη μπάρα.')
    st.caption('Με το «Προγραμμάτισε» συμπληρώνονται οι προεπιλογές. Στις αυτόματες προτάσεις, '
               'όσα πεδία μένουν αυτόματα ακολουθούν τις μπάρες αναφοράς.')
    return start, end, staff, company, color, arrival, general


def _placement_defaults(start, end, staff, company='', color='', arrival=None, general=None):
    if (start is None) != (end is None):
        raise ValueError('Συμπληρώστε και τις δύο ώρες ή αφήστε τες κενές.')
    if start is not None and start >= end:
        raise ValueError('Η ώρα λήξης πρέπει να είναι μετά την ώρα έναρξης.')
    defaults = {'employee_ids': staff} if staff else {}
    if start is not None:
        defaults.update(start_time=start.strftime('%H:%M'), end_time=end.strftime('%H:%M'))
    if company in placement_company.COMPANIES:
        defaults['company'] = company
    if color in config.BASIC_COLORS:
        defaults['color'] = color
    if arrival is not None:
        defaults['arrival_time'] = arrival.strftime('%H:%M')
    if general is not None:
        defaults['is_general'] = general
    return defaults


def _render_visit_list(visits, employee_names, *, section):
    import streamlit as st

    for (day, _), rows in visits:
        row = rows[0]
        names = list(dict.fromkeys(employee_names.get(r.get('employeeId'), 'Χωρίς προσωπικό') for r in rows))
        st.write(f"{day:%d/%m/%Y} · {row.get('startTime', '')}–{row.get('endTime', '')}")
        st.caption(', '.join(names))
        if st.button('Άνοιγμα μπάρας', key=f"periodic_open_{section}_{row['id']}"):
            open_placement(day, row['id'])


_MONTH_PLAN_PREVIEW = 'periodic_selected_month_plan'


def render_month_plan(tasks, reference, today, project_names, employee_names):
    from greek_holidays import may_day_transfer_pending
    import streamlit as st
    import utils
    import periodic_month_plan as planner

    next_month = planner.shift_month(reference, 1)
    state_key = _MONTH_PLAN_PREVIEW
    names = {task['id']: task_label(task, project_names) for task in tasks}

    @st.fragment
    def controls():
        selected, following = st.columns(2)
        this_month_clicked = selected.button(
            f'Προτάσεις για τον επιλεγμένο μήνα · {reference:%m/%Y}', key='periodic_generate_selected_month',
        )
        next_month_clicked = following.button(
            f'Προτάσεις για τον επόμενο μήνα · {next_month:%m/%Y}', key='periodic_generate_month',
        )
        if this_month_clicked or next_month_clicked:
            st.session_state.pop(state_key, None)
            target = reference if this_month_clicked else next_month
            active = planner.active_tasks(tasks, target)
            if not active:
                st.info('Δεν υπάρχουν ενεργές περιοδικές εργασίες για αυτόν τον μήνα.')
            elif not utils.supabase:
                st.error('Απαιτείται σύνδεση στη βάση για έλεγχο διαθεσιμότητας.')
            else:
                try:
                    with st.spinner('Έλεγχος επισκέψεων και διαθεσιμότητας…'):
                        proposals, notices, snapshot = planner.preview(
                            utils.supabase, active, target, target if this_month_clicked else today,
                        )
                except Exception:
                    st.error('Δεν ολοκληρώθηκε ο έλεγχος διαθεσιμότητας. Δοκιμάστε ξανά.')
                else:
                    versions = planner.task_versions(task['record'] for task in active)
                    st.session_state[state_key] = (reference, target, versions, proposals, notices, snapshot)

        review = st.session_state.get(state_key)
        if not review or review[0] != reference:
            return
        _, month, task_versions, proposals, notices, snapshot = review
        active = planner.active_tasks(tasks, month)
        if task_versions != planner.task_versions(task['record'] for task in active):
            return
        for task_id, reason in notices:
            st.warning(f'{names[task_id]} · {reason}')
        if not proposals:
            st.info('Δεν υπάρχουν διαθέσιμες νέες επισκέψεις για καταχώριση.')
            return

        st.caption('Οι προτάσεις ξεκινούν από τις αποθηκευμένες επισκέψεις του προηγούμενου μήνα '
                   'ή της προηγούμενης περιόδου και αποφεύγουν τις ελληνικές αργίες. '
                   'Για δύο μηνιαίες επισκέψεις, η απόσταση είναι 11–19 ημέρες, σύμφωνα με τα όρια της εργασίας.')
        if month.month == 5 and may_day_transfer_pending(month.year):
            st.info('Εκκρεμεί η ημερομηνία μεταφοράς της Πρωτομαγιάς στο ημερολόγιο της εφαρμογής.')
        st.dataframe([{
            'Έργο / Εργασία': names[proposal.task_id],
            'Αρχικός στόχος': proposal.preferred_day.strftime('%d/%m/%Y'),
            'Πρόταση': proposal.day.strftime('%d/%m/%Y'),
            'Ώρες': ', '.join(dict.fromkeys(f"{str(row['startTime'])[:5]}–{str(row['endTime'])[:5]}"
                                            for row in proposal.rows)),
            'Προσέλευση': ', '.join(dict.fromkeys(str(row['arrivalTime'])[:5] for row in proposal.rows
                                                   if row.get('arrivalTime'))) or '—',
            'Χρώμα': ', '.join(dict.fromkeys(row.get('colorName') or 'Αυτόματο' for row in proposal.rows)),
            'Γενικός': 'Ναι' if any(row.get('is_general') for row in proposal.rows) else '—',
            'Προσωπικό': ', '.join(dict.fromkeys(employee_names.get(row['employeeId'], row['employeeId'])
                                                for row in proposal.rows)),
            'Αιτία μετακίνησης': proposal.explanation,
        } for proposal in sorted(proposals, key=lambda proposal: proposal.day)], hide_index=True, width='stretch')
        if st.button(f'Καταχώριση {len(proposals)} επισκέψεων', type='primary', key='periodic_commit_month'):
            try:
                latest = planner.read_visits(utils.supabase, active, month)
                current = planner.visit_snapshot(active, latest)
                versions = planner.read_task_versions(utils.supabase, active)
            except Exception:
                st.error('Δεν επιβεβαιώθηκαν οι υπάρχουσες επισκέψεις. Δοκιμάστε ξανά.')
                return
            if current != snapshot or versions != task_versions:
                st.session_state.pop(state_key, None)
                st.warning('Οι περιοδικές εργασίες ή οι επισκέψεις άλλαξαν. Υπολογίστε ξανά τις προτάσεις.')
                return
            rows = [row for proposal in proposals for row in proposal.rows]
            if utils.save_assignment_batch([], rows, extra_validation=planner.validate_batch) is not None:
                st.session_state.pop(state_key, None)
                st.session_state.management_save_notice = (f'Καταχωρίστηκαν {len(proposals)} περιοδικές επισκέψεις.', '✅')
                st.rerun()

    controls()


def render_month_delete(tasks, month, today, project_names):
    import streamlit as st
    import utils
    from assignment_store import AssignmentSaveError
    from gantt_bar_delete import can_delete
    import periodic_month_delete as removal

    state = st.session_state
    if not can_delete(state):
        return
    state_key = 'periodic_month_deletion_review'
    names = {task['id']: task_label(task, project_names) for task in tasks}

    @st.fragment
    def controls():
        if not can_delete(state):
            return
        owner = state.current_user
        if st.button(f'Μαζική διαγραφή περιοδικών · {month:%m/%Y}', key='periodic_review_delete'):
            state.pop(state_key, None)
            try:
                approval = removal.preview(utils.supabase, tasks, month)
            except AssignmentSaveError as exc:
                st.error(str(exc))
            else:
                if approval.rows:
                    state[state_key] = (owner, approval)
                else:
                    st.info('Δεν βρέθηκαν καταχωρισμένες περιοδικές επισκέψεις για αυτόν τον μήνα.')

        review = state.get(state_key)
        if not review or review[0] != owner or review[1].month != month:
            return
        approval = review[1]
        count = sum(approval.visits_by_task.values())
        st.warning(f'Διαγραφή {count} περιοδικών επισκέψεων του {month:%m/%Y} '
                   f'({len(approval.rows)} εγγραφές στο Gantt).')
        if any(as_day(row['date']) < today for row in approval.rows):
            st.caption('Η επιλογή περιλαμβάνει και ημερομηνίες που έχουν ήδη περάσει.')
        st.dataframe([{'Έργο / Εργασία': names.get(task_id, task_id), 'Επισκέψεις': quantity}
                      for task_id, quantity in approval.visits_by_task.items()], hide_index=True, width='stretch')
        cancel, remove = st.columns(2)
        if cancel.button('Ακύρωση', key='periodic_cancel_delete'):
            state.pop(state_key, None)
            st.rerun()
        if remove.button('Επιβεβαίωση διαγραφής', type='primary', key='periodic_confirm_delete'):
            try:
                deleted = removal.delete(utils.supabase, approval)
            except AssignmentSaveError as exc:
                st.error(str(exc))
                return
            removal.record_deletion(state, utils, deleted, month, count)
            state.pop(state_key, None)
            state.pop(_MONTH_PLAN_PREVIEW, None)
            state.management_save_notice = (f'Διαγράφηκαν {count} περιοδικές επισκέψεις του {month:%m/%Y}.', '✅')
            st.rerun()

    controls()


def render_management(is_admin):
    import streamlit as st
    import utils
    from gantt_helpers import get_local_today
    from periodic_email_export import render_download

    st.title('📌 Περιοδικές Εργασίες')
    today = get_local_today()
    tasks = get_targets(st.session_state.recurring_patterns)
    assignments = st.session_state.assignments
    project_names = {p['id']: p['name'] for p in st.session_state.projects}
    employee_names = {e['id']: e['name'] for e in st.session_state.employees}
    active_employee_names = {e['id']: e['name'] for e in st.session_state.employees
                             if e.get('status', 'Ενεργός') == 'Ενεργός'}
    month = st.date_input('Μήνας αναφοράς', value=today.replace(day=1),
                          key='periodic_month').replace(day=1)
    with st.container():
        if tasks:
            st.metric('Σύνολο επισκέψεων που απομένουν', remaining_visits(tasks, assignments, month),
                      help='Για τις περιόδους των ενεργών εργασιών που περιλαμβάνουν τον μήνα αναφοράς.')
            if is_admin:
                render_month_plan(tasks, month, today, project_names, employee_names)
                render_month_delete(tasks, month, today, project_names)
                render_download(tasks, assignments, month, project_names, st.session_state.employees)
    render_deadlines(tasks, assignments, today, project_names, is_admin=is_admin)
    st.caption('Για κάθε εργασία εμφανίζεται η περίοδος που περιλαμβάνει τον μήνα αναφοράς. '
               'Μετρούν οι καταχωρισμένες επισκέψεις που δεν έχουν ακυρωθεί.')

    def save_project(project):
        if not utils.supabase:
            st.error('Απαιτείται σύνδεση στη βάση για αποθήκευση.')
            return False
        try:
            result = utils.supabase.table('projects').insert(project).execute()
            if not result.data:
                st.error('Δεν επιβεβαιώθηκε η δημιουργία του έργου.')
                return False
        except Exception as exc:
            st.error(f'Δεν αποθηκεύτηκε το νέο έργο: {exc}')
            return False
        st.session_state.projects = [*st.session_state.projects, project]
        project_names[project['id']] = project['name']
        return True

    def project_id_by_name(name):
        return next((pid for pid, candidate in project_names.items()
                     if candidate.strip().casefold() == name.casefold()), None)

    def save_project_name(task, current_name, new_name):
        project_id = task['project_id']
        if not new_name:
            st.error('Συμπληρώστε όνομα έργου.')
            return
        if new_name == current_name:
            st.info('Το έργο έχει ήδη αυτό το όνομα.')
            return
        if not utils.supabase:
            st.error('Απαιτείται σύνδεση στη βάση για ενημέρωση του έργου.')
            return

        existing_id = project_id_by_name(new_name)
        if existing_id and existing_id != project_id:
            from assignment_store import AssignmentSaveError
            from periodic_project_moves import reassign

            try:
                saved, affected = reassign(utils.supabase, task, existing_id, project_names[existing_id])
            except AssignmentSaveError as exc:
                st.error(str(exc))
                return
            saved = {**saved, 'startDate': as_day(saved['startDate'])}
            st.session_state.recurring_patterns = [
                saved if row['id'] == task['id'] else row for row in st.session_state.recurring_patterns
            ]
            st.session_state.assignments = [
                {**row, 'projectId': existing_id} if row['id'] in affected else row
                for row in st.session_state.assignments
            ]
            utils.mark_data_changed()
            utils.touch_app_sync_state()
            label = task_label({**task, 'project_id': existing_id}, project_names)
            utils.log_activity('ΣΥΝΔΕΣΗ ΠΕΡΙΟΔΙΚΗΣ', 'recurring_patterns', f'{current_name} → {label}')
            st.session_state.management_save_notice = (f'Η εργασία συνδέθηκε με «{label}».', '✅')
            st.rerun()

        try:
            saved = utils.supabase.rpc('rename_project', {
                'p_project_id': project_id, 'p_expected_name': current_name, 'p_new_name': new_name,
            }).execute().data
        except Exception as exc:
            if getattr(exc, 'code', '') == '23505':
                st.error('Υπάρχει ήδη άλλο έργο με αυτό το όνομα.')
            else:
                st.error('Η μετονομασία δεν επιβεβαιώθηκε. Ανανεώστε τη λίστα και δοκιμάστε ξανά.')
            return
        if not isinstance(saved, dict) or saved.get('id') != project_id or saved.get('name') != new_name:
            st.error('Η μετονομασία δεν επιβεβαιώθηκε. Ανανεώστε τη λίστα και δοκιμάστε ξανά.')
            return

        st.session_state.projects = [
            saved if p['id'] == project_id else p for p in st.session_state.projects
        ]
        utils.mark_data_changed()
        utils.touch_app_sync_state()
        utils.log_activity('ΜΕΤΟΝΟΜΑΣΙΑ', 'projects', f'{current_name} → {new_name}')
        st.session_state.management_save_notice = (f'Το έργο μετονομάστηκε σε «{new_name}».', '✅')
        st.rerun()

    def save_target(record, original=None, *, project=None, bar_update=None):
        if not utils.supabase:
            st.error('Απαιτείται σύνδεση στη βάση για αποθήκευση.')
            return
        if project is not None and not save_project(project):
            return
        if bar_update:
            from assignment_audit import format_bar_activity
            from assignment_store import AssignmentSaveError
            import periodic_bar_updates

            task, changes, first = bar_update
            try:
                before, after, count, saved = periodic_bar_updates.save(utils.supabase, task, record, changes, first)
            except AssignmentSaveError as exc:
                st.error(str(exc))
                return
            record = {**saved, 'startDate': as_day(saved['startDate'])}
            if before or after:
                after = [{**row, 'date': as_day(row['date'])} for row in after]
                replaced = {row['id'] for row in before + after}
                st.session_state.assignments = [row for row in st.session_state.assignments
                                                if row['id'] not in replaced] + after
                utils.log_activity('ΑΠΟΘΗΚΕΥΣΗ GANTT', 'assignments', format_bar_activity(
                    before, after, st.session_state.employees, st.session_state.projects,
                ), max_length=None)
            message = 'Η περιοδική εργασία αποθηκεύτηκε.'
            if count:
                message += f' Ενημερώθηκαν {count} συνδεδεμένες μπάρες.'
            st.session_state.management_save_notice = (message, '✅')
        else:
            try:
                if original:
                    result = utils.supabase.table('recurring_patterns').update({'notes': record['notes']}).eq(
                        'id', record['id']).eq('notes', original['notes']).execute()
                else:
                    result = utils.supabase.table('recurring_patterns').insert(utils.serialize_dates(record)).execute()
                if not result.data:
                    st.error('Δεν επιβεβαιώθηκε η αποθήκευση. Ανανεώστε τη λίστα και δοκιμάστε ξανά.')
            except Exception as exc:
                st.error(f'Δεν αποθηκεύτηκε η περιοδική εργασία: {exc}')
                result = None
            if project is not None:
                utils.log_activity('ΠΡΟΣΘΗΚΗ', 'projects', project['name'])
            if result is None or not result.data:
                if project is not None:
                    utils.mark_data_changed()
                    utils.touch_app_sync_state()
                    st.info('Το νέο έργο δημιουργήθηκε. Μπορείτε να ξαναδοκιμάσετε την αποθήκευση της εργασίας.')
                return
        records = st.session_state.recurring_patterns
        st.session_state.recurring_patterns = [p for p in records if p['id'] != record['id']] + [record]
        utils.mark_data_changed()
        utils.touch_app_sync_state()
        utils.log_activity('ΠΕΡΙΟΔΙΚΗ ΕΡΓΑΣΙΑ', 'recurring_patterns',
                           f"{project_names.get(record['projectId'], '')} · {json.loads(record['notes'])['name']}")
        if original is None:
            st.session_state.periodic_new_counter = st.session_state.get('periodic_new_counter', 0) + 1
        st.rerun()

    def update_target(task, *, apply_to_bars=False, include_past=False, **changes):
        record = task['record']
        info = json.loads(record['notes'])
        info.update(changes)
        bar_update = None
        if apply_to_bars:
            from periodic_bar_updates import changes_for_bars

            if updates := changes_for_bars(task, info):
                bar_update = (task, updates, None if include_past else today)
        save_target({**record, 'notes': json.dumps(info, ensure_ascii=False)}, record, bar_update=bar_update)

    if st.button('🔄 Ανανέωση μετρητή'):
        st.session_state.last_sync_time = None
        st.rerun()

    if is_admin:
        with st.expander('➕ Νέα περιοδική εργασία'):
            form_key = f"periodic_new_{st.session_state.get('periodic_new_counter', 0)}"
            with st.form(form_key):
                project_id = st.selectbox('Έργο', list(project_names), format_func=project_names.get)
                new_project_name = st.text_input('Όνομα νέου έργου (προαιρετικό)',
                                                 help='Αν υπάρχει το ίδιο όνομα, χρησιμοποιείται το υπάρχον έργο. Η διεύθυνση ξεχωρίζει το κατάστημα.')
                work_fields = _work_fields_inputs()
                name = work_fields['name']
                frequency = st.selectbox('Συχνότητα', list(FREQUENCIES), format_func=FREQUENCIES.get)
                target = st.number_input('Επισκέψεις ανά περίοδο', min_value=1, value=1, step=1)
                minimum, maximum = _spacing_inputs()
                start = st.date_input('Μήνας έναρξης', value=month,
                                      help='Η πρώτη περίοδος ξεκινά την πρώτη ημέρα αυτού του μήνα.')
                defaults_input = _placement_defaults_inputs(active_employee_names, key=f"{form_key}_company")
                if st.form_submit_button('Δημιουργία'):
                    project = None
                    new_project_name = new_project_name.strip()
                    if new_project_name:
                        project_id = project_id_by_name(new_project_name)
                        if project_id is None:
                            project_id = str(uuid.uuid4())
                            project = {'id': project_id, 'name': new_project_name, 'color': '#4a86e8'}
                    if not name:
                        st.error('Συμπληρώστε όνομα εργασίας.')
                    elif project_id is None:
                        st.error('Επιλέξτε ένα έργο ή συμπληρώστε όνομα νέου έργου.')
                    elif maximum and minimum > maximum:
                        st.error('Η ελάχιστη απόσταση πρέπει να είναι έως τη μέγιστη.')
                    elif _task_exists(tasks, project_id, work_fields):
                        st.error('Υπάρχει ήδη αυτή η περιοδική εργασία στο ίδιο έργο και στη διεύθυνση αυτή.')
                    else:
                        try:
                            defaults = _placement_defaults(*defaults_input)
                        except ValueError as exc:
                            st.error(str(exc))
                        else:
                            info = {**work_fields, 'visit_target': int(target),
                                    'period_months': frequency, 'active': True,
                                    'min_gap_days': minimum, 'max_gap_days': maximum,
                                    'placement_defaults': defaults}
                            save_target({'id': str(uuid.uuid4()), 'projectId': project_id, 'type': TARGET_TYPE,
                                         'notes': json.dumps(info, ensure_ascii=False), 'employeeIds': [],
                                         'weekdays': [], 'startDate': start.replace(day=1),
                                         'startTime': '09:00', 'endTime': '17:00', 'arrivalTime': '',
                                         'colorName': 'Προεπιλογή'}, project=project)

    include_inactive = st.checkbox('Εμφάνιση ανενεργών εργασιών')
    for task in tasks:
        if not include_inactive and not task.get('active', True):
            continue
        bounds = period_bounds(task, month)
        if bounds is None:
            continue
        start, end = bounds
        last_day = end - timedelta(days=1)
        visits = count_visits(task, assignments, month)
        count = len(visits)
        adjusted_target = target_for_period(task, bounds)
        exception = period_exception(task, bounds)
        remaining = max(0, adjusted_target - count)
        cols = st.columns([3, 1, 1.5, 1, 2])
        label = task_label(task, project_names)
        cols[0].write(label)
        company = task.get('placement_defaults', {}).get('company')
        company_name = placement_company.COMPANIES.get(company)
        period_label = f"{FREQUENCIES[task['period_months']]} · {start:%d/%m/%Y}–{last_day:%d/%m/%Y}"
        cols[0].caption(f"{period_label} · {company_name}" if company_name else period_label)
        cols[1].metric('Στόχος', adjusted_target)
        if exception:
            cols[0].caption(f"Εξαιρούνται {task['visit_target'] - adjusted_target} από {task['visit_target']} επισκέψεις · "
                            f"{exception['reason']}")
        with cols[2]:
            with st.expander(f'Στο πρόγραμμα · {count}'):
                _render_visit_list(visits, employee_names, section='period')
                previous = previous_month_visits(task, assignments, month)
                previous_start = (month - timedelta(days=1)).replace(day=1)
                st.markdown(f'**Προηγούμενος μήνας · {previous_start:%m/%Y} · {len(previous)}**')
                if previous:
                    _render_visit_list(previous, employee_names, section='previous')
                else:
                    st.caption('Δεν υπάρχουν προγραμματισμένες επισκέψεις για αυτόν τον μήνα.')
        cols[3].metric('Απομένουν', remaining)
        if is_admin and task.get('active', True) and cols[4].button('Προγραμμάτισε', key=f"periodic_add_{task['id']}"):
            prepare_new_placement(task, month)
        if count > adjusted_target:
            st.caption(f"Επισκέψεις πάνω από τον στόχο: {count} από {adjusted_target}")
        if is_admin:
            with st.expander('Εξαίρεση περιόδου · ' + label):
                with st.form(f"periodic_exception_{task['id']}_{start.isoformat()}_{end.isoformat()}"):
                    st.caption(f'Περίοδος {start:%d/%m/%Y}–{last_day:%d/%m/%Y}')
                    waived = st.number_input('Επισκέψεις που εξαιρούνται', min_value=1,
                                             max_value=task['visit_target'], step=1,
                                             value=max(1, task['visit_target'] - adjusted_target))
                    reason = st.text_input('Αιτιολογία', value=exception['reason'] if exception else '')
                    save_exception = st.form_submit_button('Αποθήκευση εξαίρεσης')
                    remove_exception = exception and st.form_submit_button('Αφαίρεση εξαίρεσης')
                    if remove_exception:
                        update_target(task, period_exceptions=updated_exception(task, bounds, 0, ''))
                    elif save_exception:
                        try:
                            exceptions = updated_exception(task, bounds, waived, reason)
                        except ValueError as exc:
                            st.error(str(exc))
                        else:
                            update_target(task, period_exceptions=exceptions)
            with st.expander('✏️ Επεξεργασία · ' + label):
                if project_name := project_names.get(task['project_id']):
                    with st.form('periodic_rename_project_' + task['id']):
                        new_project_name = st.text_input(
                            'Όνομα έργου / πελάτη', value=project_name,
                            help='Με υπάρχον όνομα αλυσίδας, η συγκεκριμένη εργασία συνδέεται με το έργο της αλυσίδας. '
                                 'Ένα νέο όνομα μετονομάζει το τρέχον έργο σε όλη την εφαρμογή.',
                        ).strip()
                        if st.form_submit_button('Αποθήκευση ονόματος έργου'):
                            save_project_name(task, project_name, new_project_name)
                with st.form('periodic_edit_' + task['id']):
                    work_fields = _work_fields_inputs(task)
                    edited_name = work_fields['name']
                    edited_frequency = st.selectbox(
                        'Συχνότητα', list(FREQUENCIES), index=list(FREQUENCIES).index(task['period_months']),
                        format_func=FREQUENCIES.get,
                        help='Αν αλλάξετε συχνότητα, οι περίοδοι υπολογίζονται ξανά από τον αρχικό μήνα έναρξης.',
                    )
                    edited_target = st.number_input('Επισκέψεις ανά περίοδο', min_value=1,
                                                    value=task['visit_target'], step=1)
                    minimum, maximum = _spacing_inputs(task)
                    active = st.checkbox('Ενεργή', value=task.get('active', True))
                    defaults_input = _placement_defaults_inputs(
                        active_employee_names, key=f"periodic_edit_company_{task['id']}",
                        defaults=task.get('placement_defaults'), employee_names=employee_names,
                    )
                    include_past = st.checkbox(
                        'Ενημέρωση μπαρών και για προηγούμενες ημέρες',
                        help='Οι αλλαγές βάρδιας εφαρμόζονται στις ενεργές συνδεδεμένες μπάρες από σήμερα. '
                             'Με αυτή την επιλογή συμπεριλαμβάνονται και οι παλαιότερες.',
                    )
                    if st.form_submit_button('Αποθήκευση ρύθμισης'):
                        if not edited_name:
                            st.error('Συμπληρώστε όνομα εργασίας.')
                        elif maximum and minimum > maximum:
                            st.error('Η ελάχιστη απόσταση πρέπει να είναι έως τη μέγιστη.')
                        elif _task_exists(tasks, task['project_id'], work_fields, exclude_id=task['id']):
                            st.error('Υπάρχει ήδη αυτή η περιοδική εργασία στο ίδιο έργο και στη διεύθυνση αυτή.')
                        else:
                            try:
                                defaults = _placement_defaults(*defaults_input)
                            except ValueError as exc:
                                st.error(str(exc))
                            else:
                                update_target(task, apply_to_bars=True, include_past=include_past,
                                              **work_fields, visit_target=int(edited_target),
                                              period_months=edited_frequency, active=active,
                                              min_gap_days=minimum, max_gap_days=maximum, placement_defaults=defaults)
        st.divider()
    if not tasks:
        st.info('Προσθέστε περιοδική εργασία για να ορίσετε τη συχνότητα και τον στόχο επισκέψεων.')
