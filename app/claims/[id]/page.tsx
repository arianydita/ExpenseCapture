"use client";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RequireRole } from "@/components/Shell";
import { ConfidenceBadge, EmptyState, ErrorBanner, FlagChip, Spinner, StatusChip } from "@/components/ui";
import { api, download } from "@/lib/api";
import { removeClaim, removeLabel, wasSubmitted, withdrawClaim } from "@/lib/claimActions";
import { STEP_FOR_STATUS } from "@/lib/awaiting";
import { useSession } from "@/lib/session";
import { FIELDS, OPTIONAL_AMOUNTS, money, type ClaimDetail, type FieldName, type Pax, type Receipt } from "@/lib/types";

const FIELD_LABEL: Record<FieldName, string> = {
  merchant: "Merchant", date: "Date", total: "Total", currency: "Currency", tax: "Tax",
  service: "Service charge", others: "Other charges", category: "Category",
};
const FIELD_HINT: Partial<Record<FieldName, string>> = {
  others: "Charges that are not items, tax or service (rounding, tourism tax, surcharges). Negative allowed.",
};
const CATS = ["meals", "lodging", "transport", "communication", "other"];
const CURRENCIES = ["IDR", "SGD", "MYR", "USD", "EUR"];
type Run = (fn: () => Promise<unknown>, label?: string) => Promise<void>;

export default function ClaimPage() {
  return <RequireRole><ClaimView /></RequireRole>;
}

/** Fields that still need a tick: filled in (or optional) and not yet confirmed. */
function unconfirmed(r: Receipt): FieldName[] {
  return FIELDS.filter((f) => {
    const row = r.field_rows?.[f];
    return row && !row.confirmed && (row.value || OPTIONAL_AMOUNTS.includes(f));
  });
}

