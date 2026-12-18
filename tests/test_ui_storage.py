import ast
from copy import deepcopy
from datetime import date
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from assignment_store import AssignmentSaveError, confirmed_result
from test_assignment_policy import row, context

ROOT = Path(__file__).resolve().parents[1]


class State(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
    def __setattr__(self, name, value): self[name] = value


class SessionTests(unittest.TestCase):
    def wrapper(self):
        node = next(n for n in ast.parse((ROOT / 'utils.py').read_text()).body
                    if isinstance(n, ast.FunctionDef) and n.name == 'save_assignment_batch')
        self.state = State(assignments=[row()], projects=[])
        self.history = Mock()
        self.audit = Mock()
        env = {'st': SimpleNamespace(session_state=self.state, error=Mock()),
               'supabase': object(), 'safe_date_parse': date.fromisoformat,
               'add_transaction': self.history, 'mark_data_changed': Mock(),
               'touch_app_sync_state': Mock(), 'log_activity': self.audit}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'utils.py', 'exec'), env)
        return env['save_assignment_batch']

    def test_failure_leaves_session_and_undo_untouched(self):
        save = self.wrapper()
        original = deepcopy(self.state)
        with patch('assignment_store.save_changes', side_effect=AssignmentSaveError('offline')):
            self.assertIsNone(save([row()], [{**row(), 'notes': 'new'}], project={'id': 'p2'}))
        self.assertEqual(self.state.assignments, original['assignments'])
        self.assertEqual(self.state.projects, [])
        self.history.assert_not_called()
        self.audit.assert_not_called()

    def test_success_uses_confirmed_rows_and_updates_undo_once(self):
        save = self.wrapper()
        saved = {**row(), 'notes': 'confirmed', 'updated_at': '2026-11-12T12:00:00Z'}
        with patch('assignment_store.save_changes', return_value={'rows': [saved]}):
            result = save([row()], [{**row(), 'notes': 'confirmed'}])
        self.assertEqual(result[0]['notes'], 'confirmed')
        self.assertEqual(self.state.assignments[0]['updated_at'], saved['updated_at'])
        self.history.assert_called_once()
        self.audit.assert_called_once()
        self.assertIn('Παρατηρήσεις: (κενό) → confirmed', self.audit.call_args.args[2])
        self.assertIsNone(self.audit.call_args.kwargs['max_length'])

    def test_receipt_with_missing_or_wrong_rows_is_not_success(self):
        self.assertFalse(confirmed_result({'request_id': 'r'}, 'r', [row()]))
        self.assertFalse(confirmed_result({'request_id': 'r', 'rows': [{**row(), 'id': 'wrong'}]}, 'r', [row()]))
        self.assertFalse(confirmed_result({'request_id': 'r', 'rows': [{**row(), 'endTime': '13:00'}]}, 'r', [row()]))
        self.assertTrue(confirmed_result({'request_id': 'r', 'rows': [row()]}, 'r', [row()]))


