-- Row-level security (PRD §8.3, §15.2 A01)
-- Design: the browser READS through RLS. All WRITES go through the Python API,
-- which verifies the user's JWT, checks role/ownership, and uses the service role.
-- Therefore authenticated users get SELECT policies only.

create or replace function app_role_of(p_user uuid) returns app_role
language sql stable security definer set search_path = public as $$
  select role from profiles where id = p_user
$$;

create or replace function can_view_claim(p_claim uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (
    select 1 from claims c
    left join profiles o on o.id = c.owner_id
    where c.id = p_claim and (
      c.owner_id = auth.uid()
      or (c.status <> 'draft' and o.manager_id = auth.uid())
      or (c.status <> 'draft' and app_role_of(auth.uid()) in ('division_head','finance_officer','finance_manager'))
    )
  )
$$;

create or replace function can_view_receipt(p_receipt uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select can_view_claim((select claim_id from receipts where id = p_receipt))
$$;

create or replace function is_finance(p_user uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select app_role_of(p_user) in ('finance_officer','finance_manager')
$$;

do $$
declare t text;
begin
  foreach t in array array['profiles','policy_documents','policy_versions','policy_rules',
    'policy_conversion_runs','policy_rule_candidates','policy_change_requests','claims','claim_pax',
    'receipts','receipt_fields','line_items','fx_rates','receipt_conversions','flags','split_shares',
    'approvals','chat_messages','spending_queries','audit_log','rate_limits']
  loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
  end loop;
end $$;

-- profiles: everyone signed in can see names/roles (needed for approver display)
create policy profiles_read on profiles for select to authenticated using (true);

-- policy: everyone reads versions and rules; finance reads documents, runs, candidates, CRs
create policy pv_read on policy_versions for select to authenticated using (true);
create policy pr_read on policy_rules for select to authenticated using (true);
create policy pd_read on policy_documents for select to authenticated using (is_finance(auth.uid()));
create policy pcr_runs_read on policy_conversion_runs for select to authenticated using (is_finance(auth.uid()));
create policy prc_read on policy_rule_candidates for select to authenticated using (is_finance(auth.uid()));
create policy pchg_read on policy_change_requests for select to authenticated using (is_finance(auth.uid()));

-- claims and children
create policy claims_read on claims for select to authenticated using (can_view_claim(id));
create policy pax_read on claim_pax for select to authenticated using (can_view_claim(claim_id));
create policy receipts_read on receipts for select to authenticated using (can_view_claim(claim_id));
create policy fields_read on receipt_fields for select to authenticated using (can_view_receipt(receipt_id));
create policy li_read on line_items for select to authenticated using (can_view_receipt(receipt_id));
create policy conv_read on receipt_conversions for select to authenticated using (can_view_receipt(receipt_id));
create policy flags_read on flags for select to authenticated using (can_view_claim(claim_id));
create policy splits_read on split_shares for select to authenticated using (can_view_receipt(receipt_id));
create policy approvals_read on approvals for select to authenticated using (can_view_claim(claim_id));
create policy chat_read on chat_messages for select to authenticated using (can_view_claim(claim_id));
create policy fx_read on fx_rates for select to authenticated using (true);
create policy sq_read on spending_queries for select to authenticated using (user_id = auth.uid());
create policy audit_read on audit_log for select to authenticated using (is_finance(auth.uid()));
-- rate_limits: no policies (service role only)

-- Defence in depth: no direct writes from the browser roles.
revoke insert, update, delete on all tables in schema public from anon, authenticated;
revoke all on all tables in schema public from anon;
grant select on all tables in schema public to authenticated;
grant select on v_receipt_facts to authenticated;
revoke all on rate_limits from authenticated;  -- service role only

-- audit_log is append-only even for the service role
create or replace function audit_log_immutable() returns trigger language plpgsql as $$
begin raise exception 'audit_log is append-only'; end $$;
create trigger audit_no_update before update or delete on audit_log
  for each row execute function audit_log_immutable();

-- Storage: private bucket for receipts and policy documents
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('receipts', 'receipts', false, 1048576, array['image/jpeg','image/png','application/pdf'])
on conflict (id) do nothing;
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('policies', 'policies', false, 5242880,
        array['application/pdf','text/markdown','text/plain',
              'application/vnd.openxmlformats-officedocument.wordprocessingml.document'])
on conflict (id) do nothing;
-- Uploads use short-lived signed upload URLs created by the API (service role);
-- no storage policies are granted to browser roles.
