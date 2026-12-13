"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RequireRole } from "@/components/Shell";
import { ConfidenceBadge, EmptyState, ErrorBanner, FlagChip, Spinner, StatusChip } from "@/components/ui";
import { api, download } from "@/lib/api";
import { useSession } from "@/lib/session";
import { FIELDS, money, type ClaimDetail, type FieldName, type Receipt } from "@/lib/types";

const FIELD_LABEL: Record<FieldName, string> = { merchant: "Merchant", date: "Date", total: "Total", currency: "Currency", tax: "Tax", category: "Category" };
const CATS = ["meals", "lodging", "transport", "communication", "other"];

export default function ClaimPage() {
  return <RequireRole><ClaimView /></RequireRole>;
}

function ClaimView() {
  const { id } = useParams<{ id: string }>();
  const { profile, places } = useSession();
  const [d, setD] = useState<ClaimDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api<ClaimDetail>(`/claims/${id}`).then(setD).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); }, [load]);

  const run = async (fn: () => Promise<ClaimDetail | unknown>) => {
    setBusy(true); setError(null);
    try { const r = await fn(); if (r && (r as ClaimDetail).claim) setD(r as ClaimDetail); else await load(); }
    catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };

  const gate = useMemo(() => {
    if (!d) return { blockers: 0, low: 0, receipts: 0 };
    const blockers = d.flags.filter((f) => f.severity === "blocker" && !f.resolved).length;
    const low = d.receipts.reduce((n, r) => n + Object.values(r.field_rows || {}).filter((f) => f.level === "low" && !f.confirmed && f.value).length, 0);
    return { blockers, low, receipts: d.receipts.length };
  }, [d]);

  if (error && !d) return <ErrorBanner message={error} />;
  if (!d) return <div className="py-16 text-center"><Spinner label="Loading claim…" /></div>;
  const { claim } = d;
  const isOwner = profile?.id === claim.owner_id;
  const editable = isOwner && claim.status === "draft";
  const rc = claim.report_currency;
  const total = d.receipts.reduce((s, r) => s + Number(r.conversions[rc]?.converted_amount || 0), 0);
  const totalIdr = d.receipts.reduce((s, r) => s + Number(r.conversions.IDR?.converted_amount || 0), 0);
  const claimFlags = d.flags.filter((f) => !f.receipt_id);
  const current = d.receipts.find((r) => r.id === open) || null;

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm text-slate-500"><Link href="/dashboard" className="underline">Dashboard</Link> / Claim</p>
          <h1 className="text-2xl font-bold">{claim.purpose}</h1>
          <p className="text-sm text-slate-600">
            {d.owner?.name} · {claim.trip_start} to {claim.trip_end} · {claim.destinations.map((x) => places[x]?.label || x).join(", ")}
            {claim.is_international ? " · International" : ""} · {claim.pax_count} pax
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusChip status={claim.status} />
          <button className="btn-secondary" onClick={() => download(`/claims/${id}/export?format=csv`, `claim-${id.slice(0, 8)}.csv`)}>Export CSV</button>
          <button className="btn-secondary" onClick={() => download(`/claims/${id}/export?format=pdf`, `claim-${id.slice(0, 8)}.pdf`)}>Export PDF</button>
        </div>
      </div>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      {claim.last_rejection_comment && claim.status === "draft" && (
        <div role="note" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm">Returned by approver: “{claim.last_rejection_comment}”</div>
      )}

      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        <Stat label={`Total (${rc})`} value={money(total, rc)} />
        <Stat label="Total (IDR, reimbursed)" value={money(totalIdr, "IDR")} />
        <Stat label="Receipts" value={`${d.receipts.length} / 10`} />
        <Stat label="Policy version" value={d.policy_version_no ? `v${d.policy_version_no}` : "Checked against active"} />
      </div>

      {d.pax.length > 0 && <p className="mb-3 text-sm text-slate-600"><strong>Pax:</strong> {d.pax.map((p) => `${p.name} (${p.department})`).join(" · ")}</p>}
      {claimFlags.length > 0 && (
        <ul className="mb-4 space-y-1">{claimFlags.map((f) => <li key={f.id} className="flex items-center gap-2 text-sm"><FlagChip flag={f} /> {f.message}</li>)}</ul>
      )}

      {d.receipts.length === 0 ? (
        <EmptyState title="No receipts yet. Upload up to 5 to start.">{editable && <Link className="btn-primary" href={`/capture?claim=${id}`}>Upload receipts</Link>}</EmptyState>
      ) : (
        <div className="card overflow-x-auto p-0">
          <table className="w-full min-w-[760px]">
            <caption className="sr-only">Receipts in this claim with extracted values, confidence and flags</caption>
            <thead className="border-b border-slate-200 bg-slate-50"><tr>
              <th className="th">Merchant</th><th className="th">Date</th><th className="th">Category</th>
              <th className="th">Original</th><th className="th">{rc} (rate · date)</th><th className="th">Flags</th><th className="th"><span className="sr-only">Actions</span></th>
            </tr></thead>
            <tbody>
              {d.receipts.map((r) => {
                const flags = d.flags.filter((f) => f.receipt_id === r.id);
                const conv = r.conversions[rc];
                const cell = (f: FieldName) => {
                  const row = r.field_rows?.[f];
                  return <span className="flex flex-wrap items-center gap-1">{r.fields[f] || <em className="text-slate-400">{f === "tax" ? "Not shown" : "Empty"}</em>}{row && <ConfidenceBadge level={row.level} confirmed={row.confirmed} />}</span>;
                };
                return (
                  <tr key={r.id} className="border-b border-slate-100 last:border-0">
                    <td className="td">{r.status === "done" ? cell("merchant") : <span className="text-slate-500">{r.status}</span>}</td>
                    <td className="td">{cell("date")}</td>
                    <td className="td">{cell("category")}</td>
                    <td className="td">{r.fields.currency} {cell("total")}</td>
                    <td className="td">{conv ? <span title={`Source: ${conv.source}`}>{money(conv.converted_amount, rc)}<span className="block text-xs text-slate-500">@ {Number(conv.rate).toLocaleString("en-US", { maximumFractionDigits: 6 })} · {conv.rate_date} · {conv.source}</span></span> : "—"}</td>
                    <td className="td"><div className="flex flex-wrap gap-1">{flags.length ? flags.map((f) => <FlagChip key={f.id} flag={f} />) : <span className="text-xs text-emerald-700">✓ No issues</span>}</div></td>
                    <td className="td"><button className="btn-secondary px-3 py-1" onClick={() => setOpen(r.id)}>{editable ? "Review" : "View"}</button></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {editable && (
        <div className="sticky bottom-0 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow">
          <p className="text-sm" aria-live="polite">
            {gate.blockers || gate.low
              ? <>Before submitting: <strong>{gate.blockers}</strong> issue(s) to fix and <strong>{gate.low}</strong> low-confidence value(s) to confirm.</>
              : gate.receipts ? "Everything is checked. Ready to submit." : "Add receipts to submit."}
          </p>
          <div className="flex gap-2">
            {d.receipts.length < 10 && <Link className="btn-secondary" href={`/capture?claim=${id}`}>Add receipts</Link>}
            <button className="btn-primary" disabled={busy || !!gate.blockers || !!gate.low || !gate.receipts}
              onClick={() => run(() => api(`/claims/${id}/submit`, { method: "POST" }))}>Submit for approval</button>
          </div>
        </div>
      )}

      {d.can_decide && <ApprovalPanel busy={busy} onDecide={(decision, comment) => run(() => api(`/claims/${id}/decision`, { method: "POST", json: { decision, comment } }))} />}

      {d.approvals.length > 0 && (
        <section className="mt-6"><h2 className="mb-2 font-semibold">Approval history</h2>
          <ol className="space-y-1 text-sm">{d.approvals.map((a) => (
            <li key={a.id}>{a.decision === "approved" ? "✅" : "↩️"} <strong>{a.step.replace("_", " ")}</strong> {a.decision} · {new Date(a.decided_at).toLocaleString()}{a.comment ? ` · “${a.comment}”` : ""}</li>
          ))}</ol>
        </section>
      )}

      {current && <ReceiptPanel r={current} d={d} editable={editable} busy={busy} onClose={() => setOpen(null)} run={run} />}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="card py-3"><p className="text-xs text-slate-500">{label}</p><p className="text-lg font-semibold">{value}</p></div>;
}

function ApprovalPanel({ busy, onDecide }: { busy: boolean; onDecide: (d: "approved" | "rejected", c: string) => void }) {
  const [comment, setComment] = useState("");
  return (
    <section className="card mt-6" aria-labelledby="decide-h">
      <h2 id="decide-h" className="font-semibold">Your decision</h2>
      <p className="mb-2 text-sm text-slate-600">Automated checks support your review but do not replace it (policy §12.3).</p>
      <label className="label" htmlFor="cmt">Comment (required to reject)</label>
      <textarea id="cmt" className="input" rows={2} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
      <div className="mt-3 flex gap-2">
        <button className="btn-primary" disabled={busy} onClick={() => onDecide("approved", comment)}>Approve</button>
        <button className="btn-danger" disabled={busy || !comment.trim()} onClick={() => onDecide("rejected", comment)}>Reject and return</button>
      </div>
    </section>
  );
}

function ReceiptPanel({ r, d, editable, busy, onClose, run }: { r: Receipt; d: ClaimDetail; editable: boolean; busy: boolean; onClose: () => void; run: (fn: () => Promise<unknown>) => Promise<void> }) {
  const [file, setFile] = useState<{ url: string | null; file_type: string; note?: string } | null>(null);
  const [vals, setVals] = useState<Record<string, string>>({});
  const ref = useRef<HTMLDivElement>(null);
  const flags = d.flags.filter((f) => f.receipt_id === r.id);

  useEffect(() => {
    api(`/receipts/${r.id}/file`).then(setFile).catch(() => setFile({ url: null, file_type: r.file_type, note: "Image unavailable" }));
    const prev = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("keydown", esc); prev?.focus(); };
  }, [r.id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setVals(Object.fromEntries(FIELDS.map((f) => [f, r.fields[f] ?? ""]))); }, [r]);

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label="Receipt details" onClick={(e) => e.stopPropagation()}
        className="h-full w-full max-w-4xl overflow-y-auto bg-white p-5 shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Receipt</h2>
          <button className="btn-secondary px-3 py-1" onClick={onClose}>Close (Esc)</button>
        </div>
        <div className="grid gap-5 md:grid-cols-2">
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-2">
            {!file ? <Spinner label="Loading image…" />
              : file.url && file.file_type !== "pdf" ? <img src={file.url} alt="Uploaded receipt" className="mx-auto max-h-[70vh] object-contain" />
              : file.url ? <a className="btn-secondary" href={file.url} target="_blank" rel="noreferrer noopener">Open PDF receipt</a>
              : <p className="p-6 text-center text-sm text-slate-500">{file.note}</p>}
            {r.quality?.issues?.length ? <p className="mt-2 text-xs text-amber-800">Image issues: {r.quality.issues.join(", ").replaceAll("_", " ")}</p> : null}
          </div>
          <div>
            {flags.length > 0 && (
              <ul className="mb-4 space-y-2">{flags.map((f) => (
                <li key={f.id} className="rounded-md border border-slate-200 p-2 text-sm">
                  <FlagChip flag={f} /> <span className="ml-1">{f.message}</span>{f.clause_ref && <span className="ml-1 text-xs text-slate-500">({f.clause_ref})</span>}
                  {editable && !f.resolved && ["unreadable", "duplicate", "policy_violation", "total_mismatch", "late_claim"].includes(f.type) && (
                    <button className="ml-2 text-xs underline" disabled={busy} onClick={() => run(() => api(`/flags/${f.id}/resolve`, { method: "POST", json: {} }))}>
                      {f.type === "policy_violation" ? "Acknowledge" : "Mark as checked"}</button>
                  )}
                </li>
              ))}</ul>
            )}
            <form onSubmit={(e) => e.preventDefault()} className="space-y-3">
              {FIELDS.map((f) => {
                const row = r.field_rows?.[f];
                if (!row) return null;
                const changed = (vals[f] ?? "") !== (r.fields[f] ?? "");
                return (
                  <div key={f} className="rounded-lg border border-slate-200 p-3">
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <label className="text-sm font-medium" htmlFor={`f-${f}`}>{FIELD_LABEL[f]}</label>
                      <span className="flex items-center gap-2 text-xs text-slate-500"><ConfidenceBadge level={row.level} confirmed={row.confirmed} /> {Math.round(row.confidence * 100)}%</span>
                    </div>
                    {f === "category" ? (
                      <select id={`f-${f}`} className="input" disabled={!editable} value={vals[f] ?? ""} onChange={(e) => setVals({ ...vals, [f]: e.target.value })}>
                        <option value="">—</option>{CATS.map((c) => <option key={c}>{c}</option>)}
                      </select>
                    ) : (
                      <input id={`f-${f}`} className="input" disabled={!editable} type={f === "date" ? "date" : "text"} inputMode={f === "total" || f === "tax" ? "decimal" : undefined}
                        value={vals[f] ?? ""} placeholder={f === "tax" ? "Not shown on receipt" : "Enter from the receipt"}
                        aria-describedby={`h-${f}`} onChange={(e) => setVals({ ...vals, [f]: e.target.value })} />
                    )}
                    <p id={`h-${f}`} className="mt-1 text-xs text-slate-500">
                      {row.source_text ? <>AI read: “{row.source_text}”</> : "AI could not read this."}{row.reason ? ` · ${row.reason}` : ""}
                      {row.value !== row.ai_value && <> · AI value was “{row.ai_value ?? "empty"}”</>}
                    </p>
                    {editable && (
                      <div className="mt-2 flex flex-wrap gap-2">
                        {changed ? <button className="btn-primary px-3 py-1" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/fields`, { method: "PATCH", json: { field: f, value: vals[f] } }))}>Save</button>
                          : !row.confirmed && (row.value || f === "tax") && <button className="btn-secondary px-3 py-1" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/fields`, { method: "PATCH", json: { field: f, confirm_only: true } }))}>Confirm</button>}
                        {row.value !== row.ai_value && <button className="btn-secondary px-3 py-1" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/revert?field=${f}`, { method: "POST" }))}>Revert to AI value</button>}
                      </div>
                    )}
                  </div>
                );
              })}
            </form>
            {r.line_items.length > 0 && (
              <div className="mt-4"><h3 className="mb-1 text-sm font-semibold">Line items</h3>
                <ul className="space-y-1 text-sm">{r.line_items.map((li) => (
                  <li key={li.id} className="flex justify-between gap-2"><span>{li.description_en || "—"}{li.description_original ? ` (${li.description_original})` : ""}</span><span>{li.amount ?? "—"}</span></li>
                ))}</ul></div>
            )}
            {d.pax.length > 1 && <SplitEditor r={r} d={d} editable={editable} busy={busy} run={run} />}
            {!r.conversions[d.claim.report_currency] && r.fields.total && editable && (
              <button className="btn-secondary mt-3" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/retry-fx`, { method: "POST" }))}>Retry exchange rate</button>
            )}
            {editable && <button className="btn-danger mt-4" disabled={busy} onClick={() => { if (confirm("Remove this receipt from the claim?")) run(() => api(`/receipts/${r.id}`, { method: "DELETE" })).then(onClose); }}>Remove receipt</button>}
          </div>
        </div>
      </div>
    </div>
  );
}

function SplitEditor({ r, d, editable, busy, run }: { r: Receipt; d: ClaimDetail; editable: boolean; busy: boolean; run: (fn: () => Promise<unknown>) => Promise<void> }) {
  const init = Object.fromEntries(d.pax.map((p) => [p.id, String(r.splits.find((s) => s.pax_id === p.id)?.percent ?? "")]));
  const [pct, setPct] = useState<Record<string, string>>(init);
  const sum = Object.values(pct).reduce((s, v) => s + (Number(v) || 0), 0);
  return (
    <fieldset className="mt-4 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-semibold">Split between pax (%)</legend>
      {d.pax.map((p) => (
        <div key={p.id} className="mb-2 flex items-center gap-2 text-sm">
          <label htmlFor={`s-${p.id}`} className="flex-1">{p.name} ({p.department})</label>
          <input id={`s-${p.id}`} className="input w-24" inputMode="decimal" disabled={!editable} value={pct[p.id]} onChange={(e) => setPct({ ...pct, [p.id]: e.target.value })} />
        </div>
      ))}
      <p className={`text-xs ${sum === 100 || sum === 0 ? "text-slate-500" : "text-red-700"}`}>Total {sum}% {sum !== 100 && sum !== 0 ? "(must be 100)" : ""}</p>
      {editable && <button className="btn-secondary mt-2 px-3 py-1" disabled={busy || (sum !== 100 && sum !== 0)} onClick={() => run(() => api(`/receipts/${r.id}/splits`, { method: "PUT",
        json: { splits: Object.entries(pct).filter(([, v]) => Number(v) > 0).map(([pax_id, v]) => ({ pax_id, percent: Number(v) })) } }))}>Save split</button>}
    </fieldset>
  );
}
