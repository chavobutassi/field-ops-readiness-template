-- Field Operations Readiness: reference database schema (Postgres / Supabase)
--
-- A multi-organization version of the five-table standard, with row level
-- security. Every row carries org_id and nobody can read or write another
-- organization's rows. Roles: admin, manager, supervisor, viewer.
--
-- Run it on an empty Supabase project (or any Postgres with the Supabase
-- `auth` schema). It contains no data and no secrets.
-- Review it before using it with real data: see README.md in this folder.

-- ---------- Organizations and users ----------
create table organizations (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  created_at timestamptz not null default now()
);

create type member_role as enum ('admin','manager','supervisor','viewer');

create table memberships (
  org_id uuid not null references organizations(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role member_role not null,
  technician_id uuid,                         -- set for supervisors
  created_at timestamptz not null default now(),
  primary key (org_id, user_id)
);

-- Index parameters per organization (the defaults match docs/readiness_index.md)
create table org_settings (
  org_id uuid primary key references organizations(id) on delete cascade,
  w_coverage numeric not null default 0.30,
  w_credentials numeric not null default 0.20,
  w_response numeric not null default 0.15,
  w_equipment numeric not null default 0.20,
  w_backlog numeric not null default 0.15,
  response_target_min numeric not null default 30,
  response_penalty_per_min numeric not null default 1.2,
  backlog_penalty_per_overdue numeric not null default 20,
  ready_from int not null default 75,
  watch_from int not null default 55,
  brand jsonb not null default '{}'::jsonb,
  check (abs(w_coverage+w_credentials+w_response+w_equipment+w_backlog-1) < 0.0001)
);

-- ---------- Operational data ----------
create table areas (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  name text not null,
  unique (org_id, name),
  unique (org_id, id)
);

create table sites (                          -- the "clients" table
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  external_id text not null,                  -- the id used in your spreadsheet
  name text not null,
  site_type text not null,
  area_id uuid not null,
  service_plan text not null,
  installed_year int check (installed_year between 1950 and 2100),
  equipment_count int check (equipment_count >= 0),
  last_service_date date,
  status text not null check (status in ('OK','Open violation','Supplies low','Deep clean due')),
  supplies_audit_date date,
  snow_duty boolean not null default false,
  active boolean not null default true,
  unique (org_id, external_id),
  unique (org_id, id),
  foreign key (org_id, area_id) references areas(org_id, id)
);

create table technicians (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  external_id text not null,
  name text not null,
  role text not null,
  shift text not null,
  status text not null check (status in ('On job','Available','On call','Off shift')),
  user_id uuid,
  active boolean not null default true,
  unique (org_id, external_id),
  unique (org_id, id)
);

create table technician_areas (
  org_id uuid not null,
  technician_id uuid not null,
  area_id uuid not null,
  primary key (technician_id, area_id),
  foreign key (org_id, technician_id) references technicians(org_id, id) on delete cascade,
  foreign key (org_id, area_id) references areas(org_id, id) on delete cascade
);

create table credentials (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  technician_id uuid not null,
  name text not null,
  expires_on date not null,
  foreign key (org_id, technician_id) references technicians(org_id, id) on delete cascade
);

create table events (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  external_id text not null,
  site_id uuid not null,
  occurred_at timestamptz not null,
  type text not null,
  subtype text,
  first_response_min numeric not null check (first_response_min >= 0),
  dispatched boolean not null,
  resolved boolean not null,
  unique (org_id, external_id),
  foreign key (org_id, site_id) references sites(org_id, id)
);

create type wo_priority as enum ('Urgent','High','Normal');
create type wo_status as enum ('Unassigned','Scheduled','In progress','Completed');

create table work_order_counters (            -- used only by the numbering trigger
  org_id uuid primary key references organizations(id) on delete cascade,
  last_number bigint not null default 1000
);

create table work_orders (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  number bigint not null default 0,           -- assigned by the database
  site_id uuid not null,
  type text not null,
  priority wo_priority not null,
  due_date date not null,
  technician_id uuid,
  status wo_status not null,
  created_by uuid,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (org_id, number),
  unique (org_id, id),
  foreign key (org_id, site_id) references sites(org_id, id),
  foreign key (org_id, technician_id) references technicians(org_id, id)
);

create type task_state as enum ('pending','done','missed');

create table work_order_tasks (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  work_order_id uuid not null,
  position int not null default 0,
  text text not null,                         -- store raw text; escape when displaying
  state task_state not null default 'pending',
  note text,
  added_by text,
  updated_at timestamptz not null default now(),
  foreign key (org_id, work_order_id) references work_orders(org_id, id) on delete cascade
);

create table work_order_log (                 -- append only
  id bigint generated always as identity primary key,
  org_id uuid not null,
  work_order_id uuid not null,
  at timestamptz not null default now(),
  actor uuid,
  message text not null,
  foreign key (org_id, work_order_id) references work_orders(org_id, id) on delete cascade
);

create table roster_shifts (
  org_id uuid not null,
  technician_id uuid not null,
  weekday int not null check (weekday between 0 and 6),   -- 0 = Monday
  code text not null check (code in ('D','N','OC','OFF')),
  primary key (technician_id, weekday),
  foreign key (org_id, technician_id) references technicians(org_id, id) on delete cascade
);

create table pilot_metrics (
  org_id uuid not null references organizations(id) on delete cascade,
  week_start date not null,
  source text not null check (source in ('baseline','live','manual')),
  metrics jsonb not null,
  primary key (org_id, week_start, source)
);

create table import_batches (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  created_by uuid,
  created_at timestamptz not null default now(),
  file_name text,
  row_counts jsonb not null,
  rejected jsonb not null default '[]'::jsonb
);

create index on sites (org_id, area_id);
create index on events (org_id, occurred_at desc);
create index on events (org_id, site_id);
create index on events (org_id, site_id, occurred_at);
create index on work_orders (org_id, status, due_date);
create index on work_orders (org_id, site_id);
create index on work_orders (org_id, technician_id);
create index on credentials (org_id, technician_id);
create index on technician_areas (org_id, area_id);
create index on technician_areas (org_id, technician_id);
create index on work_order_tasks (org_id, work_order_id);
create index on work_order_log (org_id, work_order_id);
create index on roster_shifts (org_id, technician_id);
create index on memberships (user_id);
create index on import_batches (org_id);

-- ---------- Helper functions (private schema, not exposed by the API) ----------
create schema if not exists private;
revoke all on schema private from public, anon;
grant usage on schema private to authenticated;

create function private.auth_uid() returns uuid language sql stable
  set search_path = public, private as
$$ select auth.uid() $$;

create function private.is_member(o uuid) returns boolean language sql stable security definer
  set search_path = public, private as
$$ select exists (select 1 from memberships m where m.org_id = o and m.user_id = private.auth_uid()) $$;

create function private.my_role(o uuid) returns member_role language sql stable security definer
  set search_path = public, private as
$$ select role from memberships m where m.org_id = o and m.user_id = private.auth_uid() $$;

create function private.can_manage(o uuid) returns boolean language sql stable
  set search_path = public, private as
$$ select coalesce(private.my_role(o) in ('admin','manager'), false) $$;

create function private.my_technician(o uuid) returns uuid language sql stable security definer
  set search_path = public, private as
$$ select technician_id from memberships m where m.org_id = o and m.user_id = private.auth_uid() $$;

-- Reference date: today, or a fixed date set with `set app.today = '2026-10-08'`
create function private.ops_today() returns date language sql stable
  set search_path = public, private as
$$ select coalesce(nullif(current_setting('app.today', true), '')::date, current_date) $$;

-- Work order numbers (WO-1001, ...) without collisions between users
create function private.next_wo_number() returns trigger language plpgsql
  security definer set search_path = public, private as $$
begin
  if new.number is null or new.number = 0 then
    insert into work_order_counters(org_id) values (new.org_id) on conflict do nothing;
    update work_order_counters set last_number = last_number + 1
      where org_id = new.org_id returning last_number into new.number;
  end if;
  new.updated_at := now();
  return new;
end $$;
create trigger wo_number before insert or update on work_orders
  for each row execute function private.next_wo_number();

revoke execute on all functions in schema private from public, anon;
grant execute on function private.auth_uid(), private.is_member(uuid), private.my_role(uuid),
  private.can_manage(uuid), private.my_technician(uuid), private.ops_today() to authenticated;
revoke execute on function private.next_wo_number() from authenticated;

-- ---------- Row level security ----------
do $$
declare t text;
begin
  foreach t in array array['organizations','memberships','org_settings','areas','sites','technicians',
    'technician_areas','credentials','events','work_orders','work_order_tasks','work_order_log',
    'roster_shifts','pilot_metrics','import_batches','work_order_counters']
  loop execute format('alter table %I enable row level security', t); end loop;
end $$;

-- Read: any member of the organization
create policy org_read on organizations for select to authenticated using (private.is_member(id));
create policy mem_read on memberships for select to authenticated
  using (user_id = private.auth_uid() or private.can_manage(org_id));
create policy set_read on org_settings for select to authenticated using (private.is_member(org_id));
create policy set_write on org_settings for update to authenticated
  using (private.can_manage(org_id)) with check (private.can_manage(org_id));

do $$
declare t text;
begin
  foreach t in array array['areas','sites','technicians','technician_areas','credentials','events',
    'roster_shifts','pilot_metrics','work_orders','work_order_tasks','work_order_log']
  loop
    execute format('create policy %I on %I for select to authenticated using (private.is_member(org_id))', t||'_read', t);
  end loop;
  -- Master data: only managers and admins write
  foreach t in array array['areas','sites','technicians','technician_areas','credentials','events',
    'roster_shifts','pilot_metrics']
  loop
    execute format('create policy %I on %I for insert to authenticated with check (private.can_manage(org_id))', t||'_ins', t);
    execute format('create policy %I on %I for update to authenticated using (private.can_manage(org_id)) with check (private.can_manage(org_id))', t||'_upd', t);
    execute format('create policy %I on %I for delete to authenticated using (private.can_manage(org_id))', t||'_del', t);
  end loop;
end $$;

-- Work orders: managers do everything; a supervisor updates only their own
create policy wo_ins on work_orders for insert to authenticated with check (private.can_manage(org_id));
create policy wo_upd on work_orders for update to authenticated
  using (private.can_manage(org_id) or technician_id = private.my_technician(org_id))
  with check (private.can_manage(org_id) or technician_id = private.my_technician(org_id));
create policy wo_del on work_orders for delete to authenticated using (private.can_manage(org_id));

create policy wot_ins on work_order_tasks for insert to authenticated with check (
  private.can_manage(org_id) or exists (select 1 from work_orders w where w.id = work_order_id
    and w.org_id = work_order_tasks.org_id and w.technician_id = private.my_technician(w.org_id)));
create policy wot_upd on work_order_tasks for update to authenticated using (
  private.can_manage(org_id) or exists (select 1 from work_orders w where w.id = work_order_id
    and w.org_id = work_order_tasks.org_id and w.technician_id = private.my_technician(w.org_id)));
create policy wot_del on work_order_tasks for delete to authenticated using (private.can_manage(org_id));

-- The log only accepts inserts
create policy wol_ins on work_order_log for insert to authenticated
  with check (private.is_member(org_id) and actor = private.auth_uid());

create policy imp_read on import_batches for select to authenticated using (private.can_manage(org_id));
create policy imp_ins on import_batches for insert to authenticated with check (private.can_manage(org_id));

comment on table work_order_counters is 'Used only by the numbering trigger; no policies on purpose.';

-- Nobody without a session sees anything
revoke all on all tables in schema public from anon;
revoke all on all sequences in schema public from anon;

-- ---------- Readiness index (same formula as docs/readiness_index.md) ----------
create view area_readiness with (security_invoker = true) as
with ref as (select private.ops_today() as today),
sup as (
  select ta.org_id, ta.area_id, count(*) n from technician_areas ta
  join technicians t on t.id = ta.technician_id and t.active group by 1,2),
cr as (
  select ta.org_id, ta.area_id,
    avg(coalesce((select avg((c.expires_on > ref.today)::int) from credentials c
                  where c.technician_id = t.id), 1)) * 100 pct
  from technician_areas ta join technicians t on t.id = ta.technician_id and t.active, ref
  group by 1,2),
resp as (
  select s.org_id, s.area_id,
    percentile_cont(0.5) within group (order by e.first_response_min) med
  from events e join sites s on s.id = e.site_id group by 1,2),
eq as (
  select org_id, area_id, count(*) n,
    100.0 * count(*) filter (where status = 'OK') / count(*) pct
  from sites where active group by 1,2),
bl as (
  select s.org_id, s.area_id, count(*) od
  from work_orders w join sites s on s.id = w.site_id, ref
  where w.due_date < ref.today and w.status <> 'Completed' group by 1,2)
select a.org_id, a.id area_id, a.name area,
  coalesce(eq.n, 0) sites,
  cov.v coverage,
  round(coalesce(cr.pct, 0)) credentials,
  rsp.v response,
  round(coalesce(eq.pct, 100)) equipment,
  bk.v backlog,
  round(st.w_coverage*cov.v + st.w_credentials*round(coalesce(cr.pct,0)) + st.w_response*rsp.v
      + st.w_equipment*round(coalesce(eq.pct,100)) + st.w_backlog*bk.v) readiness
from areas a
join org_settings st on st.org_id = a.org_id
left join sup on sup.area_id = a.id
left join cr on cr.area_id = a.id
left join resp on resp.area_id = a.id
left join eq on eq.area_id = a.id
left join bl on bl.area_id = a.id
cross join lateral (select case coalesce(sup.n,0) when 0 then 0 when 1 then 60 when 2 then 85 else 100 end v) cov
cross join lateral (select greatest(0, least(100, round(100 - (coalesce(resp.med,0) - st.response_target_min) * st.response_penalty_per_min))) v) rsp
cross join lateral (select greatest(0, 100 - coalesce(bl.od,0) * st.backlog_penalty_per_overdue) v) bk;
