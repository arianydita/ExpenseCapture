// TypeScript mirror of PRD §8 (API shapes)
export type Role = "traveller" | "manager" | "division_head" | "finance_officer" | "finance_manager";
export type Level = "high" | "medium" | "low";
export const FIELDS = ["merchant", "date", "total", "currency", "tax", "service", "others", "category"] as const;
export const OPTIONAL_AMOUNTS: readonly string[] = ["tax", "service", "others"];
export type FieldName = (typeof FIELDS)[number];

export interface Profile { id: string; name: string; email: string; role: Role; grade: "A" | "B" | "C"; department: string; manager_id: string | null; }
export interface Place { label: string; country: string; province: string | null; home?: boolean; }

export interface Claim {
  id: string; owner_id: string; purpose: string; trip_start: string; trip_end: string;
  destinations: string[]; countries: string[]; is_international: boolean; report_currency: string;
  pax_count: number; status: "draft" | "submitted" | "manager_approved" | "dh_approved" | "approved" | "rejected" | "cancelled";
  needs_division_head: boolean | null; policy_version_id: string | null; total_report: number | null;
  total_idr: number | null; last_rejection_comment: string | null; created_at: string; submitted_at: string | null;
  ever_submitted?: boolean;
}
export interface FieldRow { id: string; field: FieldName; ai_value: string | null; value: string | null; confidence: number; level: Level; source_text: string | null; reason: string | null; confirmed: boolean; }
export interface LineItem { id: string; description_en: string | null; description_original: string | null; amount: number | null; confidence: number; }
export interface Conversion { target: string; rate: number; rate_date: string; source: string; converted_amount: number; }
export interface Split { id: string; pax_id: string; percent: number | null; amount: number | null; }
export interface Receipt {
  id: string; claim_id: string; file_type: string; status: string; error: string | null; language: string | null;
  quality: { is_readable?: boolean; issues?: string[] }; fields: Record<FieldName, string | null>;
  field_rows: Record<FieldName, FieldRow>; line_items: LineItem[]; conversions: Record<string, Conversion>; splits: Split[];
  pax_ids: string[] | null;
}
export interface Flag { id: string; receipt_id: string | null; type: string; field: string | null; message: string; severity: "blocker" | "warning"; clause_ref: string | null; resolved: boolean; }
export interface Pax { id: string; name: string; department: string; is_claimant: boolean; }
export interface Approval { id: string; step: string; decision: string; comment: string | null; decided_at: string; approver_id: string; }
export interface ClaimDetail {
  claim: Claim; receipts: Receipt[]; flags: Flag[]; pax: Pax[]; approvals: Approval[];
  owner: { id: string; name: string; department: string; grade: string } | null;
  policy_version_no: number | null; can_decide: boolean; skipped?: string[];
}

export const STATUS_LABEL: Record<Claim["status"], string> = {
  draft: "Draft", submitted: "Awaiting manager", manager_approved: "Awaiting division head",
  dh_approved: "Awaiting finance", approved: "Approved", rejected: "Rejected (final)", cancelled: "Cancelled",
};

export function money(v: number | string | null | undefined, cur: string) {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return `${cur} ${n.toLocaleString("en-US", { minimumFractionDigits: cur === "IDR" ? 0 : 2, maximumFractionDigits: 2 })}`;
}
