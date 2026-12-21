-- Minimal Supabase-shaped database for the Auth fixture.
create schema if not exists auth;

do $$ begin create role anon nologin; exception when duplicate_object then null; end $$;
do $$ begin create role authenticated nologin; exception when duplicate_object then null; end $$;
grant anon, authenticated to postgres;

create table if not exists public.items (id serial primary key, name text not null);
alter table public.items enable row level security;
drop policy if exists items_select_authenticated on public.items;
create policy items_select_authenticated on public.items
  for select to authenticated using (true);

grant usage on schema public to anon, authenticated;
grant select on public.items to authenticated;

insert into public.items (name)
select v from (values ('fixture-item-1'), ('fixture-item-2')) t(v)
where not exists (select 1 from public.items);
