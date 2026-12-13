-- 0007: approvers can "return for correction" (back to draft) or "reject permanently" (final, read-only).
-- Also remembers whether a claim ever entered the approval chain, so it can never be deleted afterwards.
-- Safe to run more than once.

-- 1. Approval decisions: 'returned' = sent back for correction, 'rejected' = final.
alter table approvals drop constraint if exists approvals_decision_check;
update approvals set decision = 'returned' where decision = 'rejected'
  and claim_id in (select id from claims where status <> 'rejected');   -- earlier rejections were all returns
alter table approvals add constraint approvals_decision_check check (decision in ('approved','returned','rejected'));

-- 2. "Has this claim ever been submitted?" - set automatically, never cleared (withdraw keeps it).
alter table claims add column if not exists ever_submitted boolean not null default false;
update claims set ever_submitted = true
  where ever_submitted = false and (submitted_at is not null or status <> 'draft'
        or exists (select 1 from approvals a where a.claim_id = claims.id));

create or replace function mark_ever_submitted() returns trigger language plpgsql as $$
begin
  if new.status <> 'draft' then new.ever_submitted := true; end if;          -- seeded/imported rows too
  if tg_op = 'UPDATE' and old.ever_submitted then new.ever_submitted := true; end if;  -- cannot be switched off
  return new;
end $$;
drop trigger if exists claims_ever_submitted on claims;
create trigger claims_ever_submitted before insert or update on claims for each row execute function mark_ever_submitted();

-- 3. Decision workflow with the two kinds of "no".
create or replace function decide_claim(p_claim uuid, p_actor uuid, p_decision text, p_comment text)
returns claims language plpgsql security definer set search_path = public as $$
declare c claims; r app_role; owner_mgr uuid; step text; next_status text;
begin
  if p_decision not in ('approved','returned','rejected') then raise exception 'invalid decision'; end if;
  if p_decision in ('returned','rejected') and coalesce(trim(p_comment),'') = '' then
    raise exception 'a comment is required to return or reject';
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
    status = case p_decision when 'returned' then 'draft' when 'rejected' then 'rejected' else next_status end,
    last_rejection_comment = case when p_decision in ('returned','rejected') then p_comment else last_rejection_comment end,
    updated_at = now()
  where id = p_claim returning * into c;

  insert into audit_log(actor_id, action, entity, entity_id, after)
  values (p_actor, 'claim.' || p_decision || '.' || step, 'claims', p_claim, to_jsonb(c));
  return c;
end $$;
revoke execute on function decide_claim(uuid,uuid,text,text) from public, anon, authenticated;
grant execute on function decide_claim(uuid,uuid,text,text) to service_role;
grant all on all tables in schema public to service_role;