function ClaimView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { profile, places } = useSession();
  const [d, setD] = useState<ClaimDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"csv" | "pdf" | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState(false);

  const load = useCallback(() => api<ClaimDetail>(`/claims/${id}`).then(setD).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); }, [load]);

  const run: Run = async (fn, label = "Saving…") => {
    if (busy) return;
    setBusy(label); setError(null); setNotice(null);
    try {
      const r = await fn();
      if (r && (r as ClaimDetail).claim) {
        setD(r as ClaimDetail);
        const sk = (r as ClaimDetail).skipped;
        if (sk && sk.length) setNotice(`Not confirmed: ${sk.join("; ")}`);
      } else await load();
    } catch (e: any) { setError(e.message); } finally { setBusy(null); }
  };

  async function doExport(fmt: "csv" | "pdf") {
    if (exporting) return;
    setExporting(fmt); setError(null);
    try { await download(`/claims/${id}/export?format=${fmt}`, `claim-${id.slice(0, 8)}.${fmt}`); }
    catch (e: any) { setError(e.message); } finally { setExporting(null); }
  }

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
  const allSelected = d.receipts.length > 0 && d.receipts.every((r) => selected.has(r.id));
  const toConfirm = d.receipts.filter((r) => selected.has(r.id)).flatMap((r) => unconfirmed(r).map((f) => ({ receipt_id: r.id, field: f, confirmed: true })));

  return (
    <div>
      {busy && <div role="status" aria-live="polite" className="fixed right-4 top-20 z-50 rounded-lg bg-white px-4 py-2 shadow-lg ring-1 ring-slate-200"><Spinner label={busy} /></div>}
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm text-slate-500"><Link href="/dashboard" className="underline">Dashboard</Link> / Claim</p>
          <h1 className="text-2xl font-bold">{claim.purpose}</h1>
          <p className="text-sm text-slate-600">
            {d.owner?.name} · {claim.trip_start} to {claim.trip_end} · {claim.destinations.map((x) => places[x]?.label || x).join(", ")}
            {claim.is_international ? " · International" : ""} · {claim.pax_count} pax · Report in {rc}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <StatusChip status={claim.status} />
          {editable && !editing && <button className="btn-secondary" disabled={!!busy} onClick={() => setEditing(true)}>Edit details</button>}
          {isOwner && claim.status === "submitted" && (
            <button className="btn-secondary" disabled={!!busy} onClick={() => run(() => withdrawClaim(claim).then((r) => r ?? d), "Withdrawing…")}>Withdraw</button>
          )}
          {editable && (() => {
            const c2 = { ...claim, ever_submitted: claim.ever_submitted || d.approvals.length > 0 };
            return (
              <button className="btn-danger" disabled={!!busy} onClick={() => run(async () => {
                const r = await removeClaim(c2);
                if (r?.result === "deleted") { router.push("/dashboard"); return d; }
                return r ? undefined : d;   // cancelled -> reload; dismissed -> keep as is
              }, wasSubmitted(c2) ? "Cancelling…" : "Deleting…")}>{removeLabel(c2)}</button>
            );
          })()}
          {(["csv", "pdf"] as const).map((f) => (
            <button key={f} className="btn-secondary min-w-[8.5rem]" disabled={!!exporting} aria-busy={exporting === f} onClick={() => doExport(f)}>
              {exporting === f ? <Spinner label={`Preparing ${f.toUpperCase()}…`} /> : `Export ${f.toUpperCase()}`}
            </button>
          ))}
        </div>
      </div>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      {d.can_decide && (
        <ApprovalPanel step={STEP_FOR_STATUS[claim.status]?.label || "Approver"} busy={!!busy} blockers={d.flags.filter((f) => f.severity === "blocker" && !f.resolved).length}
          warnings={d.flags.filter((f) => f.severity === "warning" && !f.resolved).length}
          onDecide={(decision, comment) => run(() => api(`/claims/${id}/decision`, { method: "POST", json: { decision, comment } }), "Saving decision…")} />
      )}
      {notice && <div role="status" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm">{notice}</div>}
      {claim.status === "cancelled" && (
        <div role="note" className="mb-4 rounded-lg border border-slate-300 bg-slate-50 px-4 py-3 text-sm">This claim was cancelled by its owner. It is kept read-only for the audit trail.</div>
      )}
      {claim.last_rejection_comment && claim.status === "draft" && (
        <div role="note" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm">↩️ Returned for correction: “{claim.last_rejection_comment}”. Fix it and submit again, or cancel the claim.</div>
      )}
      {claim.status === "rejected" && (
        <div role="note" className="mb-4 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">⛔ Rejected permanently{claim.last_rejection_comment ? `: “${claim.last_rejection_comment}”` : ""}. This claim is closed and kept read-only for the audit trail.</div>
      )}

      {editing && <EditDetails d={d} busy={!!busy} onCancel={() => setEditing(false)}
        onSave={(body) => run(() => api(`/claims/${id}`, { method: "PATCH", json: body }), "Saving claim details…").then(() => setEditing(false))} />}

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
        <>
          {editable && (
            <div className="mb-2 flex flex-wrap items-center gap-3 text-sm">
              <span>{selected.size} selected</span>
              <button className="btn-primary px-3 py-1" disabled={!!busy || toConfirm.length === 0}
                onClick={() => run(() => api(`/claims/${id}/confirmations`, { method: "POST", json: { items: toConfirm } }), "Confirming…").then(() => setSelected(new Set()))}>
                Confirm selected ({toConfirm.length} value{toConfirm.length === 1 ? "" : "s"})
              </button>
              <span className="text-slate-500">Ticks every filled-in value on the selected receipts as checked. Untick single values in Review.</span>
            </div>
          )}
          <div className="card overflow-x-auto p-0">
            <table className="w-full min-w-[1080px]">
              <caption className="sr-only">Receipts in this claim with extracted values, confidence and flags</caption>
              <thead className="border-b border-slate-200 bg-slate-50"><tr>
                {editable && <th className="th w-8"><input type="checkbox" aria-label="Select all receipts" checked={allSelected}
                  onChange={() => setSelected(allSelected ? new Set() : new Set(d.receipts.map((r) => r.id)))} /></th>}
                <th className="th">Merchant</th><th className="th">Date</th><th className="th">Category</th>
                <th className="th">Total</th><th className="th">Tax</th><th className="th">Service</th><th className="th">Others</th>
                <th className="th">Pax</th><th className="th">{rc} (rate · date)</th><th className="th">Flags</th><th className="th"><span className="sr-only">Actions</span></th>
              </tr></thead>
              <tbody>
                {d.receipts.map((r) => {
                  const flags = d.flags.filter((f) => f.receipt_id === r.id);
                  const conv = r.conversions[rc];
                  const cell = (f: FieldName) => {
                    const row = r.field_rows?.[f];
                    const empty = OPTIONAL_AMOUNTS.includes(f) ? "—" : "Empty";
                    return <span className="flex flex-wrap items-center gap-1">{r.fields[f] || <em className="text-slate-400">{empty}</em>}{row && (row.value || !OPTIONAL_AMOUNTS.includes(f) || row.confirmed) && <ConfidenceBadge level={row.level} confirmed={row.confirmed} />}</span>;
                  };
                  const paxOn = r.pax_ids?.length || (d.pax.length || 1);
                  return (
                    <tr key={r.id} className={`border-b border-slate-100 last:border-0 ${selected.has(r.id) ? "bg-sky-50/60" : ""}`}>
                      {editable && <td className="td"><input type="checkbox" aria-label={`Select receipt ${r.fields.merchant || ""}`} checked={selected.has(r.id)}
                        onChange={() => { const n = new Set(selected); if (n.has(r.id)) n.delete(r.id); else n.add(r.id); setSelected(n); }} /></td>}
                      <td className="td">{r.status === "done" ? cell("merchant") : <span className="text-slate-500">{r.status}</span>}</td>
                      <td className="td">{cell("date")}</td>
                      <td className="td">{cell("category")}</td>
                      <td className="td"><span className="text-xs text-slate-500">{r.fields.currency}</span> {cell("total")}</td>
                      <td className="td">{cell("tax")}</td>
                      <td className="td">{cell("service")}</td>
                      <td className="td">{cell("others")}</td>
                      <td className="td text-sm">{paxOn}{d.pax.length > 1 && r.pax_ids?.length ? ` of ${d.pax.length}` : ""}</td>
                      <td className="td">{conv ? <span title={`Source: ${conv.source}`}>{money(conv.converted_amount, rc)}<span className="block text-xs text-slate-500">@ {Number(conv.rate).toLocaleString("en-US", { maximumFractionDigits: 6 })} · {conv.rate_date}</span></span> : "—"}</td>
                      <td className="td"><div className="flex flex-wrap gap-1">{flags.length ? flags.map((f) => <FlagChip key={f.id} flag={f} />) : <span className="text-xs text-emerald-700">✓ No issues</span>}</div></td>
                      <td className="td"><button className="btn-secondary px-3 py-1" onClick={() => setOpen(r.id)}>{editable ? "Review" : "View"}</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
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
            <button className="btn-primary" disabled={!!busy || !!gate.blockers || !!gate.low || !gate.receipts}
              onClick={() => run(() => api(`/claims/${id}/submit`, { method: "POST" }), "Submitting…")}>
              {busy === "Submitting…" ? "Submitting…" : "Submit for approval"}</button>
          </div>
        </div>
      )}


      {d.approvals.length > 0 && (
        <section className="mt-6"><h2 className="mb-2 font-semibold">Approval history</h2>
          <ol className="space-y-1 text-sm">{d.approvals.map((a) => (
            <li key={a.id}>{{ approved: "✅", returned: "↩️", rejected: "⛔" }[a.decision] || "•"} <strong>{a.step.replace("_", " ")}</strong>{" "}
              {{ approved: "approved", returned: "returned for correction", rejected: "rejected permanently" }[a.decision] || a.decision} · {new Date(a.decided_at).toLocaleString()}{a.comment ? ` · “${a.comment}”` : ""}</li>
          ))}</ol>
        </section>
      )}

      {current && <ReceiptPanel r={current} d={d} editable={editable} busy={!!busy} onClose={() => setOpen(null)} run={run} />}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="card py-3"><p className="text-xs text-slate-500">{label}</p><p className="text-lg font-semibold">{value}</p></div>;
}

type PaxRow = { id?: string; name: string; department: string; is_claimant: boolean };

function EditDetails({ d, busy, onSave, onCancel }: { d: ClaimDetail; busy: boolean; onCancel: () => void;
  onSave: (body: unknown) => void }) {
  const { places } = useSession();
  const c = d.claim;
  const [f, setF] = useState({ purpose: c.purpose, trip_start: c.trip_start, trip_end: c.trip_end, destinations: c.destinations, report_currency: c.report_currency });
  const [pax, setPax] = useState<PaxRow[]>(d.pax.map((p) => ({ id: p.id, name: p.name, department: p.department, is_claimant: p.is_claimant })));
  const today = new Date().toISOString().slice(0, 10);
  const paxOk = pax.length <= 1 || pax.every((p) => p.name.trim() && p.department.trim());
  const ok = f.purpose.trim().length >= 3 && f.trip_start && f.trip_end >= f.trip_start && f.destinations.length > 0 && paxOk;
  return (
    <section className="card mb-4 space-y-3" aria-labelledby="edit-h">
      <h2 id="edit-h" className="font-semibold">Edit claim details</h2>
      <p className="text-sm text-slate-600">Changing the report currency re-converts every receipt. Removing a pax also removes their cost splits.</p>
      <div><label className="label" htmlFor="e-purpose">Purpose</label>
        <input id="e-purpose" className="input" maxLength={500} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></div>
      <div className="grid gap-3 sm:grid-cols-3">
        <div><label className="label" htmlFor="e-start">Trip start</label>
          <input id="e-start" type="date" max={today} className="input" value={f.trip_start} onChange={(e) => setF({ ...f, trip_start: e.target.value })} /></div>
        <div><label className="label" htmlFor="e-end">Trip end</label>
          <input id="e-end" type="date" min={f.trip_start} className="input" value={f.trip_end} onChange={(e) => setF({ ...f, trip_end: e.target.value })} /></div>
        <div><label className="label" htmlFor="e-cur">Report currency</label>
          <select id="e-cur" className="input" value={f.report_currency} onChange={(e) => setF({ ...f, report_currency: e.target.value })}>
            {CURRENCIES.map((x) => <option key={x}>{x}</option>)}</select></div>
      </div>
      <fieldset className="flex flex-wrap gap-2"><legend className="label">Destinations</legend>
        {Object.keys(places).map((k) => {
          const on = f.destinations.includes(k);
          return <button key={k} type="button" aria-pressed={on} onClick={() => setF({ ...f, destinations: on ? f.destinations.filter((x) => x !== k) : [...f.destinations, k] })}
            className={`rounded-full border px-3 py-1 text-sm ${on ? "border-brand bg-brand text-white" : "border-slate-300 bg-white hover:bg-slate-100"}`}>{places[k].label}</button>;
        })}
      </fieldset>
      <fieldset><legend className="label">Pax (name and department required when more than 1, policy §3.9)</legend>
        {pax.map((p, i) => (
          <div key={p.id || `new-${i}`} className="mb-2 grid gap-2 sm:grid-cols-[1fr_1fr_auto]">
            <input aria-label={`Pax ${i + 1} name`} className="input" placeholder="Name" maxLength={120} value={p.name} onChange={(e) => setPax(pax.map((x, j) => j === i ? { ...x, name: e.target.value } : x))} />
            <input aria-label={`Pax ${i + 1} department`} className="input" placeholder="Department" maxLength={120} value={p.department} onChange={(e) => setPax(pax.map((x, j) => j === i ? { ...x, department: e.target.value } : x))} />
            <button type="button" className="btn-secondary px-3" onClick={() => setPax(pax.filter((_, j) => j !== i))}>Remove</button>
          </div>
        ))}
        <button type="button" className="btn-secondary px-3 py-1" disabled={pax.length >= 20}
          onClick={() => setPax(pax.length === 0 ? [{ name: "", department: "", is_claimant: true }, { name: "", department: "", is_claimant: false }] : [...pax, { name: "", department: "", is_claimant: false }])}>
          {pax.length === 0 ? "Add pax (2 or more people)" : "Add another pax"}</button>
        {pax.length === 1 && <p className="mt-1 text-xs text-slate-500">With only one person no pax list is kept.</p>}
      </fieldset>
      <div className="flex gap-2">
        <button className="btn-primary" disabled={busy || !ok} onClick={() => onSave({ ...f, purpose: f.purpose.trim(), pax })}>{busy ? "Saving…" : "Save details"}</button>
        <button className="btn-secondary" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </section>
  );
}

function ApprovalPanel({ step, busy, blockers, warnings, onDecide }: { step: string; busy: boolean; blockers: number; warnings: number;
  onDecide: (d: "approved" | "returned" | "rejected", c: string) => void }) {
  const [comment, setComment] = useState("");
  const ref = useRef<HTMLElement>(null);
  const noComment = !comment.trim();
  useEffect(() => { if (window.location.hash === "#decide") ref.current?.scrollIntoView({ block: "start" }); }, []);
  return (
    <section ref={ref} id="decide" className="mb-5 rounded-xl border-2 border-amber-300 bg-amber-50 p-4 shadow-sm" aria-labelledby="decide-h">
      <h2 id="decide-h" className="font-semibold">⏳ Waiting for your decision as {step}</h2>
      <p className="mb-2 text-sm text-slate-700">
        Check the receipts below (click <strong>View</strong> to see each photo and what the AI read), then decide.
        {" "}{warnings > 0 ? <><strong>{warnings}</strong> warning(s) to look at. </> : "No open warnings. "}
        {blockers > 0 && <span className="text-red-800"><strong>{blockers}</strong> open blocker(s). </span>}
        Automated checks support your review but do not replace it (policy §12.3).
      </p>
      <label className="label" htmlFor="cmt">Comment (required to return or reject)</label>
      <textarea id="cmt" className="input" rows={2} maxLength={1000} value={comment} onChange={(e) => setComment(e.target.value)} />
      <div className="mt-3 flex flex-wrap gap-2">
        <button className="btn-primary" disabled={busy} onClick={() => onDecide("approved", comment)}>Approve</button>
        <button className="btn-secondary" disabled={busy || noComment} onClick={() => onDecide("returned", comment)}
          title="Back to the claimant as a draft so they can fix it and resubmit">Return for correction</button>
        <button className="btn-danger" disabled={busy || noComment}
          onClick={() => { if (window.confirm("Reject this claim permanently?\n\nThe claimant cannot edit or resubmit it. Use 'Return for correction' if they only need to fix something.")) onDecide("rejected", comment); }}>
          Reject permanently</button>
      </div>
      <p className="mt-2 text-xs text-slate-500"><strong>Return for correction</strong>: the claimant fixes and resubmits. <strong>Reject permanently</strong>: the claim is closed (e.g. not a business expense).</p>
    </section>
  );
}

function ReceiptPanel({ r, d, editable, busy, onClose, run }: { r: Receipt; d: ClaimDetail; editable: boolean; busy: boolean; onClose: () => void; run: Run }) {
  const [file, setFile] = useState<{ url: string | null; file_type: string; note?: string } | null>(null);
  const [vals, setVals] = useState<Record<string, string>>({});
  const [ticks, setTicks] = useState<Record<string, boolean>>({});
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

  useEffect(() => {
    setVals(Object.fromEntries(FIELDS.map((f) => [f, r.fields[f] ?? ""])));
    setTicks(Object.fromEntries(FIELDS.map((f) => [f, !!r.field_rows?.[f]?.confirmed])));
  }, [r]);

  const tickChanges = FIELDS.filter((f) => r.field_rows?.[f] && ticks[f] !== !!r.field_rows[f].confirmed)
    .map((f) => ({ receipt_id: r.id, field: f, confirmed: ticks[f] }));

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label="Receipt details" onClick={(e) => e.stopPropagation()}
        className="h-full w-full max-w-5xl overflow-y-auto bg-white p-5 shadow-xl">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Receipt</h2>
          <button className="btn-secondary px-3 py-1" onClick={onClose}>Close (Esc)</button>
        </div>
        <div className="grid gap-5 md:grid-cols-2">
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-2 md:sticky md:top-0 md:self-start">
            {!file ? <Spinner label="Loading image…" />
              : file.url && file.file_type !== "pdf" ? <img src={file.url} alt="Uploaded receipt" className="mx-auto max-h-[80vh] object-contain" />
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
                  {editable && f.type === "date_outside_trip" && !f.resolved && (
                    <span className="ml-2 text-xs text-slate-600">Fix the <strong>Date</strong> below, or use <strong>Edit details</strong> to change the trip dates.</span>
                  )}
                  {editable && f.type === "fx_unavailable" && (
                    <button className="ml-2 text-xs underline" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/retry-fx`, { method: "POST" }), "Retrying exchange rate…")}>Retry conversion</button>
                  )}
                </li>
              ))}</ul>
            )}
            {editable && (
              <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg bg-slate-50 p-2 text-sm">
                <span className="grow">Tick each value you have checked against the receipt.</span>
                <button type="button" className="btn-secondary px-3 py-1" onClick={() => setTicks(Object.fromEntries(FIELDS.map((f) => [f, !!r.field_rows?.[f] && (!!r.field_rows[f].value || OPTIONAL_AMOUNTS.includes(f))])))}>Tick all</button>
                <button className="btn-primary px-3 py-1" disabled={busy || tickChanges.length === 0}
                  onClick={() => run(() => api(`/claims/${d.claim.id}/confirmations`, { method: "POST", json: { items: tickChanges } }), "Saving confirmations…")}>
                  Confirm selected{tickChanges.length ? ` (${tickChanges.length} change${tickChanges.length === 1 ? "" : "s"})` : ""}</button>
              </div>
            )}
            <form onSubmit={(e) => e.preventDefault()} className="space-y-3">
              {FIELDS.map((f) => {
                const row = r.field_rows?.[f];
                if (!row) return null;
                const changed = (vals[f] ?? "") !== (r.fields[f] ?? "");
                const canTick = !!row.value || OPTIONAL_AMOUNTS.includes(f);
                return (
                  <div key={f} className={`rounded-lg border p-3 ${ticks[f] ? "border-sky-300 bg-sky-50/40" : "border-slate-200"}`}>
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <label className="text-sm font-medium" htmlFor={`f-${f}`}>{FIELD_LABEL[f]}</label>
                      <span className="flex items-center gap-2 text-xs text-slate-500"><ConfidenceBadge level={row.level} confirmed={row.confirmed} /> {Math.round(row.confidence * 100)}%</span>
                    </div>
                    {f === "category" ? (
                      <select id={`f-${f}`} className="input" disabled={!editable} value={vals[f] ?? ""} onChange={(e) => setVals({ ...vals, [f]: e.target.value })}>
                        <option value="">—</option>{CATS.map((c) => <option key={c}>{c}</option>)}
                      </select>
                    ) : (
                      <input id={`f-${f}`} className="input" disabled={!editable} type={f === "date" ? "date" : "text"}
                        inputMode={["total", "tax", "service", "others"].includes(f) ? "decimal" : undefined}
                        value={vals[f] ?? ""} placeholder={OPTIONAL_AMOUNTS.includes(f) ? "Not shown on receipt" : "Enter from the receipt"}
                        aria-describedby={`h-${f}`} onChange={(e) => setVals({ ...vals, [f]: e.target.value })} />
                    )}
                    <p id={`h-${f}`} className="mt-1 text-xs text-slate-500">
                      {row.source_text ? <>AI read: “{row.source_text}”</> : "AI could not read this."}{row.reason ? ` · ${row.reason}` : ""}
                      {row.value !== row.ai_value && <> · AI value was “{row.ai_value ?? "empty"}”</>}
                      {FIELD_HINT[f] && <span className="block">{FIELD_HINT[f]}</span>}
                    </p>
                    {editable && (
                      <div className="mt-2 flex flex-wrap items-center gap-3">
                        <label className={`flex items-center gap-2 text-sm ${canTick ? "" : "text-slate-400"}`}>
                          <input type="checkbox" disabled={!canTick || changed} checked={!!ticks[f]} onChange={(e) => setTicks({ ...ticks, [f]: e.target.checked })} />
                          Checked{!canTick ? " (enter a value first)" : ""}
                        </label>
                        {changed && <button className="btn-primary px-3 py-1" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/fields`, { method: "PATCH", json: { field: f, value: vals[f] } }))}>Save value</button>}
                        {row.value !== row.ai_value && <button className="btn-secondary px-3 py-1" disabled={busy} onClick={() => run(() => api(`/receipts/${r.id}/revert?field=${f}`, { method: "POST" }))}>Revert to AI value</button>}
                      </div>
                    )}
                  </div>
                );
              })}
            </form>
            {r.line_items.length > 0 && (
              <div className="mt-4"><h3 className="mb-1 text-sm font-semibold">Line items · English (Original)</h3>
                <ul className="space-y-1 text-sm">{r.line_items.map((li) => (
                  <li key={li.id} className="flex justify-between gap-2"><span>{li.description_en || "—"}{li.description_original ? ` (${li.description_original})` : ""}</span><span>{li.amount ?? "—"}</span></li>
                ))}</ul></div>
            )}
            {d.pax.length > 1 && <ReceiptPax r={r} pax={d.pax} editable={editable} busy={busy} run={run} />}
            {d.pax.length > 1 && <SplitEditor r={r} pax={d.pax.filter((p) => !r.pax_ids?.length || r.pax_ids.includes(p.id))} editable={editable} busy={busy} run={run} />}
            {editable && <button className="btn-danger mt-4" disabled={busy} onClick={() => { if (confirm("Remove this receipt from the claim?")) run(() => api(`/receipts/${r.id}`, { method: "DELETE" }), "Removing…").then(onClose); }}>Remove receipt</button>}
          </div>
        </div>
      </div>
    </div>
  );
}