class RecurringFlowTests(unittest.TestCase):
    def setup_flow(self, ok=True, persisted=None):
        self.state = State(recurring_patterns=[{'id': 'series', 'employeeIds': ['e'],
                           'type': 'Εβδομαδιαία', 'startDate': date.today(), 'projectId': 'p',
                           'startTime': '09:00', 'endTime': '12:00'}],
                           assignments=[], assignments_by_date={})
        self.persisted = [] if persisted is None else persisted
        def reindex():
            self.state.assignments_by_date = {}
            for r in self.state.assignments:
                self.state.assignments_by_date.setdefault(r['date'], []).append(r)
        self.utils = SimpleNamespace(supabase=object(), safe_date_parse=lambda d: d if isinstance(d, date) else date.fromisoformat(d),
                                     db_insert=Mock(), mark_data_changed=Mock(), rebuild_schedule_indexes=reindex,
                                     touch_app_sync_state=Mock(), log_activity=Mock(), format_log_details=Mock())
        st = SimpleNamespace(session_state=self.state, warning=Mock())
        spec = importlib.util.spec_from_file_location('recurring_under_test', ROOT / 'recurring_service.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'streamlit': st, 'utils': self.utils}):
            spec.loader.exec_module(module)
        def frontier(client, rid):
            pat = next((p for p in self.state.recurring_patterns if p['id'] == rid), None)
            return deepcopy(pat), max((r['date'] for r in self.persisted if r['recurring_id'] == rid), default=None)
        def save(client, pattern, latest, rows, snapshot):
            if not ok:
                raise AssignmentSaveError('offline')
            if latest != frontier(client, pattern['id'])[1]:
                raise AssignmentSaveError('already extended')
            self.persisted.extend(deepcopy(rows))
            return deepcopy(rows)
        module.recurring_frontier = Mock(side_effect=frontier)
        module.save_recurring_extension = Mock(side_effect=save)
        return module

    def test_rules_failure_does_not_generate_or_write_anything(self):
        module = self.setup_flow()
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(module, 'load_recurring_context', side_effect=RuntimeError('offline')):
            module.auto_extend_recurring_patterns()
        self.assertEqual(self.state.assignments, [])
        module.save_recurring_extension.assert_not_called()
        self.utils.db_insert.assert_not_called()

    def test_insert_failure_does_not_create_local_ghost_rows(self):
        module = self.setup_flow(ok=False)
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(module, 'load_recurring_context', return_value=context()):
            module.auto_extend_recurring_patterns()
        self.assertEqual(self.state.assignments, [])
        self.assertEqual(self.state.assignments_by_date, {})
        self.assertIsNone(self.state.last_sync_time)
        self.utils.db_insert.assert_not_called()

    def test_unavailable_worker_becomes_unstaffed_on_auto_extension(self):
        module = self.setup_flow()
        c = context(rules=[dict(employee_id='e', scope='weekday', weekday=d, kind='unavailable') for d in range(7)])
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(module, 'load_recurring_context', return_value=c):
            module.auto_extend_recurring_patterns()
        self.assertGreater(len(self.state.assignments), 1)
        self.assertTrue(all(r['employeeId'] == '' for r in self.state.assignments))
        self.assertEqual(sum(len(v) for v in self.state.assignments_by_date.values()), len(self.state.assignments))

    def test_automatic_extension_checks_previously_committed_patterns(self):
        module = self.setup_flow()
        self.state.recurring_patterns.append({**self.state.recurring_patterns[0], 'id': 'second'})
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(
            module, 'load_recurring_context', side_effect=lambda *a: context(assignments=deepcopy(self.persisted)),
        ):
            module.auto_extend_recurring_patterns()
        first = [r for r in self.state.assignments if r['recurring_id'] == 'series']
        second = [r for r in self.state.assignments if r['recurring_id'] == 'second']
        self.assertTrue(first and second)
        self.assertTrue(all(r['employeeId'] == 'e' for r in first))
        self.assertTrue(all(r['employeeId'] == '' for r in second))

    def test_automatic_extension_keeps_epiphany_on_the_weekday(self):
        module = self.setup_flow()
        self.state.recurring_patterns[0]['startDate'] = date(2026, 12, 2)
        old = {'recurring_id': 'series', 'date': date(2026, 12, 30)}
        self.state.assignments.append(old)
        self.persisted.append(old)
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(
            module, 'load_recurring_context', return_value=context(),
        ), patch.object(module, 'date', Mock(today=Mock(return_value=date(2027, 1, 4)))):
            module.auto_extend_recurring_patterns()
        module.save_recurring_extension.assert_called_once()
        dates = [row['date'] for row in module.save_recurring_extension.call_args.args[3]]
        self.assertEqual(dates[0], date(2027, 1, 6))
        self.assertTrue(all(day.weekday() == 2 for day in dates))

    def test_stale_second_user_does_not_add_empty_rows_to_existing_occurrences(self):
        first = self.setup_flow()
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(first, 'load_recurring_context', return_value=context()):
            first.auto_extend_recurring_patterns()
        persisted = deepcopy(self.persisted)
        self.assertGreater(len(persisted), 1)
        second = self.setup_flow(persisted=persisted)
        before = deepcopy(persisted)
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(second, 'load_recurring_context') as load:
            second.auto_extend_recurring_patterns()
        self.assertEqual(persisted, before)
        second.save_recurring_extension.assert_not_called()
        load.assert_not_called()
        self.assertEqual(self.state.assignments, [])

    def test_concurrent_winner_does_not_create_local_placeholders_in_losing_session(self):
        module = self.setup_flow()
        def concurrent_winner(client, pattern, latest, proposed, snapshot):
            self.persisted.extend(deepcopy(proposed))
            raise AssignmentSaveError('frontier changed')
        module.save_recurring_extension.side_effect = concurrent_winner
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(module, 'load_recurring_context', return_value=context()):
            module.auto_extend_recurring_patterns()
        self.assertEqual(self.state.assignments, [])
        self.assertIsNone(self.state.last_sync_time)
        module.st.warning.assert_not_called()
        self.utils.touch_app_sync_state.assert_not_called()

    def test_multiple_unavailable_crew_slots_keep_distinct_stable_ids(self):
        module = self.setup_flow()
        self.state.recurring_patterns[0]['employeeIds'] = ['e', 'e2']
        with patch.dict(sys.modules, {'utils': self.utils}), patch.object(module, 'load_recurring_context', return_value=context(employees=[])):
            module.auto_extend_recurring_patterns()
        self.assertTrue(self.state.assignments)
        self.assertTrue(all(not r['employeeId'] for r in self.state.assignments))
        first_date = min(r['date'] for r in self.state.assignments)
        rows = [r for r in self.state.assignments if r['date'] == first_date]
        from assignment_store import recurring_slot_id
        self.assertEqual(len(rows), 2)
        self.assertEqual({r['id'] for r in rows}, {recurring_slot_id('series', first_date, slot) for slot in (0, 1)})
