-- 0006: let owners cancel a draft that already has approval history (kept for audit).
-- Never-submitted drafts are deleted outright by the API; submitted claims can be withdrawn to draft.
-- Safe to run more than once.
alter table claims drop constraint if exists claims_status_check;
alter table claims add constraint claims_status_check
  check (status in ('draft','submitted','manager_approved','dh_approved','approved','rejected','cancelled'));
alter table claims add column if not exists cancelled_at timestamptz;
grant all on all tables in schema public to service_role;
