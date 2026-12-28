create table public.haru_library (
  owner uuid not null default auth.uid() references auth.users(id) on delete cascade,
  id text not null check (length(id) between 3 and 512),
  kind text not null check (kind in ('item','project','annotation')),
  payload jsonb not null check (jsonb_typeof(payload) = 'object'),
  revision integer not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  primary key (owner, id)
);
alter table public.haru_library enable row level security;
revoke all on public.haru_library from public, anon, authenticated;
grant select, insert, delete on public.haru_library to authenticated;
grant update (payload, revision) on public.haru_library to authenticated;
create policy haru_library_owner on public.haru_library for all to authenticated
  using (owner = (select auth.uid())) with check (owner = (select auth.uid()));
notify pgrst, 'reload schema';
