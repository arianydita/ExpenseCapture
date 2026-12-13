-- Database tests: workflow rules, RLS and integrity. Run by tests/test_db.py against a scratch Postgres.
\set ON_ERROR_STOP on

create or replace function pg_temp.expect_error(sql text, needle text) returns void language plpgsql as $$
begin
  begin
    execute sql;
  exception when others then
    if position(needle in sqlerrm) = 0 then
      raise exception 'expected error containing "%", got "%"', needle, sqlerrm;
    end if;
    return;
  end;
  raise exception 'expected error containing "%", but statement succeeded: %', needle, sql;
end $$;

-- people
insert into auth.users(id,email) values
 ('00000000-0000-0000-0000-00000000000a','t@x'),('00000000-0000-0000-0000-00000000000b','m@x'),
 ('00000000-0000-0000-0000-00000000000c','dh@x'),('00000000-0000-0000-0000-00000000000d','fo@x'),
 ('00000000-0000-0000-0000-00000000000e','fm@x'),('00000000-0000-0000-0000-00000000000f','t2@x');
insert into profiles(id,name,email,role,grade,department,manager_id) values
 ('00000000-0000-0000-0000-00000000000b','Maya','m@x','manager','B','Ops',null),
 ('00000000-0000-0000-0000-00000000000a','Tari','t@x','traveller','C','Ops','00000000-0000-0000-0000-00000000000b'),
 ('00000000-0000-0000-0000-00000000000c','Dewi','dh@x','division_head','A','Ops',null),
 ('00000000-0000-0000-0000-00000000000d','Fajar','fo@x','finance_officer','B','Finance',null),
 ('00000000-0000-0000-0000-00000000000e','Fitri','fm@x','finance_manager','A','Finance',null),
 ('00000000-0000-0000-0000-00000000000f','Other','t2@x','traveller','C','Sales',null);

-- policy v1 active
insert into policy_versions(id,version_no,status) values ('10000000-0000-0000-0000-000000000001',1,'active');
insert into policy_rules(policy_version_id,rule_key,rule_type,params,clause_ref,source_quote) values
 ('10000000-0000-0000-0000-000000000001','approval_threshold','approval_threshold',
  '{"amount":10000000,"currency":"IDR","extra_step":"division_head","or_international":true}','3.4','q');

-- domestic claim with one processed receipt
insert into claims(id,owner_id,purpose,trip_start,trip_end,destinations,countries,report_currency)
 values ('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','Audit','2026-11-02','2026-11-04','{surabaya}','{ID}','IDR');
insert into receipts(id,claim_id,file_path,file_type,file_size_bytes,status)
 values ('30000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','p','jpg',1000,'done');
insert into receipt_fields(receipt_id,field,ai_value,value,confidence,level)
 values ('30000000-0000-0000-0000-000000000001','total','1000000','1000000',0.4,'low');

-- 1. low-confidence field blocks submit; owner check; blockers block
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a',1000000,1000000)$$, 'low-confidence');
update receipt_fields set confirmed = true;
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000b',1000000,1000000)$$, 'forbidden');
insert into flags(id,claim_id,type,message,severity) values ('40000000-0000-0000-0000-000000000001','20000000-0000-0000-0000-000000000001','duplicate','d','blocker');
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a',1000000,1000000)$$, 'blocker');
update flags set resolved = true;

-- 2. pax rule
update claims set pax_count = 2 where id = '20000000-0000-0000-0000-000000000001';
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a',1000000,1000000)$$, 'pax details');
update claims set pax_count = 1 where id = '20000000-0000-0000-0000-000000000001';

-- 3. submit domestic under threshold: no division head step
select submit_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a',1000000,1000000);
do $$ begin
  if (select status||':'||needs_division_head::text||':'||(policy_version_id is not null)::text from claims where id='20000000-0000-0000-0000-000000000001') <> 'submitted:false:true'
  then raise exception 'submit state wrong'; end if; end $$;

-- 4. approval chain and separation of duties
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000a','approved',null)$$, 'own claim');
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000d','approved',null)$$, 'manager');
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000b','rejected','  ')$$, 'comment');
select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000b','approved',null);
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000c','approved',null)$$, 'finance officer');
select decide_claim('20000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000d','approved','ok');
do $$ begin
  if (select status from claims where id='20000000-0000-0000-0000-000000000001') <> 'approved' then raise exception 'not approved'; end if;
  if (select count(*) from approvals where claim_id='20000000-0000-0000-0000-000000000001') <> 2 then raise exception 'approvals missing'; end if;
end $$;

-- 5. international claim needs division head; rejection returns to draft with comment
insert into claims(id,owner_id,purpose,trip_start,trip_end,destinations,countries,report_currency)
 values ('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000a','Expo','2026-11-02','2026-11-04','{singapore}','{SG}','SGD');
insert into receipts(claim_id,file_path,file_type,file_size_bytes,status)
 values ('20000000-0000-0000-0000-000000000002','p2','png',1000,'done');
