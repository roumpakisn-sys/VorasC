-- Apply before deploying the Python automatic-extension changes.
-- Requires atomic_assignment_changes.sql. No existing records are rewritten.
begin;

create index if not exists assignments_recurring_frontier_idx
    on public.assignments (recurring_id, date);

create or replace function public.extend_recurring_series(
    p_request_id uuid, p_pattern jsonb, p_expected_latest date,
    p_records jsonb, p_context jsonb default null
) returns jsonb language plpgsql volatile security invoker set search_path = public, pg_temp as $$
declare
    v_pattern public.recurring_patterns%rowtype;
    v_latest date;
begin
    -- Reuse the established receipt and lock order. A lost HTTP response
    -- can be resolved without issuing another mutation.
    perform pg_advisory_xact_lock(hashtextextended(p_request_id::text, 0));
    if public.assignment_write_result(p_request_id) is not null then
        return public.save_assignment_changes(p_request_id, '[]'::jsonb, p_records, null, p_context);
    end if;

    -- The pattern itself may have been edited or stopped since the read.
    select * into v_pattern from public.recurring_patterns
    where id::text = p_pattern->>'id' for share;
    if not found or to_jsonb(v_pattern) is distinct from
        to_jsonb(jsonb_populate_record(null::public.recurring_patterns, p_pattern))
        or v_pattern.type not in ('Εβδομαδιαία', 'Μηνιαία', 'Επιλεγμένες Μέρες Εβδομάδας') then
        raise exception using errcode = '40001', message = 'Recurring series changed';
    end if;

    -- Same lock as the existing atomic bar writer; even ordinary REST
    -- inserts/deletes are excluded during the frontier check and commit.
    lock table public.assignments in share row exclusive mode;
    select max(date) into v_latest from public.assignments
        where recurring_id::text = v_pattern.id::text;
    if v_latest is distinct from p_expected_latest then
        raise exception using errcode = '40001', message = 'Recurring series already extended or changed';
    end if;
    if jsonb_typeof(p_records) is distinct from 'array'
       or jsonb_array_length(p_records) not between 1 and 5000
       or exists (
           select 1 from jsonb_array_elements(p_records) r
           where r->>'recurring_id' is distinct from v_pattern.id::text
              or r->>'projectId' is distinct from v_pattern."projectId"::text
              or nullif(r->>'date', '') is null
              or (r->>'date')::date < v_pattern."startDate"::date
              or (v_latest is not null and (r->>'date')::date <= v_latest)
              or coalesce((r->>'is_cancelled')::boolean, false)
       ) then
        raise exception 'Unexpected recurring extension records';
    end if;

    -- Same eligibility-snapshot recheck and atomic insert as a normal bar.
    -- Multiple legitimate crew slots in one new occurrence remain allowed.
    -- Cancelled/empty/existing occurrences are never replaced or removed.
    return public.save_assignment_changes(p_request_id, '[]'::jsonb, p_records, null, p_context);
end;
$$;

revoke all on function public.extend_recurring_series(uuid, jsonb, date, jsonb, jsonb) from public, anon, authenticated;
grant execute on function public.extend_recurring_series(uuid, jsonb, date, jsonb, jsonb) to service_role;
commit;
