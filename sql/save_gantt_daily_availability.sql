-- Install before deploying the Gantt dialog. Existing rows are untouched by this migration.
begin;

create or replace function public.save_gantt_daily_availability(
    p_request_id uuid, p_employee_id text, p_day date, p_reason text,
    p_expected_rule jsonb, p_expected_rows jsonb
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    payload jsonb := jsonb_build_object('operation', 'daily_availability', 'employee', p_employee_id,
        'day', p_day, 'reason', p_reason, 'rule', p_expected_rule, 'rows', p_expected_rows);
    receipt public.assignment_write_receipts%rowtype;
    current_rule jsonb;
    rule_count integer;
    current_rows jsonb;
    saved_rows jsonb := '[]'::jsonb;
    changed boolean := false;
    result jsonb;
    clock_pattern text := '^([01]?[0-9]|2[0-3]):[0-5][0-9]$';
begin
    if p_request_id is null or nullif(btrim(p_employee_id), '') is null or p_day is null
       or jsonb_typeof(p_expected_rows) is distinct from 'array'
       or (p_reason is not null and (p_reason = '' or length(p_reason) > 250 or p_reason ~ '[[:space:]]')) then
        raise exception 'Invalid daily availability request';
    end if;

    perform pg_advisory_xact_lock(hashtextextended(p_request_id::text, 0));
    select * into receipt from public.assignment_write_receipts where request_id = p_request_id;
    if found then
        if receipt.payload is distinct from payload then
            raise exception 'Request ID reused with different data';
        end if;
        return receipt.result;
    end if;

    -- Same lock order as save_assignment_changes. Its preflight becomes stale if the rule changes.
    lock table public.assignments in share row exclusive mode;
    lock table public.employees in share mode;
    lock table public.employee_availability_rules in share row exclusive mode;
    if not exists (select 1 from public.employees e where e.id = p_employee_id and e.status = 'Ενεργός') then
        raise exception 'Employee is no longer active';
    end if;

    select count(*), (jsonb_agg(to_jsonb(r)) -> 0)
    into rule_count, current_rule
    from public.employee_availability_rules r
    where r.employee_id = p_employee_id and r.rule_date = p_day
      and r.scope = 'date' and r.kind = 'unavailable' and r.is_active
      and coalesce(r.start_time, '') = '' and coalesce(r.end_time, '') = '';
    if rule_count > 1 or current_rule is distinct from nullif(p_expected_rule, 'null'::jsonb) then
        raise exception 'Daily availability changed';
    end if;

    if p_reason is null then
        if current_rule is not null then
            delete from public.employee_availability_rules where id = (current_rule->>'id')::uuid;
            changed := true;
        end if;
    else
        select coalesce(jsonb_agg(to_jsonb(a) order by a.id), '[]'::jsonb)
        into current_rows
        from public.assignments a
        where a."employeeId" = p_employee_id and not coalesce(a.is_cancelled, false)
          and a.date between p_day - 1 and p_day
          and (a.date = p_day or case
              when left(a."startTime", 5) ~ clock_pattern and left(a."endTime", 5) ~ clock_pattern
              then left(a."endTime", 5)::time > time '00:00'
                   and left(a."endTime", 5)::time < left(a."startTime", 5)::time
              else false end);
        if current_rows is distinct from p_expected_rows then
            raise exception 'Daily assignments changed';
        end if;

        if current_rule is null then
            insert into public.employee_availability_rules(employee_id, scope, rule_date, kind, note)
            values (p_employee_id, 'date', p_day, 'unavailable', p_reason);
            changed := true;
        elsif current_rule->>'note' is distinct from p_reason then
            update public.employee_availability_rules set note = p_reason where id = (current_rule->>'id')::uuid;
            changed := true;
        end if;

        -- Retain the assignment IDs, project, date, hours and notes. The receipt records the original staff.
        with released as (
            update public.assignments a set "employeeId" = '', updated_at = clock_timestamp()
            where a.id in (select r->>'id' from jsonb_array_elements(current_rows) r)
            returning a.*
        )
        select coalesce(jsonb_agg(to_jsonb(released) order by id), '[]'::jsonb) into saved_rows from released;
    end if;

    result := jsonb_build_object('request_id', p_request_id, 'changed', changed or saved_rows <> '[]'::jsonb,
                                'rows', saved_rows);
    insert into public.assignment_write_receipts(request_id, payload, result)
    values (p_request_id, payload, result);
    return result;
end;
$$;

revoke all on function public.save_gantt_daily_availability(uuid, text, date, text, jsonb, jsonb)
    from public, anon, authenticated;
grant execute on function public.save_gantt_daily_availability(uuid, text, date, text, jsonb, jsonb)
    to service_role;

commit;
