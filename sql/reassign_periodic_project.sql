-- Use an existing shared chain name for one periodic task and its linked bars.
begin;

create or replace function public.reassign_periodic_project(
    p_request_id uuid, p_task_id text, p_expected_project text, p_expected_notes text,
    p_target_project text, p_target_name text, p_scope jsonb, p_ids jsonb
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_payload jsonb := jsonb_build_array('periodic_project', p_task_id, p_expected_project, p_expected_notes,
                                       p_target_project, p_target_name, p_scope, p_ids);
    v_receipt public.assignment_write_receipts%rowtype;
    v_pattern public.recurring_patterns%rowtype;
    v_current jsonb;
    v_ids jsonb;
    v_result jsonb;
    v_settings jsonb;
begin
    if p_request_id is null or p_target_project is null or p_target_project = p_expected_project
       or jsonb_typeof(p_scope) is distinct from 'array' or jsonb_typeof(p_ids) is distinct from 'array' then
        raise exception 'Invalid periodic project reassignment';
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
    lock table public.assignments in share row exclusive mode;
    perform 1 from public.projects where id::text = p_target_project and name = p_target_name for share;
    if not found then
        raise exception using errcode = '40001', message = 'Target project changed';
    end if;

    v_settings := v_pattern.notes::jsonb;
    -- Explicit deterministic Unicode collation keeps case and whitespace
    -- normalization independent of the database default, without losing accents.
    if exists (
        select 1 from public.recurring_patterns p
        cross join lateral (
            select case when pg_input_is_valid(p.notes, 'jsonb') then p.notes::jsonb else '{}'::jsonb end as data
        ) settings
        where p."projectId"::text = p_target_project and p.type = v_pattern.type
          and replace(lower(btrim(settings.data->>'name') collate pg_catalog."und-x-icu"), 'ς', 'σ')
              = replace(lower(btrim(v_settings->>'name') collate pg_catalog."und-x-icu"), 'ς', 'σ')
          and regexp_replace(replace(lower(btrim(coalesce(settings.data->>'address', '')) collate pg_catalog."und-x-icu"), 'ς', 'σ'), '[[:space:]]+', ' ', 'g')
              = regexp_replace(replace(lower(btrim(coalesce(v_settings->>'address', '')) collate pg_catalog."und-x-icu"), 'ς', 'σ'), '[[:space:]]+', ' ', 'g')
    ) then
        raise exception using errcode = '23505', message = 'Periodic task already exists at this address';
    end if;

    select coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'notes', a.notes) order by a.id), '[]'::jsonb)
        into v_current
    from public.assignments a
    where a."projectId"::text = p_expected_project and a.notes like '%[Περιοδική επίσκεψη:%';
    if v_current is distinct from p_scope then
        raise exception using errcode = '40001', message = 'Linked assignments changed';
    end if;
    if (select count(*) from jsonb_array_elements(v_current) a where p_ids ? (a->>'id'))
        <> jsonb_array_length(p_ids) then
        raise exception 'Unexpected IDs for periodic project reassignment';
    end if;

    with changed as (
        update public.assignments a set "projectId" = target.id, updated_at = clock_timestamp()
        from public.projects target
        where target.id::text = p_target_project and a."projectId"::text = p_expected_project
          and p_ids ? (a.id::text)
        returning a.id
    )
    select coalesce(jsonb_agg(id order by id), '[]'::jsonb) into v_ids from changed;
    if jsonb_array_length(v_ids) <> jsonb_array_length(p_ids) then
        raise exception 'Reassignment did not update all linked assignments';
    end if;

    update public.recurring_patterns p set "projectId" = target.id
    from public.projects target
    where p.id = v_pattern.id and target.id::text = p_target_project
    returning p.* into v_pattern;
    v_result := jsonb_build_object('request_id', p_request_id, 'pattern', to_jsonb(v_pattern), 'ids', v_ids);
    insert into public.assignment_write_receipts (request_id, payload, result)
        values (p_request_id, v_payload, v_result);
    return v_result;
end;
$$;

revoke all on function public.reassign_periodic_project(uuid,text,text,text,text,text,jsonb,jsonb)
    from public, anon, authenticated;
grant execute on function public.reassign_periodic_project(uuid,text,text,text,text,text,jsonb,jsonb)
    to service_role;
commit;
