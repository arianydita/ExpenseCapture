-- ExpenseCapture schema (PRD v1.1 §8.3)
-- Deviation from PRD: claims.countries (ISO 3166-1 alpha-2) added so the
-- "international destination" approval rule can be evaluated without parsing text.

create extension if not exists pgcrypto;

-- ===== Identity =====
create type app_role as enum ('traveller','manager','division_head','finance_officer','finance_manager');

create table profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  name text not null,
  email text not null unique,
  role app_role not null,
  grade char(1) not null check (grade in ('A','B','C')),
  department text not null,
  manager_id uuid references profiles(id),
  created_at timestamptz not null default now()
);

-- ===== Policy (versioned, produced by the Policy Converter) =====
create table policy_documents (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  doc_version text not null,
  file_path text not null,
  sha256 text not null,
  uploaded_by uuid not null references profiles(id),
  uploaded_at timestamptz not null default now()
);

create table policy_versions (
  id uuid primary key default gen_random_uuid(),
  version_no int not null unique,
  document_id uuid references policy_documents(id),
  status text not null check (status in ('pending','active','superseded','rejected')),
  effective_from date,
  approved_by uuid references profiles(id),
  approved_at timestamptz,
  created_at timestamptz not null default now()
);
create unique index one_active_policy on policy_versions ((status)) where status = 'active';

create table policy_rules (
  id uuid primary key default gen_random_uuid(),
  policy_version_id uuid not null references policy_versions(id) on delete cascade,
  rule_key text not null,
  rule_type text not null,
  params jsonb not null,
  clause_ref text not null,
  source_quote text not null,
  active boolean not null default true,
  unique (policy_version_id, rule_key)
);

create table policy_conversion_runs (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null references policy_documents(id),
  started_by uuid not null references profiles(id),
  model text not null,
  prompt_version text not null,
  status text not null check (status in ('running','completed','failed')),
  sections_total int, sections_parsed int,
  error text,
  started_at timestamptz not null default now(), finished_at timestamptz
);

create table policy_rule_candidates (
  id uuid primary key default gen_random_uuid(),
  run_id uuid not null references policy_conversion_runs(id) on delete cascade,
  rule_key text not null,
  rule_type text not null,
  params jsonb not null,
  clause_ref text not null,
  source_quote text not null,
  confidence numeric(3,2) not null check (confidence between 0 and 1),
  numbers_verified boolean not null,
  diff_status text not null check (diff_status in ('new','changed','unchanged','removed')),
  review_status text not null default 'pending'
    check (review_status in ('pending','accepted','edited','rejected')),
  reviewed_by uuid references profiles(id),
  reviewed_at timestamptz
);

create table policy_change_requests (
  id uuid primary key default gen_random_uuid(),
  run_id uuid references policy_conversion_runs(id),
  proposed_version_id uuid not null references policy_versions(id),
  proposed_by uuid not null references profiles(id),
  status text not null default 'pending' check (status in ('pending','approved','rejected')),
  reviewed_by uuid references profiles(id),
  comment text,
  created_at timestamptz not null default now(), reviewed_at timestamptz,
  check (reviewed_by is null or reviewed_by <> proposed_by)
);

-- ===== Claims =====
create table claims (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references profiles(id),
  purpose text not null check (length(purpose) <= 500),
  trip_start date not null, trip_end date not null check (trip_end >= trip_start),
  destinations text[] not null,              -- place keys, e.g. {singapore, batam}
  countries text[] not null,                 -- ISO alpha-2, e.g. {SG, ID}
  is_international boolean generated always as (not (countries <@ array['ID']::text[])) stored,
  report_currency char(3) not null,
  pax_count int not null default 1 check (pax_count >= 1),
  status text not null default 'draft'
    check (status in ('draft','submitted','manager_approved','dh_approved','approved','rejected')),
  needs_division_head boolean,
  policy_version_id uuid references policy_versions(id),
  total_report numeric(18,2), total_idr numeric(18,2),
  last_rejection_comment text,
  created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
  submitted_at timestamptz
);
create index claims_owner_idx on claims(owner_id);
create index claims_status_idx on claims(status);

create table claim_pax (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references claims(id) on delete cascade,
  name text not null check (length(trim(name)) > 0 and length(name) <= 120),
  department text not null check (length(trim(department)) > 0 and length(department) <= 120),
  is_claimant boolean not null default false
);

create table receipts (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references claims(id) on delete cascade,
  file_path text not null,
  file_type text not null check (file_type in ('jpg','png','pdf')),
  file_size_bytes int not null check (file_size_bytes > 0 and file_size_bytes <= 1048576),
  sha256 text,
  perceptual_hash text,
  language text,
  quality jsonb not null default '{}',
  status text not null default 'uploaded'
    check (status in ('uploaded','extracting','converting','checking','done','failed')),
  error text,
  extraction_raw jsonb,
  model text, prompt_version text,
  created_at timestamptz not null default now()
);
create index receipts_claim_idx on receipts(claim_id);

