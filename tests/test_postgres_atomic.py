"""Real rollback/concurrency tests against an isolated PostgreSQL service in CI."""
import json
import os
from pathlib import Path
import threading
import unittest
import uuid

DSN = os.environ.get('TEST_DATABASE_URL')


@unittest.skipUnless(DSN, 'Set TEST_DATABASE_URL to an isolated PostgreSQL test database')
class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        cls.pg = psycopg
        cls.db = psycopg.connect(DSN, autocommit=True)
        cls.db.execute('''
            do $$ begin
                if not exists(select 1 from pg_roles where rolname='anon') then create role anon; end if;
                if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated; end if;
                if not exists(select 1 from pg_roles where rolname='service_role') then create role service_role; end if;
            end $$;
            create table projects(id text primary key, name text, color text);
            create table recurring_patterns(
                id text primary key, "projectId" text references projects(id), type text, notes text, "startDate" date
            );
            create table employees(id text primary key, name text, status text default 'Ενεργός');
            create table leaves(id text primary key, "employeeId" text, "startDate" date, "endDate" date);
            create table assignments(
                id text primary key, "employeeId" text, "projectId" text references projects(id), date date,
                "startTime" text, "endTime" text, "arrivalTime" text,
                "colorName" text, "colorHex" text, notes text,
                is_cancelled boolean default false, cancel_reason text,
                recurring_id text, is_general boolean default false,
                updated_at timestamptz default now(), created_at timestamptz default now(),
                preserved_column text default 'keep me'
            );
            create table deleted_records(id bigserial primary key, table_name text, record_id text, created_at timestamptz default now());
        ''')
        root = Path(__file__).resolve().parents[1]
        cls.db.execute((root / 'sql/employee_availability_rules.sql').read_text())
        cls.db.execute((root / 'sql/atomic_assignment_changes.sql').read_text())
        cls.db.execute((root / 'sql/recurring_common_project_link.sql').read_text())
        cls.db.execute((root / 'sql/save_gantt_daily_availability.sql').read_text())
        cls.db.execute((root / 'sql/rename_project.sql').read_text())
        cls.db.execute((root / 'sql/reassign_periodic_project.sql').read_text())
        cls.db.execute((root / 'sql/periodic_month_delete.sql').read_text())
        cls.db.execute((root / 'sql/gantt_bulk_delete.sql').read_text())
        cls.db.execute((root / 'sql/save_periodic_edit.sql').read_text())
        cls.db.execute((root / 'sql/save_periodic_settings.sql').read_text())
        cls.db.execute((root / 'sql/stadium_tracking.sql').read_text())
        cls.db.execute((root / 'sql/stadium_attendance_absence.sql').read_text())
        cls.db.execute((root / 'sql/prevent_duplicate_assignments.sql').read_text())
        cls.db.execute((root / 'sql/prevent_overlapping_leaves.sql').read_text())
        cls.db.execute((root / 'sql/extend_recurring_series.sql').read_text())
        cls.db.execute((root / 'sql/reconcile_legacy_assignment_duplicates.sql').read_text())
        # Migration must be safe to apply again.
        cls.db.execute((root / 'sql/atomic_assignment_changes.sql').read_text())
        cls.db.execute((root / 'sql/rename_project.sql').read_text())
        cls.db.execute((root / 'sql/reassign_periodic_project.sql').read_text())
        cls.db.execute((root / 'sql/extend_recurring_series.sql').read_text())
        cls.db.execute((root / 'sql/reconcile_legacy_assignment_duplicates.sql').read_text())

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.db.execute('drop trigger if exists injected_failure on assignments')
        self.db.execute('truncate assignments, recurring_patterns, projects, employees, leaves, employee_availability_rules, deleted_records, assignment_write_receipts, stadium_attendance, assignment_duplicate_archive cascade')
        self.db.execute("insert into projects values ('p', 'Project', '#aaa')")
        self.db.execute("insert into employees(id, name) values ('e', 'Employee'), ('e2', 'Second')")
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",notes)
                           values ('a','e','p','2026-11-12','09:00','12:00','old'),
                                  ('b','e2','p','2026-11-12','09:00','12:00','old')''')

    def rows(self):
        return self.db.execute('select to_jsonb(a) from assignments a order by id').fetchall()

    def expected(self):
        return [r[0] for r in self.rows()]

    def proposed(self):
        from assignment_policy import EDIT_FIELDS
        return [{k: v for k, v in r.items() if k in (*EDIT_FIELDS, 'id')} for r in self.expected()]

    def context(self, ids=('e', 'e2')):
        return self.db.execute('select assignment_validation_context(%s::jsonb,%s::date,%s::date)',
                               (json.dumps(ids), '2026-11-11', '2026-11-13')).fetchone()[0]

    def save(self, before, after, project=None, context=None, request=None, db=None):
        conn = db or self.db
        return conn.execute('select save_assignment_changes(%s::uuid,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb)',
                            (request or str(uuid.uuid4()), json.dumps(before), json.dumps(after),
                             json.dumps(project) if project else None, json.dumps(context) if context else None)).fetchone()[0]

    def delete_gantt_bars(self, rows, request=None):
        return self.db.execute('select delete_gantt_bars(%s::uuid,%s::jsonb)',
                               (request or str(uuid.uuid4()), json.dumps(rows))).fetchone()[0]

    def save_daily_availability(self, rows, reason="Ραντεβού", rule=None, request=None):
        return self.db.execute(
            "select save_gantt_daily_availability(%s::uuid,%s,%s::date,%s,%s::jsonb,%s::jsonb)",
            (request or str(uuid.uuid4()), "e", "2026-11-12", reason, json.dumps(rule), json.dumps(rows)),
        ).fetchone()[0]

    def test_daily_availability_releases_only_overlapping_shifts_and_keeps_the_work(self):
        from assignment_policy import validate_changes

        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",is_cancelled)
            values ('overnight','e','p','2026-11-11','22:00','02:00',false),
                   ('midnight','e','p','2026-11-11','20:00','00:00',false),
                   ('next-day','e','p','2026-11-13','10:00','12:00',false),
                   ('cancelled','e','p','2026-11-12','10:00','12:00',true)''')
        before = self.expected()
        reviewed = [row for row in before if row["id"] in {"a", "overnight"}]
        request = str(uuid.uuid4())
        result = self.save_daily_availability(reviewed, request=request)
        self.assertEqual(self.save_daily_availability(reviewed, request=request), result)
        self.assertEqual({row["id"] for row in result["rows"]}, {"a", "overnight"})
        for old, new in zip(before, self.expected()):
            if old["id"] in {"a", "overnight"}:
                self.assertEqual(new, dict(old, employeeId="", updated_at=new["updated_at"]))
            else:
                self.assertEqual(new, old)
        ctx = self.context()
        rule, = ctx["rules"]
        self.assertEqual(rule["note"], "Ραντεβού")
        restored = dict(reviewed[0], id="new-slot")
        self.assertTrue(any("μη διαθεσιμότητα" in problem for problem in validate_changes([], [restored], ctx)))
        self.assertTrue(self.save_daily_availability([], reason=None, rule=rule)["changed"])
        self.assertEqual(self.context()["rules"], [])
        self.assertEqual(self.expected()[0]["employeeId"], "")
        self.assertEqual(self.db.execute("select count(*) from deleted_records").fetchone()[0], 0)

    def test_daily_availability_rejects_stale_review_and_rolls_back_on_failed_release(self):
        before = self.expected()
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime")
                           values ('new-shift','e','p','2026-11-12','15:00','17:00')''')
        with self.assertRaisesRegex(self.pg.Error, 'Daily assignments changed'):
            self.save_daily_availability(before[:1])
        current = self.expected()
        self.db.execute('''create or replace function inject_failure() returns trigger language plpgsql as $$
            begin if new.id='a' then raise exception 'injected failure'; end if; return new; end $$;
            create trigger injected_failure before update on assignments for each row execute function inject_failure();''')
        with self.assertRaisesRegex(self.pg.Error, 'injected failure'):
            self.save_daily_availability([row for row in current if row["employeeId"] == "e"])
        self.assertEqual(self.expected(), current)
        self.assertEqual(self.context()["rules"], [])
        self.assertEqual(self.db.execute('select count(*) from assignment_write_receipts').fetchone()[0], 0)

    def recurring_pattern(self):
        self.db.execute("""insert into recurring_patterns values
            ('series', 'p', 'Εβδομαδιαία', '', '2026-11-12')""")
        return self.db.execute("select to_jsonb(p) from recurring_patterns p where id='series'").fetchone()[0]

    def test_recurring_common_project_link_is_only_presentation_metadata(self):
        pattern = self.recurring_pattern()
        self.db.execute("update assignments set recurring_id='series' where id='a'")
        before = self.expected()
        context = self.context()
        column = Path(__file__).resolve().parents[1] / "sql/recurring_common_project_link.sql"
        self.db.execute(column.read_text())
        link = {"name": "ALTER LIFE ΤΣΙΜΙΣΚΗ", "shift": "Πρωινή", "source_project_id": "p"}
        changed = self.db.execute(
            "update recurring_patterns set common_project_link=%s::jsonb where id='series' returning to_jsonb(recurring_patterns)",
            (json.dumps(link),),
        ).fetchone()[0]
        self.assertEqual(changed, dict(pattern, common_project_link=link))
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.context(), context)

    def extend(self, pattern, latest, rows, context=None, request=None, db=None):
        return (db or self.db).execute(
            "select extend_recurring_series(%s::uuid,%s::jsonb,%s::date,%s::jsonb,%s::jsonb)",
            (request or str(uuid.uuid4()), json.dumps(pattern), latest, json.dumps(rows),
             json.dumps(context) if context else None)).fetchone()[0]

    def recurring_rows(self):
        return self.db.execute("""select id, "employeeId", date::text, is_cancelled
                                   from assignments where recurring_id='series' order by id""").fetchall()

    def recurring_record(self, row_id, worker='', day='2026-11-13'):
        return {'id': row_id, 'employeeId': worker, 'projectId': 'p', 'recurring_id': 'series',
                'date': day, 'startTime': '09:00', 'endTime': '12:00'}

    def test_stale_extension_cannot_add_blank_to_already_staffed_occurrence(self):
        pattern = self.recurring_pattern()
        original = self.expected()
        request = str(uuid.uuid4())
        rows = [self.recurring_record('staffed', 'e')]
        ctx = self.context(('e',))
        saved = self.extend(pattern, None, rows, ctx, request)
        self.assertEqual(self.extend(pattern, None, rows, ctx, request), saved)
        with self.assertRaisesRegex(self.pg.Error, 'already extended'):
            self.extend(pattern, None, [self.recurring_record('extra-empty')])
        self.assertEqual(self.recurring_rows(), [('staffed', 'e', '2026-11-13', False)])
        self.assertEqual([r for r in self.expected() if r['id'] in ('a', 'b')], original)
        self.assertEqual(self.db.execute("select count(*) from deleted_records").fetchone()[0], 0)

    def test_concurrent_empty_series_extensions_only_one_commits(self):
        pattern = self.recurring_pattern()
        barrier = threading.Barrier(2, timeout=5)
        outcomes = []
        def worker(row_id):
            try:
                with self.pg.connect(DSN, autocommit=True) as db:
                    db.execute("set statement_timeout = '10s'")
                    barrier.wait()
                    self.extend(pattern, None, [self.recurring_record(row_id)], db=db)
                outcomes.append('saved')
            except self.pg.errors.SerializationFailure:
                outcomes.append('frontier changed')
            except Exception as exc:
                outcomes.append(type(exc).__name__)
        threads = [threading.Thread(target=worker, args=(row_id,)) for row_id in ('one', 'two')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(outcomes, ['saved', 'frontier changed'])
        self.assertEqual(len(self.recurring_rows()), 1)
        self.assertEqual(self.db.execute("select count(*) from assignment_write_receipts").fetchone()[0], 1)

    def test_extension_preserves_cancelled_frontier_and_distinct_crew_slots(self):
        pattern = self.recurring_pattern()
        self.db.execute("update assignments set recurring_id='series', is_cancelled=true where id='a'")
        before = self.expected()[0]
        rows = [self.recurring_record('one', 'e'), self.recurring_record('two', 'e2'),
                self.recurring_record('vacancy1'), self.recurring_record('vacancy2')]
        self.extend(pattern, '2026-11-12', rows, self.context())
        self.assertEqual(self.expected()[0], before)
        self.assertEqual(len(self.recurring_rows()), 5)
        with self.assertRaisesRegex(self.pg.Error, 'Unexpected recurring extension'):
            self.extend(pattern, '2026-11-13', [self.recurring_record('older')])
        self.assertEqual(len(self.recurring_rows()), 5)

    def test_extension_rejects_changed_pattern_or_availability_snapshot(self):
        pattern = self.recurring_pattern()
        before = self.expected()
        self.db.execute("update recurring_patterns set notes='changed' where id='series'")
        with self.assertRaisesRegex(self.pg.Error, 'series changed'):
            self.extend(pattern, None, [self.recurring_record('new')])
        fresh = self.db.execute("select to_jsonb(p) from recurring_patterns p where id='series'").fetchone()[0]
        ctx = self.context(('e',))
        self.db.execute("insert into leaves values ('new-leave','e','2026-11-13','2026-11-13')")
        with self.assertRaisesRegex(self.pg.Error, 'Availability changed'):
            self.extend(fresh, None, [self.recurring_record('vacancy')], ctx)
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute("select count(*) from assignment_write_receipts").fetchone()[0], 0)
        for role in ('anon', 'authenticated'):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s, 'public.extend_recurring_series(uuid,jsonb,date,jsonb,jsonb)', 'execute')",
                (role,),
            ).fetchone()[0])

    def test_periodic_edit_commits_all_batches_and_can_replay_the_same_write(self):
        self.db.execute('''insert into recurring_patterns values (
            'task', 'p', 'Μηνιαίος στόχος επισκέψεων', '{}', '2026-01-01'
        )''')
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",notes)
            select 'linked-' || n, 'e', 'p', date '2026-12-01' + n, '08:00', '10:00',
                   '[Περιοδική επίσκεψη: YQ==]'
            from generate_series(1, 81) as n''')
        scope = [row for row in self.expected() if row['id'].startswith('linked-')]
        proposed = [{**row, 'is_general': True} for row in self.proposed() if row['id'].startswith('linked-')]
        request = str(uuid.uuid4())
        query = ('select save_periodic_edit(%s::uuid,%s,%s,%s,%s::date,%s::jsonb,%s::jsonb,%s::jsonb,null)')
        params = (request, 'task', '{}', '{"name":"New"}', '2026-12-01',
                  json.dumps(scope), json.dumps([row['id'] for row in scope]), json.dumps(proposed))

        with self.assertRaisesRegex(self.pg.Error, 'Linked assignments changed'):
            self.db.execute(query, (*params[:5], '[]', *params[6:]))
        self.assertEqual(self.db.execute("select notes from recurring_patterns").fetchone()[0], '{}')
        self.assertFalse(any(row.get('is_general') for row in self.expected()))

        result = self.db.execute(query, params).fetchone()[0]
        self.assertEqual(result['pattern']['notes'], '{"name":"New"}')
        self.assertEqual(len(result['rows']), 81)
        self.assertTrue(all(row['is_general'] for row in result['rows']))
        self.assertEqual(self.db.execute(query, params).fetchone()[0], result)
        for role in ('anon', 'authenticated'):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s, 'public.save_periodic_edit(uuid,text,text,text,date,jsonb,jsonb,jsonb,jsonb)', 'execute')",
                (role,),
            ).fetchone()[0])

    def test_periodic_edit_validates_and_replaces_the_crew_in_the_same_write(self):
        self.db.execute('''insert into recurring_patterns values (
            'task', 'p', 'Μηνιαίος στόχος επισκέψεων', '{}', '2026-01-01'
        )''')
        self.db.execute("insert into employees(id,name) values ('e3','Third')")
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]'")
        before = self.expected()
        retained = {**self.proposed()[1], 'startTime': '10:00', 'endTime': '13:00'}
        new = {**retained, 'id': 'new', 'employeeId': 'e3'}
        query = ('select save_periodic_edit(%s::uuid,%s,%s,%s,%s::date,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb)')
        params = (str(uuid.uuid4()), 'task', '{}', '{"name":"New"}', '2026-01-01',
                  json.dumps(before), '["a","b"]', json.dumps([retained, new]))
        with self.assertRaisesRegex(self.pg.Error, 'Missing validation scope'):
            self.db.execute(query, (*params, None))
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute("select notes from recurring_patterns").fetchone()[0], '{}')

        result = self.db.execute(query, (*params, json.dumps(self.context(ids=('e2', 'e3'))))).fetchone()[0]
        self.assertEqual(result['deleted_ids'], ['a'])
        self.assertEqual({(row['id'], row['employeeId'], row['startTime']) for row in result['rows']},
                         {('b', 'e2', '10:00'), ('new', 'e3', '10:00')})
        self.assertEqual(self.db.execute("select record_id from deleted_records").fetchone()[0], 'a')

    def test_periodic_edit_rolls_back_bars_if_task_update_fails(self):
        self.db.execute('''insert into recurring_patterns values (
            'task', 'p', 'Μηνιαίος στόχος επισκέψεων', '{}', '2026-01-01'
        )''')
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]' where id='a'")
        self.db.execute("alter table recurring_patterns add constraint reject_periodic_edit check (notes = '{}')")
        try:
            before = self.expected()[:1]
            proposed = [{**self.proposed()[0], 'is_general': True}]
            with self.assertRaises(self.pg.errors.CheckViolation):
                self.db.execute(
                    'select save_periodic_edit(%s::uuid,%s,%s,%s,%s::date,%s::jsonb,%s::jsonb,%s::jsonb,null)',
                    (str(uuid.uuid4()), 'task', '{}', '{"name":"New"}', '2026-01-01',
                     json.dumps(before), '["a"]', json.dumps(proposed)),
                )
            self.assertEqual(self.expected()[:1], before)
            self.assertEqual(self.db.execute("select count(*) from assignment_write_receipts").fetchone()[0], 0)
        finally:
            self.db.execute("alter table recurring_patterns drop constraint reject_periodic_edit")

    def test_periodic_location_reassigns_linked_bars_to_existing_chain_atomically(self):
        self.db.execute("insert into projects values ('chain', 'EVEREST', '#bbb')")
        task_notes = json.dumps({'name': 'Υαλοπίνακες', 'address': 'Εγνατία 10'}, ensure_ascii=False)
        duplicate = json.dumps({'name': 'Υαλοπίνακες', 'address': 'εγνατία 10'}, ensure_ascii=False)
        self.db.execute('''insert into recurring_patterns values
            ('source', 'p', 'Μηνιαίος στόχος επισκέψεων', %s, '2026-01-01'),
            ('existing', 'chain', 'Μηνιαίος στόχος επισκέψεων', %s, '2026-01-01')''', (task_notes, duplicate))
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]'")
        self.db.execute("update assignments set is_cancelled=true, cancel_reason='Rain' where id='a'")
        scope = [{'id': row['id'], 'notes': row['notes']} for row in self.expected()]
        query = ('select reassign_periodic_project(%s::uuid,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)')
        request = str(uuid.uuid4())
        params = (request, 'source', 'p', task_notes, 'chain', 'EVEREST', json.dumps(scope), '["a"]')
        before = self.expected()
        for name, address in (
            ('Υαλοπίνακες', 'εγνατία 10'),
            ('ΥΑΛΟΠΊΝΑΚΕΣ', 'ΕΓΝΑΤΊΑ 10'),
            ('υαλοπίνακεσ', '  εγνατία   10  '),
        ):
            with self.subTest(name=name, address=address):
                self.db.execute("update recurring_patterns set notes=%s where id='existing'",
                                (json.dumps({'name': name, 'address': address}, ensure_ascii=False),))
                with self.assertRaisesRegex(self.pg.errors.UniqueViolation, 'already exists at this address'):
                    self.db.execute(query, params)
                self.assertEqual(self.expected(), before)
                self.assertEqual(self.db.execute(
                    "select \"projectId\", notes from recurring_patterns where id='source'"
                ).fetchone(), ('p', task_notes))
                self.assertEqual(self.db.execute("select count(*) from assignment_write_receipts").fetchone()[0], 0)
        self.db.execute("update recurring_patterns set notes=%s where id='existing'",
                        (json.dumps({'name': 'Υαλοπίνακες', 'address': 'Τσιμισκή 20'}),))
        with self.assertRaisesRegex(self.pg.Error, 'Linked assignments changed'):
            self.db.execute(query, (*params[:6], '[]', params[7]))

        result = self.db.execute(query, params).fetchone()[0]
        self.assertEqual(result['pattern']['projectId'], 'chain')
        self.assertEqual(result['pattern']['notes'], task_notes)
        self.assertEqual(result['ids'], ['a'])
        first, second = self.expected()
        self.assertEqual((first['projectId'], first['is_cancelled'], first['cancel_reason']), ('chain', True, 'Rain'))
        self.assertEqual(second['projectId'], 'p')
        self.assertEqual(self.db.execute("select name from projects where id='p'").fetchone()[0], 'Project')
        self.assertEqual(self.db.execute(query, params).fetchone()[0], result)
        for role in ('anon', 'authenticated'):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s, 'public.reassign_periodic_project(uuid,text,text,text,text,text,jsonb,jsonb)', 'execute')",
                (role,),
            ).fetchone()[0])

    def test_periodic_settings_save_chain_and_bar_edits_together_or_roll_back(self):
        self.db.execute("insert into projects values ('chain', 'EVEREST', '#bbb')")
        original = json.dumps({'name': 'Υαλοπίνακες', 'address': 'Εγνατία 10'}, ensure_ascii=False)
        duplicate = json.dumps({'name': 'ΥΑΛΟΠΊΝΑΚΕΣ', 'address': 'εγνατία 10'}, ensure_ascii=False)
        changed = json.dumps({'name': 'Υαλοπίνακες', 'address': 'Εγνατία 11'}, ensure_ascii=False)
        self.db.execute('''insert into recurring_patterns values
            ('source', 'p', 'Μηνιαίος στόχος επισκέψεων', %s, '2026-01-01'),
            ('existing', 'chain', 'Μηνιαίος στόχος επισκέψεων', %s, '2026-01-01')''', (original, duplicate))
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]'")
        self.db.execute("update assignments set is_cancelled=true, cancel_reason='Rain' where id='a'")
        before = self.expected()
        proposed = next(row for row in self.proposed() if row['id'] == 'b')
        proposed.update(colorName='Μωβ', colorHex='#8864bb')
        bar_edit = {'from': None, 'scope': [before[1]], 'ids': ['b'], 'records': [proposed], 'context': None}
        project_change = {
            'kind': 'reassign', 'target_id': 'chain', 'target_name': 'EVEREST', 'ids': ['a', 'b'],
            'scope': [{'id': row['id'], 'notes': row['notes']} for row in before],
        }
        query = ('select save_periodic_settings(%s::uuid,%s,%s,%s,%s,%s::jsonb,%s::jsonb)')
        payload = (json.dumps(bar_edit), json.dumps(project_change))
        request = str(uuid.uuid4())
        with self.assertRaisesRegex(self.pg.errors.UniqueViolation, 'already exists at this address'):
            self.db.execute(query, (request, 'source', 'p', original, original, *payload))
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute("select notes from recurring_patterns where id='source'").fetchone()[0], original)
        self.assertEqual(self.db.execute('select count(*) from assignment_write_receipts').fetchone()[0], 0)

        args = (request, 'source', 'p', original, changed, *payload)
        result = self.db.execute(query, args).fetchone()[0]
        self.assertEqual(result['pattern']['projectId'], 'chain')
        self.assertEqual(result['pattern']['notes'], changed)
        self.assertEqual(result['moved_ids'], ['a', 'b'])
        self.assertEqual(result['rows'][0]['projectId'], 'chain')
        self.assertEqual(result['rows'][0]['colorName'], 'Μωβ')
        self.assertEqual(self.expected()[0]['cancel_reason'], 'Rain')
        self.assertEqual(self.db.execute(query, args).fetchone()[0], result)

        renamed_notes = json.dumps({**json.loads(changed), 'description': 'Outside windows'})
        renamed = self.db.execute(query, (
            str(uuid.uuid4()), 'source', 'chain', changed, renamed_notes, None,
            json.dumps({'kind': 'rename', 'old_name': 'EVEREST', 'new_name': 'GOODYS'}),
        )).fetchone()[0]
        self.assertEqual(renamed['pattern']['notes'], renamed_notes)
        self.assertEqual(renamed['project']['name'], 'GOODYS')

    def test_project_rename_preserves_ids_and_rejects_duplicate_or_stale_names(self):
        self.db.execute("insert into projects values ('other', 'ΥΦΑΝΤΗΣ', '#fff')")
        before = self.expected()
        for existing, new in (
            ('ΥΦΑΝΤΗΣ', ' υφαντης '),
            ('ΥΦΑΝΤΗΣ', 'υφαντησ'),
            ('ΆΛΦΑ ΑΒΕΕ', 'άλφα αβεε'),
            ('EVEREST ΕΓΝΑΤΊΑ', 'everest εγνατία'),
        ):
            with self.subTest(existing=existing, new=new):
                self.db.execute("update projects set name=%s where id='other'", (existing,))
                with self.assertRaisesRegex(self.pg.errors.UniqueViolation, 'Project name already exists'):
                    self.db.execute("select rename_project('p', 'Project', %s)", (new,))
                self.assertEqual(self.db.execute("select name from projects where id='p'").fetchone()[0], 'Project')
                self.assertEqual(self.expected(), before)
        with self.assertRaises(self.pg.errors.NoDataFound):
            self.db.execute("select rename_project('p', 'Old name', 'GOODYS')")
        result = self.db.execute("select rename_project('p', 'Project', ' GOODYS ')").fetchone()[0]
        self.assertEqual(result, {'id': 'p', 'name': 'GOODYS', 'color': '#aaa'})
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute("select count(*) from projects").fetchone()[0], 2)
        for role in ('anon', 'authenticated'):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s, 'public.rename_project(text,text,text)', 'execute')", (role,)
            ).fetchone()[0])

    def test_linked_transfer_keeps_original_cancellation_and_writes_both_links(self):
        self.db.execute("update assignments set is_cancelled=true, cancel_reason='Rain' where id='a'")
        before = self.expected()[:1]
        source = self.proposed()[0]
        source["visit_link"] = {"id": "old-visit", "transfer_to": "new-visit"}
        child = {
            **source, "id": "new", "date": "2026-11-13", "is_cancelled": False, "cancel_reason": "",
            "visit_link": {"id": "new-visit", "parent": "old-visit"},
        }
        with self.assertRaisesRegex(self.pg.Error, 'Missing validation scope'):
            self.save(before, [source, child])
        self.assertEqual(self.expected()[:1], before)

        saved = self.save(before, [source, child], context=self.context())["rows"]
        self.assertTrue(saved[0]["is_cancelled"])
        self.assertEqual(saved[0]["cancel_reason"], "Rain")
        self.assertEqual(saved[0]["date"], before[0]["date"])
        self.assertEqual(saved[0]["visit_link"], source["visit_link"])
        self.assertEqual(saved[1]["visit_link"], child["visit_link"])

    def test_linked_transfer_cancels_active_source_only_if_new_bar_is_saved(self):
        from datetime import date
        from assignment_store import serial
        from gantt_bar_identity import bar_fields
        from placement_links import plan

        before = self.expected()[:1]
        source = self.proposed()[0]
        group = bar_fields(source, date.fromisoformat(source["date"]), {"name": "Project"})
        proposed, child_id = plan(
            [source], group, "transfer", date(2026, 11, 13), "09:00", "12:00",
            "", ["e"], "Rescheduled", "office",
        )
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime")
                           values ('duplicate','e','p','2026-11-13','09:00','12:00')''')
        with self.assertRaises(self.pg.errors.UniqueViolation):
            self.save(before, serial(proposed), context=self.context())
        self.assertEqual(self.expected()[:1], before)

        self.db.execute("delete from assignments where id='duplicate'")
        result = self.save(before, serial(proposed), context=self.context())
        self.assertEqual(result["deleted_ids"], [])
        rows = {row["id"]: row for row in result["rows"]}
        self.assertEqual(rows["a"]["date"], "2026-11-12")
        self.assertEqual(rows["a"]["notes"], "old")
        self.assertTrue(rows["a"]["is_cancelled"])
        self.assertFalse(rows[child_id]["is_cancelled"])
        self.assertEqual(rows["a"]["visit_link"]["transfer_to"], rows[child_id]["visit_link"]["id"])

    def test_bulk_delete_only_reviewed_rows_with_single_receipt(self):
        expected = self.expected()
        request = str(uuid.uuid4())
        self.db.execute("insert into assignments(id) values ('unselected')")
        result = self.delete_gantt_bars(expected, request)
        self.assertEqual(result, {"request_id": request, "deleted_ids": ["a", "b"], "rows": []})
        self.assertEqual(self.delete_gantt_bars(expected, request), result)
        self.assertEqual(self.db.execute("select id from assignments").fetchall(), [("unselected",)])
        self.assertEqual(self.db.execute("select record_id from deleted_records order by 1").fetchall(), [("a",), ("b",)])
        with self.assertRaisesRegex(self.pg.Error, 'reused'):
            self.delete_gantt_bars(expected[:1], request)

    def test_bulk_delete_rejects_stale_incomplete_and_duplicate_requests(self):
        expected = self.expected()
        self.db.execute("update assignments set notes='new' where id='b'")
        for preview in (expected, [], [expected[0], expected[0]], [expected[0], {"id": "missing"}]):
            with self.assertRaises(self.pg.Error):
                self.delete_gantt_bars(preview)
        self.assertEqual(self.db.execute("select id from assignments order by 1").fetchall(), [("a",), ("b",)])
        self.assertEqual(self.db.execute("select count(*) from deleted_records").fetchone()[0], 0)
        self.assertEqual(self.db.execute("select count(*) from assignment_write_receipts").fetchone()[0], 0)
        for role in ("anon", "authenticated"):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s, 'public.delete_gantt_bars(uuid,jsonb)', 'execute')", (role,)
            ).fetchone()[0])

    def periodic_month_rows(self):
        return [row[0] for row in self.db.execute(
            """select to_jsonb(a) from assignments a
               where date >= date '2026-11-01' and date < date '2026-12-01'
               and notes like '%[Περιοδική επίσκεψη:%' order by id"""
        )]

    def delete_periodic_month(self, expected, ids, request=None):
        return self.db.execute('select delete_periodic_month(%s::uuid,%s::date,%s::jsonb,%s::jsonb)',
                               (request or str(uuid.uuid4()), '2026-11-01',
                                json.dumps(expected), json.dumps(ids))).fetchone()[0]

    def test_periodic_month_deletion_scope_and_retry(self):
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]' where id='a'")
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",notes)
                           values ('dec','e','p','2026-12-12','09:00','12:00','[Περιοδική επίσκεψη: YQ==]')''')
        expected = self.periodic_month_rows()
        for unrelated in ('b', 'dec'):
            with self.assertRaisesRegex(self.pg.Error, 'confirmed assignment IDs'):
                self.delete_periodic_month(expected, [unrelated])
        request = str(uuid.uuid4())
        result = self.delete_periodic_month(expected, ['a'], request)
        self.assertEqual(result['deleted_ids'], ['a'])
        self.assertEqual(self.delete_periodic_month(expected, ['a'], request), result)
        self.assertEqual(self.db.execute('select id from assignments order by id').fetchall(), [('b',), ('dec',)])
        self.assertEqual(self.db.execute('select record_id from deleted_records').fetchall(), [('a',)])

    def test_periodic_month_deletion_refuses_stale_preview_and_rolls_back(self):
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: YQ==]' where id='a'")
        expected = self.periodic_month_rows()
        self.db.execute("update assignments set notes='[Περιοδική επίσκεψη: Yg==]' where id='b'")
        with self.assertRaisesRegex(self.pg.Error, 'preview is outdated'):
            self.delete_periodic_month(expected, ['a'])
        expected = self.periodic_month_rows()
        with self.assertRaisesRegex(self.pg.Error, 'confirmed assignment IDs'):
            self.delete_periodic_month(expected, ['a', 'unknown'])
        self.assertEqual(self.db.execute('select id from assignments order by id').fetchall(), [('a',), ('b',)])
        self.assertEqual(self.db.execute('select count(*) from deleted_records').fetchone()[0], 0)

    def test_stadium_attendance_and_assignment_hours_commit_together(self):
        from datetime import date, time
        import placement_hours
        import stadium_tracking as tracking

        originals = self.expected()
        entries = [
            tracking.attendance_payload(
                dict(row, date=date.fromisoformat(row['date'])), 'Εργαζόμενος',
                time(23, 30), time(2), 30, 'Χώρος', '', {},
            )
            for row in originals
        ]
        query = 'select public.record_stadium_attendance(%s::jsonb)'
        stale = dict(entries[1], expected=dict(entries[1]['expected'], notes='stale'))
        with self.assertRaisesRegex(self.pg.Error, 'Stale or cancelled assignment'):
            self.db.execute(query, (json.dumps([entries[0], stale]),))
        self.assertEqual(self.expected(), originals)
        self.assertEqual(self.db.execute('select count(*) from stadium_attendance').fetchone()[0], 0)

        self.assertEqual(self.db.execute(query, (json.dumps(entries),)).fetchone()[0], 2)
        saved = self.db.execute(
            'select assignment_id, worked_minutes from stadium_attendance order by assignment_id'
        ).fetchall()
        self.assertEqual(saved, [('a', 120), ('b', 120)])
        self.assertTrue(all(placement_hours.counted_hours(row) == 2 for row in self.expected()))
        with self.assertRaisesRegex(self.pg.Error, 'Stale or cancelled assignment'):
            self.db.execute(query, (json.dumps(entries),))
        self.assertEqual(self.db.execute('select count(*) from stadium_attendance').fetchone()[0], 2)

    def test_stadium_absence_removes_presence_and_can_be_reversed(self):
        from datetime import date, time
        import placement_hours
        import stadium_tracking as tracking

        query = 'select public.record_stadium_attendance(%s::jsonb)'

        def payload(did_work):
            row = self.expected()[0]
            saved_at = self.db.execute(
                "select updated_at::text from stadium_attendance where assignment_id='a'"
            ).fetchone()
            return tracking.attendance_payload(
                dict(row, date=date.fromisoformat(row['date'])), 'Εργαζόμενος',
                time(9), time(12), 0, '', '', dict(updated_at=saved_at[0]) if saved_at else {},
                did_work=did_work,
            )

        def record(entry):
            return self.db.execute(query, (json.dumps([entry]),)).fetchone()[0]

        legacy = payload(True)
        del legacy['did_work']
        self.assertEqual(record(legacy), 1)
        self.assertEqual(record(payload(False)), 1)
        self.assertEqual(self.db.execute(
            "select did_work, arrival, departure, worked_minutes from stadium_attendance where assignment_id='a'"
        ).fetchone(), (False, None, None, 0))
        row = self.expected()[0]
        self.assertEqual(placement_hours.counted_hours(row), 0)
        self.assertEqual((row['id'], row['employeeId'], row['startTime'], row['endTime']), ('a', 'e', '09:00', '12:00'))
        self.assertEqual(record(payload(True)), 1)
        self.assertEqual(placement_hours.counted_hours(self.expected()[0]), 3)

    def test_stadium_can_add_worker_to_existing_bar_then_record_their_attendance(self):
        from datetime import date, time
        from assignment_policy import EDIT_FIELDS, validate_changes
        import stadium_tracking as tracking

        self.db.execute("insert into employees(id, name) values ('e3', 'Third')")
        existing = self.expected()
        bar = {"AssignmentIds": [row["id"] for row in existing]}
        before, after = tracking.plan_attendance_staff(existing, bar, "e3")
        context = self.context(("e3",))
        self.assertEqual(validate_changes(before, after, context), [])
        proposed = [{k: v for k, v in row.items() if k in (*EDIT_FIELDS, "id")} for row in after]
        result = self.save(before, proposed, context=context)
        self.assertEqual(result["deleted_ids"], [])
        self.assertEqual({row["employeeId"] for row in result["rows"]}, {"e", "e2", "e3"})
        saved = next(row for row in result["rows"] if row["employeeId"] == "e3")
        self.assertEqual((saved["projectId"], saved["startTime"], saved["endTime"]), ("p", "09:00", "12:00"))
        self.assertEqual(self.db.execute("select count(*) from stadium_attendance").fetchone()[0], 0)
        payload = tracking.attendance_payload(dict(saved, date=date.fromisoformat(saved["date"])),
                                              "Third", time(9), time(12), 15, "", "", {})
        self.assertEqual(self.db.execute("select public.record_stadium_attendance(%s::jsonb)",
                                         (json.dumps([payload]),)).fetchone()[0], 1)
        self.assertEqual(self.db.execute("select assignment_id, employee_id, worked_minutes from stadium_attendance").fetchall(),
                         [(saved["id"], "e3", 165)])

    def test_group_update_preserves_ids_and_unedited_columns(self):
        before, after = self.expected(), self.proposed()
        for r in after: r['notes'] = 'changed'
        result = self.save(before, after)
        self.assertEqual([r['id'] for r in result['rows']], ['a', 'b'])
        self.assertTrue(all(r['notes'] == 'changed' and r['preserved_column'] == 'keep me' for r in result['rows']))
        self.assertEqual(result['rows'][0]['created_at'], before[0]['created_at'])
        self.assertNotEqual(result['rows'][0]['updated_at'], before[0]['updated_at'])

    def test_optional_contacts_round_trip_and_clear_with_existing_schema(self):
        from placement_roles import combine_notes, split_notes, normalize
        contacts = {'transfer_driver': 'Νίκος', 'return_driver': 'Γιάννης', 'supervisor': 'Ελένη'}
        before, after = self.expected(), self.proposed()
        for record in after:
            record['notes'] = combine_notes('Κλειδιά [Άδεια: Μαρία]', contacts)
        self.save(before, after)
        for record in self.expected():
            self.assertEqual(split_notes(record['notes']), ('Κλειδιά [Άδεια: Μαρία]', contacts))
        before, after = self.expected(), self.proposed()
        for record in after:
            record['notes'] = combine_notes(record['notes'], {})
        self.save(before, after)
        self.assertEqual([r['employeeId'] for r in self.expected()], ['e', 'e2'])
        for record in self.expected():
            self.assertEqual(split_notes(record['notes']), ('Κλειδιά [Άδεια: Μαρία]', normalize()))

    def test_second_row_failure_rolls_back_first_and_project(self):
        before, after = self.expected(), self.proposed()
        self.db.execute('''create or replace function inject_failure() returns trigger language plpgsql as $$
            begin if new.id='b' then raise exception 'injected failure'; end if; return new; end $$;
            create trigger injected_failure before update on assignments for each row execute function inject_failure();''')
        for r in after: r.update(notes='changed', projectId='newp')
        with self.assertRaises(self.pg.Error):
            self.save(before, after, project={'id': 'newp', 'name': 'New', 'color': '#fff'})
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute("select count(*) from projects where id='newp'").fetchone()[0], 0)
        self.assertEqual(self.db.execute('select count(*) from assignment_write_receipts').fetchone()[0], 0)

    def test_address_phone_update_and_clear_preserve_contacts_and_workers(self):
        import placement_details
        import placement_roles
        values = {'address': 'Εγνατία 10 [2ος]', 'contact_phone': '+30 02310 123456'}
        before, after = self.expected(), self.proposed()
        for record in after:
            record['notes'] = placement_details.combine_notes(
                placement_roles.combine_notes('Κλειδιά', {'supervisor': 'Σοφία'}), values)
        self.save(before, after)
        self.assertTrue(all(placement_details.split_notes(r['notes'])[1] == values for r in self.expected()))
        before, after = self.expected(), self.proposed()
        for record in after:
            record['notes'] = placement_details.combine_notes(record['notes'], {})
        self.save(before, after)
        self.assertEqual([r['employeeId'] for r in self.expected()], ['e', 'e2'])
        for record in self.expected():
            self.assertEqual(record['projectId'], 'p')
            self.assertFalse(any(placement_details.split_notes(record['notes'])[1].values()))
            self.assertEqual(placement_roles.split_notes(record['notes'])[1]['supervisor'], 'Σοφία')

    def test_changed_original_rejects_entire_group(self):
        before, after = self.expected(), self.proposed()
        self.db.execute("update assignments set notes='other user' where id='b'")
        after[0]['notes'] = 'changed'
        with self.assertRaisesRegex(self.pg.Error, 'Stale assignment'): self.save(before, after)
        self.assertEqual(self.expected()[0]['notes'], 'old')

    def test_missing_original_rejects(self):
        before, after = self.expected(), self.proposed()
        self.db.execute("delete from assignments where id='b'")
        with self.assertRaisesRegex(self.pg.Error, 'removed'): self.save(before, after)

    def test_remove_and_add_worker_logs_deletion_atomically(self):
        before, after, ctx = self.expected(), self.proposed(), self.context()
        after[1]['id'] = 'new'
        result = self.save(before, after, context=ctx)
        self.assertEqual(result['deleted_ids'], ['b'])
        self.assertEqual(self.db.execute('select record_id from deleted_records').fetchall(), [('b',)])
        self.assertEqual([r['id'] for r in result['rows']], ['a', 'new'])

    def test_insert_failure_retains_original_workers(self):
        before, after, ctx = self.expected(), self.proposed(), self.context()
        after[1].update(id='new', projectId='missing')
        with self.assertRaises(self.pg.Error): self.save(before, after, context=ctx)
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.db.execute('select count(*) from deleted_records').fetchone()[0], 0)

    def test_receipt_replay_is_idempotent_and_readable(self):
        before, after, request = self.expected(), self.proposed(), str(uuid.uuid4())
        after[0]['notes'] = 'new'
        result = self.save(before, after, request=request)
        self.assertEqual(self.save(before, after, request=request), result)
        self.assertEqual(self.db.execute('select assignment_write_result(%s::uuid)', (request,)).fetchone()[0], result)
        self.assertEqual(self.db.execute('select count(*) from assignment_write_receipts').fetchone()[0], 1)
        after[0]['notes'] = 'different'
        with self.assertRaisesRegex(self.pg.Error, 'reused'): self.save(before, after, request=request)

    def test_reactivation_requires_context(self):
        self.db.execute('update assignments set is_cancelled=true')
        before, after = self.expected(), self.proposed()
        after[0]['is_cancelled'] = False
        with self.assertRaisesRegex(self.pg.Error, 'validation scope'): self.save(before, after)

    def test_new_leave_rule_employee_or_assignment_invalidates_snapshot(self):
        mutations = [
            "insert into leaves values ('l', 'e', '2026-11-12', '2026-11-12')",
            "insert into employee_availability_rules(employee_id, scope, rule_date, kind) values ('e','date','2026-11-12','unavailable')",
            "update employees set status='Ανενεργός' where id='e'",
            '''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime") values ('c','e','p','2026-11-12','11:00','13:00')''',
        ]
        for sql in mutations:
            with self.subTest(sql=sql):
                before, after, ctx = self.expected(), self.proposed(), self.context()
                after[0]['endTime'] = '14:00'
                self.db.execute(sql)
                with self.assertRaisesRegex(self.pg.Error, 'Availability changed'): self.save(before, after, context=ctx)
                self.assertEqual(self.expected()[0]['endTime'], '12:00')

    def test_two_concurrent_edits_only_one_commits(self):
        before, proposed = self.expected(), self.proposed()
        barrier = threading.Barrier(2)
        results = []
        def worker(note):
            with self.pg.connect(DSN, autocommit=True) as db:
                after = [{**r, 'notes': note} for r in proposed]
                barrier.wait(timeout=5)
                try:
                    self.save(before, after, db=db)
                    results.append('saved')
                except self.pg.Error:
                    results.append('rejected')
        threads = [threading.Thread(target=worker, args=(note,)) for note in ('first', 'second')]
        for t in threads: t.start()
        for t in threads: t.join(timeout=10)
        self.assertEqual(sorted(results), ['rejected', 'saved'])
        self.assertEqual(len({r['notes'] for r in self.expected()}), 1)

    def test_context_not_truncated_at_rest_page_size(self):
        self.db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime")
                           select 'x'||n,'e','p','2026-11-12',
                               to_char(timestamp '2026-11-12' + make_interval(mins => n), 'HH24:MI'),
                               to_char(timestamp '2026-11-12' + make_interval(mins => n + 1), 'HH24:MI')
                           from generate_series(1,1200) n''')
        self.assertEqual(len(self.context()['assignments']), 1202)

    def test_leave_overlap_rejects_a_shared_day_in_an_insert_or_an_edit(self):
        insert = 'insert into leaves(id,"employeeId","startDate","endDate") values (%s,%s,%s,%s)'
        self.db.execute(insert, ('first', 'e', '2026-12-07', '2026-12-08'))
        self.db.execute(insert, ('adjacent', 'e', '2026-12-09', '2026-12-10'))
        self.db.execute(insert, ('other', 'e2', '2026-12-07', '2026-12-08'))
        self.db.execute('update leaves set "endDate"="endDate" where id=\'first\'')
        with self.assertRaises(self.pg.errors.ExclusionViolation):
            self.db.execute(insert, ('overlap', 'e', '2026-12-06', '2026-12-07'))
        with self.assertRaises(self.pg.errors.ExclusionViolation):
            self.db.execute('update leaves set "endDate"=\'2026-12-09\' where id=\'first\'')

    def test_concurrent_overlapping_leaves_cannot_both_be_inserted(self):
        barrier = threading.Barrier(2)
        results = []

        def worker(leave_id, start, end):
            with self.pg.connect(DSN, autocommit=True) as db:
                barrier.wait(timeout=5)
                try:
                    db.execute('insert into leaves(id,"employeeId","startDate","endDate") values (%s,%s,%s,%s)',
                               (leave_id, 'e', start, end))
                    results.append('saved')
                except self.pg.errors.ExclusionViolation:
                    results.append('rejected')

        threads = [
            threading.Thread(target=worker, args=('first', '2026-12-07', '2026-12-08')),
            threading.Thread(target=worker, args=('second', '2026-12-08', '2026-12-09')),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(sorted(results), ['rejected', 'saved'])
        self.assertEqual(self.db.execute("select count(*) from leaves").fetchone()[0], 1)

    def legacy_copy(self, original_id, new_id, **changes):
        # Only the isolated fixture simulates rows created before the guard.
        self.db.execute("alter table assignments disable trigger assignments_no_duplicate_active_slot")
        try:
            self.db.execute("""
                insert into assignments select r.*
                from assignments a cross join lateral jsonb_populate_record(
                    null::assignments, to_jsonb(a) || %s::jsonb) r
                where a.id=%s""", (json.dumps({'id': new_id, **changes}), original_id))
        finally:
            self.db.execute("alter table assignments enable trigger assignments_no_duplicate_active_slot")

    def repair_preview(self):
        return self.db.execute("select reconcile_legacy_assignment_duplicates()").fetchone()[0]

    def repair_apply(self, preview):
        return self.db.execute("select reconcile_legacy_assignment_duplicates(true,%s)",
                               (preview['digest'],)).fetchone()[0]

    def archive_rows(self):
        return self.db.execute("""select assignment_id, kept_assignment_id, removed_from_active_schedule, original_row
                                  from assignment_duplicate_archive order by assignment_id""").fetchall()

    def test_legacy_duplicate_repair_preserves_a_two_worker_bar_and_all_notes(self):
        from placement_hours import counted_hours
        from maintenance import duplicate_active_slots
        self.db.execute("update assignments set notes='', recurring_id='series', updated_at='2026-09-15T13:28:00Z'")
        self.legacy_copy('a', 'a-note', notes='Σημείωση Α', updated_at='2026-09-15T14:11:00Z')
        self.legacy_copy('b', 'b-note', notes='Σημείωση Β', updated_at='2026-09-15T14:11:00Z')
        before = self.expected()
        self.assertEqual(len(duplicate_active_slots(before)), 2)
        preview = self.repair_preview()
        self.assertEqual((preview['duplicate_groups'], preview['safe_groups'], preview['would_remove']), (2,2,2))
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.archive_rows(), [])
        result = self.repair_apply(preview)
        self.assertEqual((result['removed'], result['archived'], result['needs_review']), (2,4,0))
        after = self.expected()
        self.assertEqual([(r['id'],r['employeeId'],r['notes'],r['recurring_id']) for r in after],
                         [('a-note','e','Σημείωση Α','series'),('b-note','e2','Σημείωση Β','series')])
        self.assertEqual(sum(counted_hours(r) for r in after), 6)
        self.assertEqual(duplicate_active_slots(after), [])
        self.assertEqual([r[3] for r in self.archive_rows()], before)
        self.assertEqual(self.db.execute("select record_id from deleted_records order by record_id").fetchall(),
                         [('a',),('b',)])
        self.assertEqual(self.repair_preview()['would_remove'], 0)
        self.assertEqual(self.repair_apply(self.repair_preview())['removed'], 0)
        self.assertEqual(len(self.archive_rows()), 4)
        with self.assertRaises(self.pg.errors.UniqueViolation):
            self.db.execute("""insert into assignments(id,"employeeId","projectId",date,"startTime","endTime")
                               values ('new','e','p','2026-11-12','09:00','12:00')""")

    def test_repair_combines_all_distinct_plain_remarks_once_and_preserves_survivor(self):
        self.db.execute("update assignments set notes='Παλαιά', updated_at='2026-11-01T10:00:00Z' where id='a'")
        self.legacy_copy('a', 'a-new', notes='Νέα', updated_at='2026-11-02T10:00:00Z')
        self.legacy_copy('a', 'a-old-copy', notes='Παλαιά', updated_at='2026-11-01T10:00:00Z')
        self.legacy_copy('a', 'a-blank', notes='', updated_at='2026-11-03T10:00:00Z')
        result = self.repair_apply(self.repair_preview())
        self.assertEqual(result['removed'], 3)
        rows = self.db.execute("""select id,notes,preserved_column from assignments
                                  where "employeeId"='e'""").fetchall()
        self.assertEqual(rows, [('a-new','Νέα | Παλαιά','keep me')])
        self.assertEqual(len(self.archive_rows()), 4)

    def test_repair_refuses_different_sites_series_structured_metadata_and_linked_rows(self):
        # Identical slot but different sites/actual hours/series are not safe.
        self.db.execute("update assignments set notes='[Διεύθυνση: Εγνατία 10]' where id='a'")
        self.legacy_copy('a', 'a-address', notes='[Διεύθυνση: Τσιμισκή 20]')
        self.legacy_copy('b', 'b-series', recurring_id='another-series')
        self.db.execute("""insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",notes)
                           values ('hours','e','p','2026-11-13','09:00','12:00','[Πραγματικές ώρες: 0]'),
                                  ('attended','e','p','2026-11-14','09:00','12:00',''),
                                  ('cancelled','e','p','2026-11-15','09:00','12:00','')""")
        self.legacy_copy('hours', 'hours-different', notes='[Πραγματικές ώρες: 3]')
        self.legacy_copy('attended', 'attended-copy')
        self.db.execute("""insert into stadium_attendance
            (assignment_id,project_id,employee_id,employee_name,work_date,arrival,departure,break_minutes,worked_minutes)
            values ('attended','p','e','Test','2026-11-14','09:00','12:00',0,180)""")
        self.db.execute("update assignments set is_cancelled=true,cancel_reason='Keep history' where id='cancelled'")
        self.legacy_copy('cancelled','cancelled-copy',is_cancelled=False,cancel_reason='')
        before = self.expected()
        preview = self.repair_preview()
        self.assertEqual((preview['duplicate_groups'],preview['safe_groups'],preview['needs_review']), (4,0,4))
        self.assertEqual(self.repair_apply(preview)['removed'], 0)
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.archive_rows(), [])

    def test_repair_requires_fresh_preview_and_rolls_back_if_logging_fails(self):
        self.legacy_copy('a','a-copy',notes='new')
        preview = self.repair_preview()
        self.db.execute("update assignments set notes='edited by another user' where id='a-copy'")
        before = self.expected()
        with self.assertRaisesRegex(self.pg.Error, 'preview changed'):
            self.repair_apply(preview)
        with self.assertRaisesRegex(self.pg.Error, 'digest is required'):
            self.db.execute("select reconcile_legacy_assignment_duplicates(true)")
        self.assertEqual(self.expected(), before)
        self.assertEqual(self.archive_rows(), [])
        self.db.execute("""create function fail_repair_log() returns trigger language plpgsql as $$
            begin raise exception 'test deletion log failure'; end $$;
            create trigger fail_repair_log before insert on deleted_records for each row execute function fail_repair_log();""")
        try:
            with self.assertRaisesRegex(self.pg.Error, 'test deletion log failure'):
                self.repair_apply(self.repair_preview())
            self.assertEqual(self.expected(), before)
            self.assertEqual(self.archive_rows(), [])
        finally:
            self.db.execute("drop trigger fail_repair_log on deleted_records; drop function fail_repair_log()")

    def test_repair_and_archive_are_admin_only(self):
        for role in ('anon','authenticated','service_role'):
            self.assertFalse(self.db.execute(
                "select has_function_privilege(%s,'public.reconcile_legacy_assignment_duplicates(boolean,text)','execute')",
                (role,)).fetchone()[0])
            self.assertFalse(self.db.execute(
                "select has_table_privilege(%s,'public.assignment_duplicate_archive','select')",
                (role,)).fetchone()[0])
        self.assertTrue(self.db.execute(
            "select relrowsecurity from pg_class where oid='public.assignment_duplicate_archive'::regclass"
        ).fetchone()[0])

    def test_active_duplicate_rejects_reactivation_and_normalizes_time(self):
        insert = '''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime",is_cancelled)
                    values (%s,'e','p','2026-11-12','09:00:00','12:00:00',%s)'''
        with self.assertRaises(self.pg.errors.UniqueViolation):
            self.db.execute(insert, ('duplicate', False))
        self.db.execute(insert, ('cancelled', True))
        with self.assertRaises(self.pg.errors.UniqueViolation):
            self.db.execute("update assignments set is_cancelled=false where id='cancelled'")
        self.assertTrue(self.db.execute("select is_cancelled from assignments where id='cancelled'").fetchone()[0])

    def test_concurrent_direct_inserts_cannot_create_the_same_active_slot(self):
        barrier = threading.Barrier(2)
        results = []

        def worker(assignment_id):
            with self.pg.connect(DSN, autocommit=True) as db:
                try:
                    with db.transaction():
                        db.execute('''insert into assignments(id,"employeeId","projectId",date,"startTime","endTime")
                                      values (%s,'e','p','2026-11-12','12:00','13:00')''', (assignment_id,))
                        barrier.wait(timeout=5)
                    results.append('saved')
                except self.pg.errors.UniqueViolation:
                    results.append('rejected')

        threads = [threading.Thread(target=worker, args=(row_id,)) for row_id in ('x', 'y')]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(sorted(results), ['rejected', 'saved'])
        self.assertEqual(self.db.execute("select count(*) from assignments where id in ('x','y')").fetchone()[0], 1)

    def test_untrusted_roles_cannot_execute(self):
        for role in ('anon', 'authenticated'):
            self.assertFalse(self.db.execute("select has_function_privilege(%s, 'public.save_assignment_changes(uuid,jsonb,jsonb,jsonb,jsonb)', 'execute')", (role,)).fetchone()[0])
            self.assertFalse(self.db.execute("select has_table_privilege(%s, 'public.assignment_write_receipts', 'select')", (role,)).fetchone()[0])
