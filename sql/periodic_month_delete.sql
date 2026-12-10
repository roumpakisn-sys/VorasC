-- Apply after atomic_assignment_changes.sql. Installing this function changes no assignments.
begin;

create or replace function public.delete_periodic_month(
    p_request_id uuid, p_month date, p_expected jsonb, p_ids jsonb
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_end date := (p_month + interval '1 month')::date;
    v_payload jsonb := jsonb_build_object('month', p_month, 'expected', p_expected, 'ids', p_ids);
    v_receipt public.assignment_write_receipts%rowtype;
    v_expected jsonb;
    v_current jsonb;
    v_result jsonb;
    v_deleted jsonb;
    v_count integer;
begin
    if p_request_id is null or p_month is null or extract(day from p_month) <> 1
       or jsonb_typeof(p_expected) is distinct from 'array'
       or jsonb_typeof(p_ids) is distinct from 'array' then
        raise exception 'Invalid periodic month deletion request';
    end if;
    if jsonb_array_length(p_ids) not between 1 and 5000
       or jsonb_array_length(p_expected) not between jsonb_array_length(p_ids) and 5000
       or (select count(distinct value) from jsonb_array_elements_text(p_ids)) <> jsonb_array_length(p_ids) then
        raise exception 'Invalid assignment IDs for periodic month deletion';
    end if;

    perform pg_advisory_xact_lock(hashtextextended(p_request_id::text, 0));
    select * into v_receipt from public.assignment_write_receipts where request_id = p_request_id;
    if found then
        if v_receipt.payload <> v_payload then
            raise exception 'Request ID reused with different data';
        end if;
        return v_receipt.result;
    end if;

    -- Match the complete reviewed month, including new rows that would make the preview stale.
    lock table public.assignments in share row exclusive mode;
    select coalesce(jsonb_agg(to_jsonb(row_state) order by row_state.id), '[]'::jsonb)
        into v_expected
        from jsonb_populate_recordset(null::public.assignments, p_expected) row_state;
    select coalesce(jsonb_agg(to_jsonb(a) order by a.id), '[]'::jsonb)
        into v_current
        from public.assignments a
        where a.date >= p_month and a.date < v_end and a.notes like '%[Περιοδική επίσκεψη:%';
    if v_current is distinct from v_expected then
        raise exception using errcode = '40001', message = 'Periodic month preview is outdated';
    end if;

    with removed as (
        delete from public.assignments a
        where a.date >= p_month and a.date < v_end
          and a.notes ~ '\[Περιοδική επίσκεψη: [A-Za-z0-9_=-]+\]'
          and a.id::text in (select jsonb_array_elements_text(p_ids))
        returning a.id
    ), logged as (
        insert into public.deleted_records (table_name, record_id)
        select 'assignments', id::text from removed
        returning record_id
    )
    select count(*), coalesce(jsonb_agg(record_id order by record_id), '[]'::jsonb)
        into v_count, v_deleted from logged;
    if v_count <> jsonb_array_length(p_ids) then
        raise exception 'Periodic deletion did not match the confirmed assignment IDs';
    end if;

    v_result := jsonb_build_object('request_id', p_request_id, 'deleted_ids', v_deleted, 'rows', '[]'::jsonb);
    insert into public.assignment_write_receipts (request_id, payload, result)
        values (p_request_id, v_payload, v_result);
    return v_result;
end;
$$;

revoke all on function public.delete_periodic_month(uuid, date, jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.delete_periodic_month(uuid, date, jsonb, jsonb) to service_role;
commit;
