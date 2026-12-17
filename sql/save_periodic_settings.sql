-- Save the project name, periodic settings and linked bars in one transaction.
begin;

create or replace function public.save_periodic_settings(
    p_request_id uuid, p_task_id text, p_expected_project text, p_expected_notes text,
    p_notes text, p_bar_edit jsonb, p_project_change jsonb
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_payload jsonb := jsonb_build_array('periodic_settings', p_task_id, p_expected_project,
                                         p_expected_notes, p_notes, p_bar_edit, p_project_change);
    v_receipt public.assignment_write_receipts%rowtype;
    v_pattern public.recurring_patterns%rowtype;
    v_kind text := p_project_change->>'kind';
    v_scope jsonb;
    v_ids jsonb := '[]'::jsonb;
    v_rows jsonb := '[]'::jsonb;
    v_deleted jsonb := '[]'::jsonb;
    v_project jsonb;
    v_result jsonb;
begin
    if p_request_id is null or p_notes is null or v_kind is null or v_kind not in ('rename', 'reassign') then
        raise exception 'Invalid periodic settings request';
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
    if not found or v_pattern."projectId"::text is distinct from p_expected_project
       or v_pattern.notes is distinct from p_expected_notes then
        raise exception using errcode = '40001', message = 'Periodic task changed';
    end if;

    if v_kind = 'reassign' then
        lock table public.assignments in share row exclusive mode;
        select coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'notes', a.notes) order by a.id), '[]'::jsonb)
            into v_scope from public.assignments a
        where a."projectId"::text = p_expected_project and a.notes like '%[Περιοδική επίσκεψη:%';
        if v_scope is distinct from p_project_change->'scope' then
            raise exception using errcode = '40001', message = 'Linked assignments changed';
        end if;
        if jsonb_typeof(p_project_change->'ids') is distinct from 'array'
           or (select count(*) from jsonb_array_elements(v_scope) a
               where (p_project_change->'ids') ? (a->>'id')) <> jsonb_array_length(p_project_change->'ids')
           or exists (select 1 from jsonb_array_elements_text(p_bar_edit->'ids') edited(id)
                       where not ((p_project_change->'ids') ? edited.id)) then
            raise exception 'Unexpected IDs for periodic project reassignment';
        end if;
    end if;

    if p_bar_edit is not null then
        v_result := public.save_periodic_edit(
            gen_random_uuid(), p_task_id, p_expected_notes, p_notes, (p_bar_edit->>'from')::date,
            p_bar_edit->'scope', p_bar_edit->'ids', p_bar_edit->'records', nullif(p_bar_edit->'context', 'null'::jsonb)
        );
        v_rows := v_result->'rows';
        v_deleted := v_result->'deleted_ids';
    elsif p_notes is distinct from p_expected_notes then
        update public.recurring_patterns set notes = p_notes where id = v_pattern.id;
    end if;

    if v_kind = 'rename' then
        v_project := public.rename_project(
            p_expected_project, p_project_change->>'old_name', p_project_change->>'new_name'
        );
    else
        -- Reassign the remaining original rows and any new crew rows created by this edit.
        select coalesce(jsonb_agg(id order by id), '[]'::jsonb) into v_ids
        from (
            select id from jsonb_array_elements_text(p_project_change->'ids') original(id)
            where not (v_deleted ? id)
            union
            select row->>'id' from jsonb_array_elements(v_rows) saved(row)
        ) linked;
        if p_bar_edit is not null then
            select coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'notes', a.notes) order by a.id), '[]'::jsonb)
                into v_scope from public.assignments a
            where a."projectId"::text = p_expected_project and a.notes like '%[Περιοδική επίσκεψη:%';
        end if;
        v_result := public.reassign_periodic_project(
            gen_random_uuid(), p_task_id, p_expected_project, p_notes,
            p_project_change->>'target_id', p_project_change->>'target_name', v_scope, v_ids
        );
        v_ids := v_result->'ids';
        if v_rows <> '[]'::jsonb then
            select coalesce(jsonb_agg(to_jsonb(a) order by a.id), '[]'::jsonb) into v_rows
            from jsonb_array_elements(v_rows) saved(row) join public.assignments a on a.id::text = row->>'id';
        end if;
    end if;

    select * into v_pattern from public.recurring_patterns where id = v_pattern.id;
    v_result := jsonb_build_object('request_id', p_request_id, 'pattern', to_jsonb(v_pattern),
                                  'rows', v_rows, 'deleted_ids', v_deleted, 'moved_ids', v_ids, 'project', v_project);
    insert into public.assignment_write_receipts (request_id, payload, result)
        values (p_request_id, v_payload, v_result);
    return v_result;
end;
$$;

revoke all on function public.save_periodic_settings(uuid,text,text,text,text,jsonb,jsonb)
    from public, anon, authenticated;
grant execute on function public.save_periodic_settings(uuid,text,text,text,text,jsonb,jsonb)
    to service_role;
commit;
