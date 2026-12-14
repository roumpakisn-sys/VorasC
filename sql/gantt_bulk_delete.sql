-- Install after atomic_assignment_changes.sql. Only a confirmed call deletes data.
begin;
create or replace function public.delete_gantt_bars(p_request_id uuid, p_expected jsonb)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_payload jsonb := jsonb_build_object('delete_gantt_bars', p_expected);
    v_receipt public.assignment_write_receipts%rowtype;
    v_deleted jsonb;
    v_result jsonb;
begin
    if p_request_id is null or jsonb_typeof(p_expected) is distinct from 'array'
       or jsonb_array_length(p_expected) not between 1 and 80 then
        raise exception 'Invalid Gantt deletion request';
    end if;
    if exists (select 1 from jsonb_array_elements(p_expected) r
               group by r->>'id' having nullif(r->>'id', '') is null or count(*) > 1) then
        raise exception 'Missing or duplicate assignment IDs';
    end if;

    perform pg_advisory_xact_lock(hashtextextended(p_request_id::text, 0));
    select * into v_receipt from public.assignment_write_receipts where request_id = p_request_id;
    if found then
        if v_receipt.payload is distinct from v_payload then
            raise exception 'Request ID reused with different data';
        end if;
        return v_receipt.result;
    end if;

    -- Compare every locked row to its reviewed version. A mismatch rolls back the entire statement.
    with removed as (
        delete from public.assignments a
        using jsonb_populate_recordset(null::public.assignments, p_expected) expected
        where a.id = expected.id and to_jsonb(a) = to_jsonb(expected)
        returning a.id
    ), logged as (
        insert into public.deleted_records (table_name, record_id)
        select 'assignments', id::text from removed
        returning record_id
    )
    select coalesce(jsonb_agg(record_id order by record_id), '[]'::jsonb) into v_deleted from logged;
    if jsonb_array_length(v_deleted) <> jsonb_array_length(p_expected) then
        raise exception using errcode = '40001', message = 'Stale Gantt deletion preview';
    end if;
    v_result := jsonb_build_object('request_id', p_request_id, 'deleted_ids', v_deleted, 'rows', '[]'::jsonb);
    insert into public.assignment_write_receipts (request_id, payload, result)
        values (p_request_id, v_payload, v_result);
    return v_result;
end;
$$;
revoke all on function public.delete_gantt_bars(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.delete_gantt_bars(uuid, jsonb) to service_role;
commit;
