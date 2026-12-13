-- 0004: explicit grants.
-- Newer Supabase projects no longer grant table access to API roles automatically,
-- so every privilege the app relies on is granted here on purpose. Safe to run more than once.

grant usage on schema public to anon, authenticated, service_role;

-- Server (secret key = service_role): full access. It is only used by the Python API after its own checks.
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
grant execute on all functions in schema public to service_role;

-- Signed-in browser users: read only, and RLS (0002) still decides which rows.
grant select on all tables in schema public to authenticated;
revoke all on rate_limits from authenticated;
grant execute on function app_role_of(uuid), can_view_claim(uuid), can_view_receipt(uuid), is_finance(uuid)
  to authenticated;

-- Anonymous visitors: nothing.
revoke all on all tables in schema public from anon;

-- Workflow functions stay server-only (re-asserted after the blanket grant above).
revoke execute on function hit_rate_limit(text,int,int) from public, anon, authenticated;
revoke execute on function submit_claim(uuid,uuid,numeric,numeric) from public, anon, authenticated;
revoke execute on function decide_claim(uuid,uuid,text,text) from public, anon, authenticated;
revoke execute on function decide_policy_change(uuid,uuid,text,text) from public, anon, authenticated;
