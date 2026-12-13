-- Workflow functions (PRD §8 US8, US11; §15 A01, A08)
-- Called only by the Python API with the service role, passing the verified actor id.

create or replace function hit_rate_limit(p_bucket text, p_limit int, p_window_seconds int)
returns boolean language plpgsql security definer set search_path = public as $$
declare w timestamptz := to_timestamp(floor(extract(epoch from now()) / p_window_seconds) * p_window_seconds);
        n int;
begin
  insert into rate_limits(bucket, window_start, hits) values (p_bucket, w, 1)
  on conflict (bucket, window_start) do update set hits = rate_limits.hits + 1
  returning hits into n;
  delete from rate_limits where window_start < now() - interval '1 day';
  return n <= p_limit;   -- true = allowed
end $$;

create or replace function submit_claim(p_claim uuid, p_actor uuid, p_total_idr numeric, p_total_report numeric)
returns claims language plpgsql security definer set search_path = public as $$
declare c claims; v uuid; blockers int; pax_rows int; threshold numeric := 10000000;
begin
  select * into c from claims where id = p_claim for update;
  if c.id is null then raise exception 'claim not found'; end if;
  if c.owner_id <> p_actor then raise exception 'forbidden'; end if;
  if c.status <> 'draft' then raise exception 'only draft claims can be submitted'; end if;

  select count(*) into blockers from flags
   where claim_id = p_claim and severity = 'blocker' and not resolved;
  if blockers > 0 then raise exception 'unresolved blocker flags: %', blockers; end if;

  if exists (select 1 from receipt_fields f join receipts r on r.id = f.receipt_id
             where r.claim_id = p_claim and f.level = 'low' and not f.confirmed and f.value is not null) then
    raise exception 'low-confidence fields must be confirmed';
  end if;
  if not exists (select 1 from receipts where claim_id = p_claim) then
    raise exception 'claim has no receipts';
  end if;
  if exists (select 1 from receipts where claim_id = p_claim and status <> 'done') then
    raise exception 'all receipts must finish processing';
  end if;

  select count(*) into pax_rows from claim_pax where claim_id = p_claim;
  if c.pax_count > 1 and pax_rows <> c.pax_count then
    raise exception 'pax details required for each of % pax', c.pax_count;
  end if;

  select id into v from policy_versions where status = 'active';
  select coalesce((params->>'amount')::numeric, threshold) into threshold
    from policy_rules where policy_version_id = v and rule_type = 'approval_threshold' limit 1;

  update claims set status = 'submitted', submitted_at = now(), updated_at = now(),
         policy_version_id = v, total_idr = p_total_idr, total_report = p_total_report,
         needs_division_head = (coalesce(p_total_idr,0) > coalesce(threshold,10000000) or is_international)
   where id = p_claim returning * into c;
  insert into audit_log(actor_id, action, entity, entity_id, after)
  values (p_actor, 'claim.submit', 'claims', p_claim, to_jsonb(c));
  return c;
end $$;

create or replace function decide_claim(p_claim uuid, p_actor uuid, p_decision text, p_comment text)
returns claims language plpgsql security definer set search_path = public as $$
declare c claims; r app_role; owner_mgr uuid; step text; next_status text;
begin
  if p_decision not in ('approved','rejected') then raise exception 'invalid decision'; end if;
  if p_decision = 'rejected' and coalesce(trim(p_comment),'') = '' then
    raise exception 'a comment is required to reject';
  end if;
  select * into c from claims where id = p_claim for update;
  if c.id is null then raise exception 'claim not found'; end if;
  if c.owner_id = p_actor then raise exception 'you cannot approve your own claim'; end if;
  r := app_role_of(p_actor);
  select manager_id into owner_mgr from profiles where id = c.owner_id;

  if c.status = 'submitted' then
    step := 'manager';
    if owner_mgr is distinct from p_actor then raise exception 'only the owner''s manager can decide this step'; end if;
    next_status := case when c.needs_division_head then 'manager_approved' else 'dh_approved' end;
  elsif c.status = 'manager_approved' then
    step := 'division_head';
    if r <> 'division_head' then raise exception 'division head required'; end if;
    next_status := 'dh_approved';
  elsif c.status = 'dh_approved' then
    step := 'finance_officer';
    if r <> 'finance_officer' then raise exception 'finance officer required'; end if;
    next_status := 'approved';
  else
    raise exception 'claim is not awaiting a decision';
  end if;

  insert into approvals(claim_id, approver_id, step, decision, comment)
  values (p_claim, p_actor, step, p_decision, nullif(trim(p_comment),''));

  update claims set
    status = case when p_decision = 'rejected' then 'draft' else next_status end,
    last_rejection_comment = case when p_decision = 'rejected' then p_comment else last_rejection_comment end,
    updated_at = now()
  where id = p_claim returning * into c;

  insert into audit_log(actor_id, action, entity, entity_id, after)
  values (p_actor, 'claim.' || p_decision || '.' || step, 'claims', p_claim, to_jsonb(c));
  return c;
end $$;

create or replace function decide_policy_change(p_cr uuid, p_actor uuid, p_decision text, p_comment text)
returns policy_change_requests language plpgsql security definer set search_path = public as $$
declare cr policy_change_requests;
begin
  if app_role_of(p_actor) <> 'finance_manager' then raise exception 'finance manager required'; end if;
  if p_decision not in ('approved','rejected') then raise exception 'invalid decision'; end if;
  if p_decision = 'rejected' and coalesce(trim(p_comment),'') = '' then
    raise exception 'a comment is required to reject';
  end if;
  select * into cr from policy_change_requests where id = p_cr for update;
  if cr.id is null or cr.status <> 'pending' then raise exception 'change request not pending'; end if;
  if cr.proposed_by = p_actor then raise exception 'you cannot approve your own proposal'; end if;

  if p_decision = 'approved' then
    update policy_versions set status = 'superseded' where status = 'active';
    update policy_versions set status = 'active', approved_by = p_actor, approved_at = now(),
           effective_from = current_date
     where id = cr.proposed_version_id;
  else
    update policy_versions set status = 'rejected' where id = cr.proposed_version_id;
  end if;

  update policy_change_requests set status = p_decision, reviewed_by = p_actor,
         reviewed_at = now(), comment = nullif(trim(p_comment),'')
   where id = p_cr returning * into cr;
  insert into audit_log(actor_id, action, entity, entity_id, after)
  values (p_actor, 'policy.' || p_decision, 'policy_change_requests', p_cr, to_jsonb(cr));
  return cr;
end $$;

-- Only the service role (the API) may call workflow functions.
revoke execute on function hit_rate_limit(text,int,int) from public, anon, authenticated;
revoke execute on function submit_claim(uuid,uuid,numeric,numeric) from public, anon, authenticated;
revoke execute on function decide_claim(uuid,uuid,text,text) from public, anon, authenticated;
revoke execute on function decide_policy_change(uuid,uuid,text,text) from public, anon, authenticated;
