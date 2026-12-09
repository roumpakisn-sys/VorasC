-- Keep historic records intact while rejecting new active duplicates.
begin;

create index if not exists assignments_active_slot_idx
    on public.assignments ("employeeId", "projectId", date, left(btrim("startTime"), 5), left(btrim("endTime"), 5))
    where not coalesce(is_cancelled, false);

create or replace function public.reject_duplicate_active_assignment()
returns trigger language plpgsql volatile security invoker set search_path = public, pg_temp as $$
declare
    slot_start text := left(btrim(new."startTime"), 5);
    slot_end text := left(btrim(new."endTime"), 5);
begin
    if coalesce(new.is_cancelled, false) or nullif(btrim(new."employeeId"), '') is null
       or nullif(btrim(new."projectId"), '') is null or new.date is null
       or nullif(slot_start, '') is null or nullif(slot_end, '') is null then
        return null;
    end if;

    if tg_op = 'UPDATE' then
        if not coalesce(old.is_cancelled, false)
           and (old."employeeId", old."projectId", old.date, left(btrim(old."startTime"), 5), left(btrim(old."endTime"), 5))
               is not distinct from (new."employeeId", new."projectId", new.date, slot_start, slot_end) then
            return null;
        end if;
    end if;

    -- Same slot writers must check in order, even when both started before either committed.
    perform pg_advisory_xact_lock(hashtextextended(
        jsonb_build_array('staffpro_assignment_slot', new."employeeId", new."projectId",
                          new.date, slot_start, slot_end)::text, 0));

    -- The event is deferred so replacing a row inside a batch sees the final state.
    if exists (
        select 1
        from public.assignments sibling
        where sibling.id <> new.id
          and sibling."employeeId" = new."employeeId"
          and sibling."projectId" = new."projectId"
          and sibling.date = new.date
          and left(btrim(sibling."startTime"), 5) = slot_start
          and left(btrim(sibling."endTime"), 5) = slot_end
          and not coalesce(sibling.is_cancelled, false)
          and exists (
              select 1 from public.assignments saved
              where saved.id = new.id
                and saved."employeeId" = new."employeeId"
                and saved."projectId" = new."projectId"
                and saved.date = new.date
                and left(btrim(saved."startTime"), 5) = slot_start
                and left(btrim(saved."endTime"), 5) = slot_end
                and not coalesce(saved.is_cancelled, false)
          )
    ) then
        raise exception using errcode = '23505',
            message = 'Υπάρχει ήδη ενεργή βάρδια για τον ίδιο εργαζόμενο, έργο, ημερομηνία και ωράριο.';
    end if;
    return null;
end;
$$;

revoke all on function public.reject_duplicate_active_assignment() from public, anon, authenticated;
grant execute on function public.reject_duplicate_active_assignment() to service_role;

drop trigger if exists assignments_no_duplicate_active_slot on public.assignments;
create constraint trigger assignments_no_duplicate_active_slot
    after insert or update of "employeeId", "projectId", date, "startTime", "endTime", is_cancelled
    on public.assignments
    deferrable initially deferred
    for each row execute function public.reject_duplicate_active_assignment();

commit;
