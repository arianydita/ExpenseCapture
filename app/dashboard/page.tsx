"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { RequireRole } from "@/components/Shell";
import { CATEGORY_LABEL, ColouredBars, StackedSpend, categoryColor, type PeriodRow } from "@/components/charts";
import { EmptyState, ErrorBanner, Spinner, StatusChip } from "@/components/ui";
import { api } from "@/lib/api";
import { removeClaim, removeLabel } from "@/lib/claimActions";
import { isAwaitingMe } from "@/lib/awaiting";
import { useSession } from "@/lib/session";
import { supabase } from "@/lib/supabase";
import { STATUS_LABEL, money, type Claim } from "@/lib/types";

type Row = Claim & { owner: { name: string; manager_id: string | null } | null };
type Split = { total: string; by_category: Record<string, string> };
type Summary = { currency: string; by_category: { category: string; total: string }[];
  by_week: ({ week_start: string; week_end: string } & Split)[]; by_month: ({ month: string } & Split)[] };
type Answer = { answer: string; value: string | number | null; receipt_ids: string[]; breakdown: Record<string, string> | null };

export default function DashboardPage() {
  return <RequireRole><Dashboard /></RequireRole>;
}

function Dashboard() {
  const { profile } = useSession();
  const [claims, setClaims] = useState<Row[] | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCancelled, setShowCancelled] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);

  async function remove(c: Row) {
    if (removing) return;
    setRemoving(c.id); setError(null);
    try {
      const r = await removeClaim(c);
      if (r?.result === "deleted") setClaims((xs) => (xs || []).filter((x) => x.id !== c.id));
      if (r?.result === "cancelled") setClaims((xs) => (xs || []).map((x) => (x.id === c.id ? { ...x, status: "cancelled" } : x)));
    } catch (e: any) { setError(e.message); } finally { setRemoving(null); }
  }

  useEffect(() => {
    // Reads go straight to Postgres; RLS limits rows to what this role may see.
    supabase().from("claims").select("*, owner:profiles!claims_owner_id_fkey(name, manager_id)").order("created_at", { ascending: false })
      .then(({ data, error }) => { if (error) setError("Could not load claims"); else setClaims(data as Row[]); });
    api<Summary>("/dashboard/summary").then(setSummary).catch((e) => setError(e.message));
  }, []);

  const awaiting = useMemo(() => (profile ? (claims || []).filter((c) => isAwaitingMe(c, profile)) : []), [claims, profile]);
  const mineAll = (claims || []).filter((c) => c.owner_id === profile?.id);
  const cancelledCount = mineAll.filter((c) => c.status === "cancelled").length;
  const mine = showCancelled ? mineAll : mineAll.filter((c) => c.status !== "cancelled");
  const others = (claims || []).filter((c) => c.owner_id !== profile?.id && !awaiting.includes(c) && c.status !== "cancelled");

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Dashboard</h1>
        <Link href="/capture" className="btn-primary">Capture Claim</Link>
      </div>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      {claims === null ? <Spinner label="Loading claims…" /> : (
        <>
          {awaiting.length > 0 && <ClaimTable title={`Awaiting your decision (${awaiting.length})`} rows={awaiting} review />}
          {cancelledCount > 0 && (
            <label className="flex items-center gap-2 text-sm text-slate-600">
              <input type="checkbox" checked={showCancelled} onChange={(e) => setShowCancelled(e.target.checked)} /> Show cancelled claims ({cancelledCount})
            </label>
          )}
          {mine.length > 0 ? <ClaimTable title="My claims" rows={mine} onRemove={remove} removing={removing} /> : (
            <EmptyState title="No claims yet. Capture your first claim."><Link className="btn-primary" href="/capture">Capture Claim</Link></EmptyState>
          )}
          {others.length > 0 && <ClaimTable title="Other claims you can see" rows={others} />}
        </>
      )}
      <Charts summary={summary} claims={claims} />
      <Ask />
    </div>
  );
}