create function enforce_receipt_limit() returns trigger language plpgsql as $$
begin
  if (select count(*) from receipts where claim_id = new.claim_id) >= 10 then
    raise exception 'A claim may contain at most 10 receipts';
  end if;
  return new;
end $$;
create trigger receipts_limit before insert on receipts
  for each row execute function enforce_receipt_limit();

create table receipt_fields (
  id uuid primary key default gen_random_uuid(),
  receipt_id uuid not null references receipts(id) on delete cascade,
  field text not null check (field in ('merchant','date','total','currency','tax','category')),
  ai_value text,
  value text,
  confidence numeric(3,2) not null check (confidence between 0 and 1),
  level text not null check (level in ('high','medium','low')),
  source_text text, reason text,
  confirmed boolean not null default false,
  edited_by uuid references profiles(id), edited_at timestamptz,
  unique (receipt_id, field)
);

create table line_items (
  id uuid primary key default gen_random_uuid(),
  receipt_id uuid not null references receipts(id) on delete cascade,
  description_en text, description_original text,
  amount numeric(18,2), confidence numeric(3,2) not null
);

create table fx_rates (
  requested_date date not null, base char(3) not null, quote char(3) not null,
  rate_date date not null,
  rate numeric(24,12) not null check (rate > 0),
  source text not null default 'frankfurter', fetched_at timestamptz not null default now(),
  primary key (requested_date, base, quote)
);

create table receipt_conversions (
  receipt_id uuid not null references receipts(id) on delete cascade,
  target char(3) not null,
  rate numeric(24,12) not null, rate_date date not null, source text not null,
  converted_amount numeric(18,2) not null,
  primary key (receipt_id, target)
);

create table flags (
  id uuid primary key default gen_random_uuid(),
  receipt_id uuid references receipts(id) on delete cascade,
  claim_id uuid not null references claims(id) on delete cascade,
  type text not null check (type in ('duplicate','unreadable','missing_field','total_mismatch',
    'low_confidence','policy_violation','late_claim','fx_unavailable')),
  field text, message text not null,
  severity text not null check (severity in ('blocker','warning')),
  rule_id uuid references policy_rules(id), policy_version_id uuid references policy_versions(id),
  clause_ref text,
  resolved boolean not null default false, resolved_by uuid references profiles(id),
  created_at timestamptz not null default now()
);
create index flags_claim_idx on flags(claim_id);

create table split_shares (
  id uuid primary key default gen_random_uuid(),
  receipt_id uuid not null references receipts(id) on delete cascade,
  pax_id uuid not null references claim_pax(id) on delete cascade,
  percent numeric(5,2), amount numeric(18,2),
  check ((percent is null) <> (amount is null))
);

create table approvals (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references claims(id) on delete cascade,
  approver_id uuid not null references profiles(id),
  step text not null check (step in ('manager','division_head','finance_officer')),
  decision text not null check (decision in ('approved','rejected')),
  comment text check (length(comment) <= 1000),
  decided_at timestamptz not null default now()
);

create table chat_messages (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references claims(id) on delete cascade,
  role text not null check (role in ('user','agent','system')),
  content text not null check (length(content) <= 4000),
  created_at timestamptz not null default now()
);

create table spending_queries (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references profiles(id),
  question text not null check (length(question) <= 500),
  structured_filter jsonb not null,
  sql_template text not null,
  result_value numeric(18,2), receipt_ids uuid[] not null,
  created_at timestamptz not null default now()
);

create table audit_log (
  id bigint generated always as identity primary key,
  actor_id uuid references profiles(id),
  action text not null,
  entity text not null, entity_id uuid,
  before jsonb, after jsonb,
  ip inet, created_at timestamptz not null default now()
);

create table rate_limits (
  bucket text not null,
  window_start timestamptz not null,
  hits int not null default 0,
  primary key (bucket, window_start)
);

-- Read-only reporting view (respects RLS of the caller)
create view v_receipt_facts with (security_invoker = true) as
select r.id as receipt_id, r.claim_id, c.owner_id, c.status as claim_status,
       c.report_currency,
       max(case when f.field = 'merchant' then f.value end) as merchant,
       max(case when f.field = 'date' then f.value end) as receipt_date,
       max(case when f.field = 'category' then f.value end) as category,
       max(case when f.field = 'currency' then f.value end) as currency,
       max(case when f.field = 'total' then f.value end) as total_original,
       max(rc_idr.converted_amount) as total_idr,
       max(rc_rep.converted_amount) as total_report
from receipts r
join claims c on c.id = r.claim_id
left join receipt_fields f on f.receipt_id = r.id
left join receipt_conversions rc_idr on rc_idr.receipt_id = r.id and rc_idr.target = 'IDR'
left join receipt_conversions rc_rep on rc_rep.receipt_id = r.id and rc_rep.target = c.report_currency
group by r.id, r.claim_id, c.owner_id, c.status, c.report_currency;
