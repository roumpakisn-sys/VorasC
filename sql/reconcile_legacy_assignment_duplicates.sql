-- Administrative, one-time repair of provably redundant legacy assignments.
-- Installation alone does NOT modify any assignments.
-- Requires stadium_tracking.sql and prevent_duplicate_assignments.sql.
begin;

create table if not exists public.assignment_duplicate_archive (
    batch_id uuid not null,
    assignment_id text not null,
    kept_assignment_id text not null,
    removed_from_active_schedule boolean not null,
    original_row jsonb not null,
    archived_at timestamptz not null default clock_timestamp(),
    primary key (batch_id, assignment_id),
    check (original_row->>'id' = assignment_id)
);
alter table public.assignment_duplicate_archive enable row level security;
revoke all on public.assignment_duplicate_archive from public, anon, authenticated, service_role;

create or replace function public.reconcile_legacy_assignment_duplicates(
    p_apply boolean default false, p_expected_digest text default null
) returns jsonb language plpgsql volatile security invoker
set search_path = public, pg_temp as $$
declare
    v_plan jsonb;
    v_total integer;
    v_safe integer;
    v_remove integer;
    v_digest text;
    v_batch uuid;
    v_deleted integer;
    v_archived integer;
begin
    -- Preview is read-only. Applying requires an explicit matching preview.
    if p_apply is true then
        if p_expected_digest is null then
            raise exception 'A confirmed preview digest is required';
        end if;
        -- Same lock order as the existing stadium and assignment writers.
        lock table public.assignments in share row exclusive mode;
        lock table public.stadium_attendance in share mode;
        -- Do not allow this repair to cascade or break new foreign references.
        if exists (select 1 from pg_constraint where confrelid = 'public.assignments'::regclass
                   and contype = 'f') then
            raise exception 'Assignment references require a separate review';
        end if;
    end if;

    with active as (
        select a.id::text as id, a."employeeId" as employee_id, a."projectId" as project_id,
               a.date as work_date, left(btrim(a."startTime"),5) as start_time,
               left(btrim(a."endTime"),5) as end_time, a.notes, a.updated_at,
               to_jsonb(a) as original,
               to_jsonb(a) - 'id' - 'notes' - 'updated_at' - 'created_at' as payload,
               (a.visit_link is not null or
                coalesce(a.notes,'') ~ '\[(Περιοδική επίσκεψη|Αγώνας Άρη):' or
                exists (select 1 from public.stadium_attendance s where s.assignment_id=a.id::text)) as linked
        from public.assignments a
        where not coalesce(a.is_cancelled,false)
          and nullif(btrim(a."employeeId"),'') is not null
          and nullif(btrim(a."projectId"),'') is not null and a.date is not null
          and left(btrim(a."startTime"),5) ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
          and left(btrim(a."endTime"),5) ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'
          and left(btrim(a."startTime"),5) <> left(btrim(a."endTime"),5)
    ), slots as (
        select employee_id, project_id, work_date, start_time, end_time,
               count(*) as row_count,
               count(distinct payload) as payload_versions,
               count(distinct coalesce(btrim(notes),'')) as note_versions,
               bool_or(position('[' in coalesce(notes,''))>0 or position(']' in coalesce(notes,''))>0) as has_tags,
               bool_or(linked) as linked,
               jsonb_agg(original order by id) as originals,
               (array_agg(id order by (nullif(btrim(notes),'') is not null) desc,
                        updated_at desc nulls last, id))[1] as kept_id
        from active
        group by employee_id, project_id, work_date, start_time, end_time
        having count(*)>1
    ), plan as (
        select kept_id, row_count, originals,
               case
                 -- Keep the existing raw remark where all nonempty remarks
                 -- agree. In particular do not interpret or rewrite tags.
                 when (select count(distinct nullif(btrim(r->>'notes'),''))
                       from jsonb_array_elements(originals) r) <= 1
                 then (select r->>'notes' from jsonb_array_elements(originals) r
                       where r->>'id'=kept_id)
                 -- Differing plain remarks are all preserved, most recent first.
                 else (select string_agg(note, ' | ' order by latest desc nulls last, note)
                       from (select btrim(r->>'notes') as note,
                                    max((r->>'updated_at')::timestamptz) as latest
                             from jsonb_array_elements(originals) r
                             where nullif(btrim(r->>'notes'),'') is not null
                             group by btrim(r->>'notes')) distinct_notes)
               end as kept_notes
        from slots
        where payload_versions=1 and not linked and (note_versions=1 or not has_tags)
    )
    select (select count(*) from slots), count(*), coalesce(sum(row_count-1),0),
           coalesce(jsonb_agg(jsonb_build_object('kept_id',kept_id,'notes',kept_notes,
                                               'originals',originals) order by kept_id),'[]'::jsonb)
    into v_total, v_safe, v_remove, v_plan from plan;

    v_digest := md5(v_plan::text);
    if p_apply is not true then
        return jsonb_build_object('duplicate_groups',v_total,'safe_groups',v_safe,
                                  'would_remove',v_remove,'needs_review',v_total-v_safe,
                                  'digest',v_digest,'applied',false);
    end if;
    if v_digest is distinct from p_expected_digest then
        raise exception using errcode='40001', message='Repair preview changed; preview again';
    end if;
    if v_remove=0 then
        return jsonb_build_object('duplicate_groups',v_total,'safe_groups',v_safe,
                                  'removed',0,'needs_review',v_total-v_safe,'applied',true);
    end if;

    -- Full originals, including the survivor, are archived before either
    -- updating notes or removing the redundant active record.
    v_batch := gen_random_uuid();
    insert into public.assignment_duplicate_archive
        (batch_id, assignment_id, kept_assignment_id, removed_from_active_schedule, original_row)
    select v_batch, r->>'id', g->>'kept_id', r->>'id'<>g->>'kept_id', r
    from jsonb_array_elements(v_plan) g cross join lateral jsonb_array_elements(g->'originals') r;
    get diagnostics v_archived = row_count;
    if v_archived <> v_safe+v_remove then
        raise exception 'Incomplete duplicate archive';
    end if;

    update public.assignments a
    set notes = g->>'notes', updated_at = clock_timestamp()
    from jsonb_array_elements(v_plan) g
    where a.id::text = g->>'kept_id' and a.notes is distinct from g->>'notes';

    -- Use the same deletion feed consumed by incremental/Realtime Gantt sync.
    with removed as (
        delete from public.assignments a
        using jsonb_array_elements(v_plan) g, lateral jsonb_array_elements(g->'originals') r
        where a.id::text = r->>'id' and r->>'id' <> g->>'kept_id'
        returning a.id
    )
    insert into public.deleted_records (table_name,record_id)
    select 'assignments', id::text from removed;
    get diagnostics v_deleted = row_count;
    if v_deleted <> v_remove then
        raise exception 'Unexpected duplicate removal count';
    end if;

    return jsonb_build_object('duplicate_groups',v_total,'safe_groups',v_safe,
                              'removed',v_deleted,'archived',v_archived,
                              'needs_review',v_total-v_safe,'batch_id',v_batch,'applied',true);
end;
$$;

-- Admin-only tool, deliberately not invoked by Streamlit sessions or available
-- to application roles. The ordinary active-slot constraint prevents new duplicates.
revoke all on function public.reconcile_legacy_assignment_duplicates(boolean,text)
    from public, anon, authenticated, service_role;
commit;