function ReceiptPax({ r, pax, editable, busy, run }: { r: Receipt; pax: Pax[]; editable: boolean; busy: boolean; run: Run }) {
  const initial = r.pax_ids?.length ? r.pax_ids : pax.map((p) => p.id);
  const [on, setOn] = useState<string[]>(initial);
  useEffect(() => { setOn(r.pax_ids?.length ? r.pax_ids : pax.map((p) => p.id)); }, [r.pax_ids, pax]);
  const changed = on.length !== initial.length || on.some((x) => !initial.includes(x));
  return (
    <fieldset className="mt-4 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-semibold">Pax on this receipt</legend>
      <p className="mb-2 text-xs text-slate-500">Who this expense was for. Meal allowances are checked per person.</p>
      {pax.map((p) => (
        <label key={p.id} className="mb-1 flex items-center gap-2 text-sm">
          <input type="checkbox" disabled={!editable} checked={on.includes(p.id)}
            onChange={(e) => setOn(e.target.checked ? [...on, p.id] : on.filter((x) => x !== p.id))} />
          {p.name} <span className="text-slate-500">({p.department})</span>
        </label>
      ))}
      {editable && <button className="btn-secondary mt-2 px-3 py-1" disabled={busy || !changed || on.length === 0}
        onClick={() => run(() => api(`/receipts/${r.id}/pax`, { method: "PUT", json: { pax_ids: on } }), "Saving pax…")}>
        Save pax ({on.length})</button>}
    </fieldset>
  );
}

