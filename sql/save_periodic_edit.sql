-- Save periodic settings and their linked Gantt changes in one transaction.
begin;

create or replace function public.save_periodic_edit(
    p_request_id uuid, p_task_id text, p_expected_notes text, p_notes text,
    p_from date, p_scope jsonb, p_ids jsonb, p_records jsonb, p_context jsonb
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_payload jsonb := jsonb_build_array('periodic_edit', p_task_id, p_expected_notes, p_notes,
                                       p_from, p_scope, p_ids, p_records, p_context);
    v_receipt public.assignment_write_receipts%rowtype;
    v_pattern public.recurring_patterns%rowtype;
    v_expected jsonb;
    v_current jsonb;
    v_context jsonb;
    v_batch record;
    v_saved jsonb := '[]'::jsonb;
    v_deleted jsonb := '[]'::jsonb;
    v_result jsonb;
begin
    if p_request_id is null or p_notes is null
       or jsonb_typeof(p_scope) is distinct from 'array'
       or jsonb_typeof(p_ids) is distinct from 'array'
       or jsonb_typeof(p_records) is distinct from 'array' then
        raise exception 'Invalid periodic edit request';
    end if;
    perform pg_advisory_xact_lock(hashtextextended(p_request_id::text, 0));
    select * into v_receipt from public.assignment_write_receipts where request_id = p_request_id;
    if found then
        if v_receipt.payload is distinct from v_payload then
            raise exception 'Request ID reused with different data';
        end if;
        return v_receipt.result;
    end if;

    select * into v_pattern from public.recurring_patterns
    where id::text = p_task_id and type = 'Μηνιαίος στόχος επισκέψεων' for update;
    if not found or v_pattern.notes is distinct from p_expected_notes then
        raise exception using errcode = '40001', message = 'Periodic task changed';
    end if;
    lock table public.assignments in share row exclusive mode;
    lock table public.employees, public.leaves, public.employee_availability_rules in share mode;
    select coalesce(jsonb_agg(to_jsonb(a) order by a.id), '[]'::jsonb) into v_expected
    from jsonb_populate_recordset(null::public.assignments, p_scope) a;
    select coalesce(jsonb_agg(to_jsonb(a) order by a.id), '[]'::jsonb) into v_current
    from public.assignments a
    where a."projectId" = v_pattern."projectId" and (p_from is null or a.date >= p_from)
      and not coalesce(a.is_cancelled, false) and a.notes like '%[Περιοδική επίσκεψη:%';

    if v_current is distinct from v_expected then
        raise exception using errcode = '40001', message = 'Linked assignments changed';
    end if;
    if (select count(*) from jsonb_array_elements(v_current) a where p_ids ? (a->>'id'))
        <> jsonb_array_length(p_ids)
       or exists (select 1 from jsonb_array_elements(p_records) r
                  group by r->>'id' having nullif(r->>'id', '') is null or count(*) > 1)
       or exists (select 1 from jsonb_array_elements(p_records) r
                  where r->>'projectId' is distinct from v_pattern."projectId"::text
                     or coalesce((r->>'is_cancelled')::boolean, false)
                     or not exists (select 1 from jsonb_array_elements(v_current) old
                                    where p_ids ? (old->>'id') and old->>'date' = r->>'date'
                                      and (not (p_ids ? (r->>'id')) or old->>'id' = r->>'id'))) then
        raise exception 'Unexpected assignments for periodic edit';
    end if;

    if p_context is not null and public.assignment_validation_context(
        p_context->'employee_ids', (p_context->>'first')::date, (p_context->>'last')::date
    ) is distinct from p_context then
        raise exception using errcode = '40001', message = 'Availability changed';
    end if;

    -- Reuse the regular write routines in bounded batches under the same locks.
    for v_batch in
        with old_rows as (
            select a as row from jsonb_array_elements(v_current) a where p_ids ? (a->>'id')
        ), numbered as (
            select o.row as previous, n.value as proposed,
                   row_number() over (partition by n.value is null
                                      order by coalesce(o.row->>'id', n.value->>'id')) as position
            from old_rows o
            full join jsonb_array_elements(p_records) n on o.row->>'id' = n.value->>'id'
        )
        select coalesce(jsonb_agg(previous) filter (where previous is not null), '[]'::jsonb) as expected,
               coalesce(jsonb_agg(proposed) filter (where proposed is not null), '[]'::jsonb) as records
        from numbered group by proposed is null, (position - 1) / 80
    loop
        if v_batch.records = '[]'::jsonb then
            v_result := public.delete_gantt_bars(gen_random_uuid(), v_batch.expected);
            v_deleted := v_deleted || (v_result->'deleted_ids');
        else
            v_context := null;
            if p_context is not null then
                -- Earlier batches in this transaction may have changed the snapshot.
                v_context := public.assignment_validation_context(
                    p_context->'employee_ids', (p_context->>'first')::date, (p_context->>'last')::date
                );
            end if;
            v_result := public.save_assignment_changes(
                gen_random_uuid(), v_batch.expected, v_batch.records, null, v_context
            );
            v_saved := v_saved || (v_result->'rows');
        end if;
    end loop;

    update public.recurring_patterns set notes = p_notes where id = v_pattern.id returning * into v_pattern;
    v_result := jsonb_build_object('request_id', p_request_id, 'pattern', to_jsonb(v_pattern),
                                  'rows', v_saved, 'deleted_ids', v_deleted);
    insert into public.assignment_write_receipts (request_id, payload, result)
        values (p_request_id, v_payload, v_result);
    return v_result;
end;
$$;

revoke all on function public.save_periodic_edit(uuid,text,text,text,date,jsonb,jsonb,jsonb,jsonb)
    from public, anon, authenticated;
grant execute on function public.save_periodic_edit(uuid,text,text,text,date,jsonb,jsonb,jsonb,jsonb)
    to service_role;
commit;
