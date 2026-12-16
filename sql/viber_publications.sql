create table if not exists public.viber_publications (
    owner text not null,
    work_date date not null,
    snapshot jsonb not null check (jsonb_typeof(snapshot) = 'object'),
    revision uuid not null,
    sent_at timestamptz not null default now(),
    primary key (owner, work_date)
);

alter table public.viber_publications enable row level security;
revoke all on table public.viber_publications from public, anon, authenticated;
grant select, insert, update on table public.viber_publications to service_role;
