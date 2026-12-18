-- Rename the existing project without changing assignment or periodic-task IDs.
begin;

create or replace function public.rename_project(
    p_project_id text, p_expected_name text, p_new_name text
) returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
    v_name text := btrim(p_new_name);
    v_project public.projects%rowtype;
begin
    if coalesce(v_name, '') = '' then
        raise exception 'Project name is required' using errcode = '22023';
    end if;

    -- Serialize duplicate-name checks against other renames and project writes.
    lock table public.projects in share row exclusive mode;
    select * into v_project from public.projects where id = p_project_id;
    if not found or v_project.name is distinct from p_expected_name then
        raise exception 'Project name changed' using errcode = 'P0002';
    end if;

    -- Use the Unicode root locale even when the database LC_CTYPE is C.
    -- Deterministic equality preserves accents; final sigma matches sigma.
    if exists (
        select 1 from public.projects
        where id <> p_project_id
          and replace(lower(btrim(name) collate pg_catalog."und-x-icu"), 'ς', 'σ')
              = replace(lower(v_name collate pg_catalog."und-x-icu"), 'ς', 'σ')
    ) then
        raise exception 'Project name already exists' using errcode = '23505';
    end if;

    update public.projects set name = v_name where id = p_project_id returning * into v_project;
    return to_jsonb(v_project);
end;
$$;

revoke all on function public.rename_project(text, text, text) from public, anon, authenticated;
grant execute on function public.rename_project(text, text, text) to service_role;

commit;
