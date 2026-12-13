-- 0005: service & other charges as receipt fields, per-receipt pax, "date outside trip" flag.
-- Safe to run more than once.

-- Service charge and other charges (rounding, tourism tax, surcharges...) are stored like tax.
alter table receipt_fields drop constraint if exists receipt_fields_field_check;
alter table receipt_fields add constraint receipt_fields_field_check
  check (field in ('merchant','date','total','currency','tax','service','others','category'));

-- Which of the claim's pax this receipt covers. NULL = all pax on the claim.
alter table receipts add column if not exists pax_ids uuid[];

alter table flags drop constraint if exists flags_type_check;
alter table flags add constraint flags_type_check
  check (type in ('duplicate','unreadable','missing_field','total_mismatch','low_confidence',
                  'policy_violation','late_claim','fx_unavailable','date_outside_trip'));

-- Keep the server role's access after the schema change (see 0004).
grant all on all tables in schema public to service_role;
