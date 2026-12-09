-- Block new overlapping leave periods while keeping existing records available for review.
begin;

create or replace function public.reject_overlapping_leave()
returns trigger language plpgsql volatile security invoker set search_path = public, pg_temp as $$
begin
    if tg_op = 'UPDATE' then
        if (old."employeeId", old."startDate", old."endDate")
           is not distinct from (new."employeeId", new."startDate", new."endDate") then
            return new;
        end if;
    end if;

    if nullif(new."employeeId", '') is null or new."startDate" is null or new."endDate" is null then
        return new;
    end if;

    -- Writes for the same employee check in sequence, including different but overlapping dates.
    perform pg_advisory_xact_lock(hashtextextended(
        jsonb_build_array('staffpro_leave_employee', new."employeeId")::text, 0));

    if exists (
        select 1
        from public.leaves saved
        where saved.id <> new.id
          and saved."employeeId" = new."employeeId"
          and saved."startDate" <= new."endDate"
          and saved."endDate" >= new."startDate"
    ) then
        raise exception using errcode = '23P01', constraint = 'leaves_no_overlapping_dates',
            message = 'Υπάρχει ήδη άδεια για τον ίδιο εργαζόμενο σε μία ή περισσότερες από αυτές τις ημέρες.';
    end if;
    return new;
end;
$$;

revoke all on function public.reject_overlapping_leave() from public, anon, authenticated;
grant execute on function public.reject_overlapping_leave() to service_role;

drop trigger if exists leaves_no_overlapping_dates on public.leaves;
create trigger leaves_no_overlapping_dates
    before insert or update of "employeeId", "startDate", "endDate" on public.leaves
    for each row execute function public.reject_overlapping_leave();

commit;
