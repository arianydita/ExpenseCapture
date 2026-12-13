"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { RequireRole } from "@/components/Shell";
import { EmptyState, ErrorBanner, Spinner, StatusChip } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { supabase } from "@/lib/supabase";
import { money, type Claim } from "@/lib/types";

type Row = Claim & { owner: { name: string; manager_id: string | null } | null };
type Summary = { currency: string; by_category: { category: string; total: string }[]; by_week: { week: string; total: string }[] };
type Answer = { answer: string; value: string | number | null; receipt_ids: string[]; breakdown: Record<string, string> | null };

export default function DashboardPage() {
  return <RequireRole><Dashboard /></RequireRole>;
}

function Dashboard() {
  const { profile } = useSession();
  const [claims, setClaims] = useState<Row[] | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Reads go straight to Postgres; RLS limits rows to what this role may see.
    supabase().from("claims").select("*, owner:profiles!claims_owner_id_fkey(name, manager_id)").order("created_at", { ascending: false })
      .then(({ data, error }) => { if (error) setError("Could not load claims"); else setClaims(data as Row[]); });
    api<Summary>("/dashboard/summary").then(setSummary).catch((e) => setError(e.message));
  }, []);

  const awaiting = useMemo(() => (claims || []).filter((c) => c.owner_id !== profile?.id && (
    (c.status === "submitted" && c.owner?.manager_id === profile?.id) ||
    (c.status === "manager_approved" && profile?.role === "division_head") ||
    (c.status === "dh_approved" && profile?.role === "finance_officer"))), [claims, profile]);
  const mine = (claims || []).filter((c) => c.owner_id === profile?.id);
  const others = (claims || []).filter((c) => c.owner_id !== profile?.id && !awaiting.includes(c));

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Dashboard</h1>
        <Link href="/capture" className="btn-primary">Capture Claim</Link>
      </div>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      {claims === null ? <Spinner label="Loading claims…" /> : (
        <>
          {awaiting.length > 0 && <ClaimTable title={`Awaiting your decision (${awaiting.length})`} rows={awaiting} />}
          {mine.length > 0 ? <ClaimTable title="My claims" rows={mine} /> : (
            <EmptyState title="No claims yet. Capture your first claim."><Link className="btn-primary" href="/capture">Capture Claim</Link></EmptyState>
          )}
          {others.length > 0 && <ClaimTable title="Other claims you can see" rows={others} />}
        </>
      )}
      <Charts summary={summary} />
      <Ask />
    </div>
  );
}

function ClaimTable({ title, rows }: { title: string; rows: Row[] }) {
  return (
    <section>
      <h2 className="mb-2 font-semibold">{title}</h2>
      <div className="card overflow-x-auto p-0">
        <table className="w-full min-w-[640px]">
          <thead className="border-b border-slate-200 bg-slate-50"><tr>
            <th className="th">Purpose</th><th className="th">Claimant</th><th className="th">Trip</th><th className="th">Total</th><th className="th">Status</th>
          </tr></thead>
          <tbody>{rows.map((c) => (
            <tr key={c.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
              <td className="td"><Link className="font-medium text-brand underline-offset-2 hover:underline" href={`/claims/${c.id}`}>{c.purpose}</Link></td>
              <td className="td">{c.owner?.name || "—"}</td>
              <td className="td">{c.trip_start} – {c.trip_end}</td>
              <td className="td">{c.total_report != null ? money(c.total_report, c.report_currency) : <span className="text-slate-400">Not submitted</span>}</td>
              <td className="td"><StatusChip status={c.status} /></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}

function Charts({ summary }: { summary: Summary | null }) {
  const [table, setTable] = useState(false);
  if (!summary) return <Spinner label="Loading charts…" />;
  const cat = summary.by_category.map((x) => ({ name: x.category, total: Number(x.total) }));
  const wk = summary.by_week.map((x) => ({ name: x.week, total: Number(x.total) }));
  const fmt = (v: number) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${Math.round(v / 1e3)}k` : String(v));
  return (
    <section aria-labelledby="charts-h">
      <div className="mb-2 flex items-center justify-between">
        <h2 id="charts-h" className="font-semibold">Spending (IDR)</h2>
        <button className="btn-secondary px-3 py-1" aria-pressed={table} onClick={() => setTable(!table)}>{table ? "View as charts" : "View as table"}</button>
      </div>
      {!cat.length ? <EmptyState title="No spending yet." /> : table ? (
        <div className="grid gap-4 md:grid-cols-2">
          {[["By category", cat], ["By week", wk]].map(([t, rows]) => (
            <table key={t as string} className="card w-full p-0"><caption className="p-2 text-left text-sm font-medium">{t as string}</caption>
              <tbody>{(rows as { name: string; total: number }[]).map((r) => <tr key={r.name} className="border-t border-slate-100"><td className="td">{r.name}</td><td className="td text-right">{money(r.total, "IDR")}</td></tr>)}</tbody></table>
          ))}
        </div>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          <figure className="card"><figcaption className="mb-2 text-sm font-medium">By category</figcaption>
            <div className="h-64"><ResponsiveContainer><BarChart data={cat}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="name" fontSize={12} /><YAxis tickFormatter={fmt} fontSize={12} width={48} /><Tooltip formatter={(v) => money(Number(v), "IDR")} /><Bar dataKey="total" fill="#1f3864" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div>
          </figure>
          <figure className="card"><figcaption className="mb-2 text-sm font-medium">By ISO week</figcaption>
            <div className="h-64"><ResponsiveContainer><LineChart data={wk}><CartesianGrid strokeDasharray="3 3" vertical={false} /><XAxis dataKey="name" fontSize={12} /><YAxis tickFormatter={fmt} fontSize={12} width={48} /><Tooltip formatter={(v) => money(Number(v), "IDR")} /><Line dataKey="total" stroke="#2f5496" strokeWidth={2} dot /></LineChart></ResponsiveContainer></div>
          </figure>
        </div>
      )}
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
