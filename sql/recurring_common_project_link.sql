-- Optional presentation metadata for a recurring series.
alter table public.recurring_patterns add column if not exists common_project_link jsonb;
