"use client";
import type { Claim, Flag, Level } from "@/lib/types";
import { STATUS_LABEL } from "@/lib/types";

const LEVEL_STYLE: Record<Level, string> = {
  high: "bg-emerald-50 text-emerald-800 ring-emerald-600/30",
  medium: "bg-amber-50 text-amber-900 ring-amber-600/30",
  low: "bg-red-50 text-red-800 ring-red-600/30",
};

/** Confidence is always shown as text + colour, never colour alone (PRD §6). */
export function ConfidenceBadge({ level, confirmed }: { level: Level; confirmed?: boolean }) {
  if (confirmed) return <span className="inline-flex rounded-md bg-sky-50 px-1.5 py-0.5 text-[11px] font-medium text-sky-800 ring-1 ring-inset ring-sky-600/30">Checked</span>;
  const text = { high: "High", medium: "Medium", low: "Low" }[level];
  return <span className={`inline-flex rounded-md px-1.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${LEVEL_STYLE[level]}`}>{text}</span>;
}

const FLAG_LABEL: Record<string, string> = {
  duplicate: "Duplicate", unreadable: "Unreadable", missing_field: "Missing", total_mismatch: "Total mismatch",
  low_confidence: "Low confidence", policy_violation: "Policy", late_claim: "Late", fx_unavailable: "Rate unavailable",
  date_outside_trip: "Date outside trip",
};

export function FlagChip({ flag }: { flag: Flag }) {
  const style = flag.resolved ? "bg-slate-100 text-slate-600 ring-slate-400/30 line-through"
    : flag.severity === "blocker" ? "bg-red-50 text-red-800 ring-red-600/30" : "bg-amber-50 text-amber-900 ring-amber-600/30";
  return (
    <span className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium ring-1 ring-inset ${style}`}>
      <span aria-hidden>{flag.severity === "blocker" ? "⛔" : "⚠️"}</span>
      {flag.severity === "blocker" ? "Must fix: " : ""}{FLAG_LABEL[flag.type] || flag.type}
    </span>
  );
}

export function StatusChip({ status }: { status: Claim["status"] }) {
  const style = status === "approved" ? "bg-emerald-50 text-emerald-800" : status === "draft" ? "bg-slate-100 text-slate-700"
    : status === "cancelled" ? "bg-slate-100 text-slate-500 line-through" : "bg-sky-50 text-sky-800";
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${style}`}>{STATUS_LABEL[status]}</span>;
}

export function ErrorBanner({ message, onClose }: { message: string | null; onClose?: () => void }) {
  if (!message) return null;
  return (
    <div role="alert" className="mb-4 flex items-start justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
      <span>{message}</span>
      {onClose && <button className="text-red-700 underline" onClick={onClose}>Dismiss</button>}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-10 text-center">
      <p className="font-medium text-slate-800">{title}</p>
      {children && <div className="mt-3">{children}</div>}
    </div>
  );
}

export function Spinner({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm text-slate-600" role="status">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-brand" aria-hidden />
      {label}
    </span>
  );
}
