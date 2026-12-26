-- Isolation test for schema.sql. Paste it into the Supabase SQL editor.
-- It creates temporary users and data, checks who can see and change what,
-- and ALWAYS ends with an error that rolls everything back. Nothing is kept.
-- The "error" at the end is the report: read the lines it prints.
-- Each line should match its "expected" value.

do $$
declare
  res text[] := '{}';
  ua uuid := gen_random_uuid(); us uuid := gen_random_uuid(); ub uuid := gen_random_uuid(); uo uuid := gen_random_uuid();
  oa uuid := gen_random_uuid(); ob uuid := gen_random_uuid();
  ar uuid; st uuid; t1 uuid; t2 uuid; w_own uuid; w_oth uuid;
  n int; n1 bigint; n2 bigint;
begin
  insert into auth.users(id, aud, role, email) values
    (ua,'authenticated','authenticated','manager-a@test.local'),
    (us,'authenticated','authenticated','supervisor-a@test.local'),
    (ub,'authenticated','authenticated','manager-b@test.local'),
    (uo,'authenticated','authenticated','outsider@test.local');
  insert into organizations(id,name) values (oa,'Org A'),(ob,'Org B');
  insert into org_settings(org_id) values (oa),(ob);
  insert into areas(org_id,name) values (oa,'Area 1') returning id into ar;
  insert into sites(org_id,external_id,name,site_type,area_id,service_plan,status)
    values (oa,'S-1','Site','Office',ar,'Daily','OK') returning id into st;
  insert into technicians(org_id,external_id,name,role,shift,status)
    values (oa,'T-1','Supervisor One','Supervisor','Day','Available') returning id into t1;
  insert into technicians(org_id,external_id,name,role,shift,status)
    values (oa,'T-2','Supervisor Two','Supervisor','Day','Available') returning id into t2;
  insert into technician_areas(org_id,technician_id,area_id) values (oa,t1,ar);
  insert into memberships(org_id,user_id,role,technician_id)
    values (oa,ua,'manager',null),(oa,us,'supervisor',t1),(ob,ub,'manager',null);
  insert into work_orders(org_id,site_id,type,priority,due_date,technician_id,status)
    values (oa,st,'X','Normal',current_date-3,t1,'Scheduled') returning id into w_own;
  insert into work_orders(org_id,site_id,type,priority,due_date,technician_id,status)
    values (oa,st,'X','Normal',current_date+3,t2,'Scheduled') returning id into w_oth;

  -- Manager of org A
  perform set_config('request.jwt.claims', json_build_object('sub',ua,'role','authenticated')::text, true);
  set local role authenticated;
  select count(*) into n from sites; res := array_append(res, 'manager A sees sites: '||n||' (expected 1)');
  select count(*) into n from area_readiness; res := array_append(res, 'manager A sees index rows: '||n||' (expected 1)');
  insert into work_orders(org_id,site_id,type,priority,due_date,status) values (oa,st,'Y','Normal',current_date,'Unassigned') returning number into n1;
  insert into work_orders(org_id,site_id,type,priority,due_date,status) values (oa,st,'Y','Normal',current_date,'Unassigned') returning number into n2;
  res := array_append(res, 'order numbers are consecutive: '||n1||','||n2||' ok='||(n2=n1+1));
  begin insert into areas(org_id,name) values (ob,'hack'); res := array_append(res, 'FAIL: manager A wrote into org B');
  exception when others then res := array_append(res, 'manager A cannot write into org B: ok'); end;
  reset role;

  -- Manager of org B
  perform set_config('request.jwt.claims', json_build_object('sub',ub,'role','authenticated')::text, true);
  set local role authenticated;
  select count(*) into n from sites; res := array_append(res, 'manager B sees org A sites: '||n||' (expected 0)');
  select count(*) into n from work_orders; res := array_append(res, 'manager B sees org A orders: '||n||' (expected 0)');
  reset role;

  -- User with no membership
  perform set_config('request.jwt.claims', json_build_object('sub',uo,'role','authenticated')::text, true);
  set local role authenticated;
  select count(*) into n from work_orders; res := array_append(res, 'outsider sees orders: '||n||' (expected 0)');
  reset role;

  -- Supervisor of org A
  perform set_config('request.jwt.claims', json_build_object('sub',us,'role','authenticated')::text, true);
  set local role authenticated;
  update work_orders set status='In progress' where id=w_own; get diagnostics n = row_count;
  res := array_append(res, 'supervisor updates own order: '||n||' (expected 1)');
  update work_orders set status='In progress' where id=w_oth; get diagnostics n = row_count;
  res := array_append(res, 'supervisor updates another order: '||n||' (expected 0)');
  update sites set name='x'; get diagnostics n = row_count;
  res := array_append(res, 'supervisor edits sites: '||n||' (expected 0)');
  begin insert into work_orders(org_id,site_id,type,priority,due_date,status) values (oa,st,'Z','Normal',current_date,'Unassigned');
    res := array_append(res, 'FAIL: supervisor created an order');
  exception when others then res := array_append(res, 'supervisor cannot create orders: ok'); end;
  begin perform private.next_wo_number(); res := array_append(res, 'FAIL: users can call next_wo_number');
  exception when others then res := array_append(res, 'users cannot call next_wo_number: ok'); end;
  reset role;

  -- No session
  set local role anon;
  begin select count(*) into n from sites; res := array_append(res, 'FAIL: anon read sites');
  exception when others then res := array_append(res, 'anon has no access to tables: ok'); end;
  reset role;

  raise exception E'RESULTS\n%', array_to_string(res, E'\n');
end $$;