function SplitEditor({ r, pax, editable, busy, run }: { r: Receipt; pax: Pax[]; editable: boolean; busy: boolean; run: Run }) {
  const init = Object.fromEntries(pax.map((p) => [p.id, String(r.splits.find((s) => s.pax_id === p.id)?.percent ?? "")]));
  const [pct, setPct] = useState<Record<string, string>>(init);
  useEffect(() => { setPct(Object.fromEntries(pax.map((p) => [p.id, String(r.splits.find((s) => s.pax_id === p.id)?.percent ?? "")]))); }, [r.splits, pax]);
  const sum = Object.values(pct).reduce((s, v) => s + (Number(v) || 0), 0);
  return (
    <fieldset className="mt-4 rounded-lg border border-slate-200 p-3">
      <legend className="px-1 text-sm font-semibold">Split cost between these pax (%)</legend>
      {pax.map((p) => (
        <div key={p.id} className="mb-2 flex items-center gap-2 text-sm">
          <label htmlFor={`s-${p.id}`} className="flex-1">{p.name} ({p.department})</label>
          <input id={`s-${p.id}`} className="input w-24" inputMode="decimal" disabled={!editable} value={pct[p.id] ?? ""} onChange={(e) => setPct({ ...pct, [p.id]: e.target.value })} />
        </div>
      ))}
      <p className={`text-xs ${sum === 100 || sum === 0 ? "text-slate-500" : "text-red-700"}`}>Total {sum}% {sum !== 100 && sum !== 0 ? "(must be 100)" : ""}</p>
      {editable && <button className="btn-secondary mt-2 px-3 py-1" disabled={busy || (sum !== 100 && sum !== 0)} onClick={() => run(() => api(`/receipts/${r.id}/splits`, { method: "PUT",
        json: { splits: Object.entries(pct).filter(([, v]) => Number(v) > 0).map(([pax_id, v]) => ({ pax_id, percent: Number(v) })) } }), "Saving split…")}>Save split</button>}
    </fieldset>
  );
}