select submit_claim('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000a',500000,40);
select decide_claim('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000b','approved',null);
do $$ begin if (select status from claims where id='20000000-0000-0000-0000-000000000002') <> 'manager_approved' then raise exception 'dh step skipped'; end if; end $$;
select decide_claim('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000c','returned','Missing hotel invoice');
do $$ begin if (select status||':'||last_rejection_comment||':'||ever_submitted::text from claims where id='20000000-0000-0000-0000-000000000002') <> 'draft:Missing hotel invoice:true' then raise exception 'return state wrong'; end if; end $$;
-- ever_submitted cannot be switched off
update claims set ever_submitted = false where id='20000000-0000-0000-0000-000000000002';
do $$ begin if not (select ever_submitted from claims where id='20000000-0000-0000-0000-000000000002') then raise exception 'ever_submitted was cleared'; end if; end $$;

-- 5b. permanent rejection is final
insert into claims(id,owner_id,purpose,trip_start,trip_end,destinations,countries,report_currency)
 values ('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000a','Personal','2026-11-02','2026-11-03','{batam}','{ID}','IDR');
insert into receipts(claim_id,file_path,file_type,file_size_bytes,status)
 values ('20000000-0000-0000-0000-000000000003','p3','png',1000,'done');
select submit_claim('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000a',100000,100000);
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000b','rejected','')$$, 'comment');
select decide_claim('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000b','rejected','Not a business trip');
do $$ begin if (select status from claims where id='20000000-0000-0000-0000-000000000003') <> 'rejected' then raise exception 'final reject state wrong'; end if; end $$;
select pg_temp.expect_error($$select decide_claim('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000b','approved',null)$$, 'not awaiting');
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000a',1,1)$$, 'draft');

-- 6. 10-receipt limit and file size limit
insert into receipts(claim_id,file_path,file_type,file_size_bytes)
 select '20000000-0000-0000-0000-000000000002','x'||g,'jpg',10 from generate_series(1,9) g;
select pg_temp.expect_error($$insert into receipts(claim_id,file_path,file_type,file_size_bytes) values ('20000000-0000-0000-0000-000000000002','x11','jpg',10)$$, 'at most 10');
select pg_temp.expect_error($$insert into receipts(claim_id,file_path,file_type,file_size_bytes) values ('20000000-0000-0000-0000-000000000001','big','jpg',2000000)$$, 'check constraint');

-- 7. policy change: two-person rule
insert into policy_versions(id,version_no,status) values ('10000000-0000-0000-0000-000000000002',2,'pending');
insert into policy_change_requests(id,proposed_version_id,proposed_by) values
 ('50000000-0000-0000-0000-000000000001','10000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000d');
select pg_temp.expect_error($$select decide_policy_change('50000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000d','approved',null)$$, 'finance manager');
select decide_policy_change('50000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-00000000000e','approved',null);
do $$ begin
  if (select status from policy_versions where version_no=2) <> 'active' or (select status from policy_versions where version_no=1) <> 'superseded'
  then raise exception 'version switch failed'; end if;
  if (select policy_version_id from claims where id='20000000-0000-0000-0000-000000000001') <> '10000000-0000-0000-0000-000000000001'
  then raise exception 'claim lost its recorded policy version'; end if;
end $$;
insert into policy_versions(id,version_no,status) values ('10000000-0000-0000-0000-000000000003',3,'pending');
insert into policy_change_requests(id,proposed_version_id,proposed_by) values
 ('50000000-0000-0000-0000-000000000002','10000000-0000-0000-0000-000000000003','00000000-0000-0000-0000-00000000000e');
select pg_temp.expect_error($$select decide_policy_change('50000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000e','approved',null)$$, 'own proposal');

-- 8. audit log is append-only
select pg_temp.expect_error($$update audit_log set action = 'x'$$, 'append-only');
select pg_temp.expect_error($$delete from audit_log$$, 'append-only');

-- 9. RLS as browser roles
grant usage on schema public to authenticated;
set role authenticated;
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-00000000000a', false);
do $$ begin if (select count(*) from claims) <> 3 then raise exception 'owner should see own 3 claims'; end if; end $$;
select pg_temp.expect_error($$insert into claims(owner_id,purpose,trip_start,trip_end,destinations,countries,report_currency) values ('00000000-0000-0000-0000-00000000000a','x','2026-01-01','2026-01-01','{jakarta}','{ID}','IDR')$$, 'permission denied');
select pg_temp.expect_error($$update receipt_fields set value = '1'$$, 'permission denied');
select pg_temp.expect_error($$select submit_claim('20000000-0000-0000-0000-000000000002','00000000-0000-0000-0000-00000000000a',1,1)$$, 'permission denied');
select pg_temp.expect_error($$select * from rate_limits$$, 'permission denied');
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-00000000000b', false);
do $$ begin if (select count(*) from claims) <> 2 then raise exception 'manager sees only non-draft claims of reports (approved + rejected)'; end if; end $$;
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-00000000000f', false);
do $$ begin
  if (select count(*) from claims) <> 0 then raise exception 'other traveller must see nothing'; end if;
  if (select count(*) from receipts) <> 0 then raise exception 'other traveller must see no receipts'; end if;
  if (select count(*) from audit_log) <> 0 then raise exception 'audit log hidden from travellers'; end if;
end $$;
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-00000000000d', false);
do $$ begin if (select count(*) from claims) <> 2 then raise exception 'finance sees non-draft claims only'; end if; end $$;
reset role;
select 'ALL DB TESTS PASSED';
