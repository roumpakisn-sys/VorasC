-- Store opt-in defaults alongside the project and its existing access rules.
alter table public.projects add column if not exists placement_defaults jsonb;