function ClaimTable({ title, rows, onRemove, removing, review }: { title: string; rows: Row[]; onRemove?: (c: Row) => void; removing?: string | null; review?: boolean }) {
  return (
    <section>
      <h2 className="mb-2 font-semibold">{title}</h2>
      <div className="card overflow-x-auto p-0">
        <table className="w-full min-w-[640px]">
          <thead className="border-b border-slate-200 bg-slate-50"><tr>
            <th className="th">Purpose</th><th className="th">Claimant</th><th className="th">Trip</th><th className="th">Total</th><th className="th">Status</th>
            {(onRemove || review) && <th className="th"><span className="sr-only">Actions</span></th>}
          </tr></thead>
          <tbody>{rows.map((c) => (
            <tr key={c.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
              <td className="td"><Link className="font-medium text-brand underline-offset-2 hover:underline" href={`/claims/${c.id}`}>{c.purpose}</Link></td>
              <td className="td">{c.owner?.name || "—"}</td>
              <td className="td">{c.trip_start} – {c.trip_end}</td>
              <td className="td">{c.total_report != null ? money(c.total_report, c.report_currency) : <span className="text-slate-400">Not submitted</span>}</td>
              <td className="td"><StatusChip status={c.status} /></td>
              {review && <td className="td text-right"><Link className="btn-primary px-3 py-1" href={`/claims/${c.id}#decide`}>Review &amp; decide</Link></td>}
              {onRemove && <td className="td text-right">{c.status === "draft" && (
                <button className="text-sm text-red-700 underline disabled:opacity-50" disabled={!!removing} onClick={() => onRemove(c)}>
                  {removing === c.id ? "Working…" : removeLabel(c)}</button>)}</td>}
            </tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}

const STATUS_ORDER: Claim["status"][] = ["draft", "submitted", "manager_approved", "dh_approved", "approved", "rejected", "cancelled"];
/** Fixed colour per status (validated order; cancelled is neutral). Names are always shown next to the bars. */
const STATUS_COLOR: Record<Claim["status"], string> = {
  draft: "#257de0", submitted: "#f47230", manager_approved: "#00b894", dh_approved: "#f2a600",
  approved: "#008a17", rejected: "#ec4647", cancelled: "#94a3b8",
};

/** Claims by status, from the claims this role can see (RLS). Totals only exist once a claim is submitted. */
function StatusChart({ claims }: { claims: Row[] | null }) {
  if (!claims) return null;
  const rows = STATUS_ORDER.map((st) => {
    const xs = claims.filter((c) => c.status === st);
    const idr = xs.reduce((s, c) => s + Number(c.total_idr || 0), 0);
    return { name: STATUS_LABEL[st], value: xs.length, color: STATUS_COLOR[st], note: idr ? money(idr, "IDR") : undefined };
  }).filter((x) => x.value > 0);
  return <ColouredBars title="Claims by status" subtitle="Number of claims · hover for the submitted total" rows={rows}
    valueLabel="Claims" format={(v) => String(v)} layout="vertical" />;
}

const D = (iso: string) => new Date(`${iso}T00:00:00`);
const fmt = (d: Date, o: Intl.DateTimeFormatOptions) => d.toLocaleDateString("en-GB", o);

function splitRow(key: string, label: string, long: string, s: Split): PeriodRow {
  const row: PeriodRow = { key, label, long, total: Number(s.total) };
  for (const [c, v] of Object.entries(s.by_category)) row[c] = Number(v);
  return row;
}

function Charts({ summary, claims }: { summary: Summary | null; claims: Row[] | null }) {
  if (!summary) return <Spinner label="Loading charts…" />;
  // Weeks run Monday to Sunday; the label shows that date range.
  const weeks = summary.by_week.map((w) => {
    const a = D(w.week_start), b = D(w.week_end);
    const label = a.getMonth() === b.getMonth() ? `${a.getDate()}–${fmt(b, { day: "numeric", month: "short" })}`
      : `${fmt(a, { day: "numeric", month: "short" })}–${fmt(b, { day: "numeric", month: "short" })}`;
    return splitRow(w.week_start, label, `Mon ${fmt(a, { day: "numeric", month: "short" })} – Sun ${fmt(b, { day: "numeric", month: "short", year: "numeric" })}`, w);
  });
  const months = summary.by_month.map((m) => {
    const d = D(`${m.month}-01`);
    return splitRow(m.month, fmt(d, { month: "short", year: "2-digit" }), fmt(d, { month: "long", year: "numeric" }), m);
  });
  const cats = summary.by_category.map((x) => ({ name: CATEGORY_LABEL[x.category] ?? x.category, value: Number(x.total), color: categoryColor(x.category) }));
  return (
    <section aria-labelledby="charts-h" className="space-y-4">
      <h2 id="charts-h" className="font-semibold">Spending (IDR, reimbursement currency)</h2>
      <div className="grid gap-4 lg:grid-cols-2">
        <StackedSpend title="Weekly spending by category" subtitle="Each bar is one week, Monday to Sunday, by receipt date" rows={weeks} />
        <StackedSpend title="Monthly spending by category" subtitle="Total per month, split by category" rows={months} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ColouredBars title="Spending by category" subtitle="All time" rows={cats} valueLabel="IDR" format={(v) => money(v, "IDR")} />
        <StatusChart claims={claims} />
      </div>
    </section>
  );
}

function Ask() {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [a, setA] = useState<Answer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [claimOf, setClaimOf] = useState<Record<string, string>>({});
  async function go(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const res = await api<Answer>("/ask", { method: "POST", json: { question: q } });
      setA(res);
      if (res.receipt_ids.length) {
        const { data } = await supabase().from("receipts").select("id, claim_id").in("id", res.receipt_ids);
        setClaimOf(Object.fromEntries((data || []).map((r: { id: string; claim_id: string }) => [r.id, r.claim_id])));
      }
    } catch (err: any) { setError(err.message); } finally { setBusy(false); }
  }
  return (
    <section className="card" aria-labelledby="ask-h">
      <h2 id="ask-h" className="font-semibold">Ask about spending</h2>
      <p className="mb-3 text-sm text-slate-600">e.g. “How much did we spend on travel in November?” Numbers are calculated from your receipts, not by the AI.</p>
      <form onSubmit={go} className="flex gap-2">
        <label htmlFor="q" className="sr-only">Question</label>
        <input id="q" className="input" maxLength={500} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask a question" />
        <button className="btn-primary" disabled={busy || q.trim().length < 3}>{busy ? "…" : "Ask"}</button>
      </form>
      <ErrorBanner message={error} />
      {a && (
        <div className="mt-3 text-sm" aria-live="polite">
          <p className="font-medium">{a.answer}</p>
          {a.breakdown && <ul className="mt-1">{Object.entries(a.breakdown).map(([k, v]) => <li key={k}>{k}: {money(v, "IDR")}</li>)}</ul>}
          {a.receipt_ids.length > 0 && (
            <p className="mt-2 text-slate-600">Based on {a.receipt_ids.length} receipt(s):{" "}
              {a.receipt_ids.map((id, i) => claimOf[id]
                ? <Link key={id} className="mr-2 underline" href={`/claims/${claimOf[id]}`}>receipt {i + 1}</Link>
                : <span key={id} className="mr-2">receipt {i + 1}</span>)}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
