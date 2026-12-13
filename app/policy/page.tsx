"use client";
import { useCallback, useEffect, useState } from "react";
import { RequireRole } from "@/components/Shell";
import { EmptyState, ErrorBanner, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";

type Rule = { id?: string; rule_key: string; rule_type: string; params: Record<string, unknown>; clause_ref: string | null; source_quote?: string | null };
type Candidate = Rule & { id: string; confidence: number; numbers_verified: boolean; diff_status: "new" | "changed" | "unchanged" | "removed"; review_status: "pending" | "accepted" | "edited" | "rejected" };
type CR = { id: string; status: "pending" | "approved" | "rejected"; proposed_by: string; created_at: string; decided_at: string | null; comment: string | null; rules: Rule[] };

export default function PolicyPage() {
  return <RequireRole><Policy /></RequireRole>;
}

function Policy() {
  const { profile } = useSession();
  const [active, setActive] = useState<{ version: { version_no: number } | null; rules: Rule[] } | null>(null);
  const [crs, setCrs] = useState<CR[]>([]);
  const [error, setError] = useState<string | null>(null);
  const finance = profile?.role === "finance_officer" || profile?.role === "finance_manager";

  const load = useCallback(() => {
    api("/policy/active").then(setActive).catch((e) => setError(e.message));
    if (finance) api<{ change_requests: CR[] }>("/policy/change-requests").then((r) => setCrs(r.change_requests)).catch((e) => setError(e.message));
  }, [finance]);
  useEffect(() => { load(); }, [load]);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Policy</h1>
        <p className="text-sm text-slate-600">Rules are changed by a Finance Officer and take effect only after a Finance Manager approves (two-person rule, policy §11).</p>
      </div>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      {profile?.role === "finance_officer" && <Converter onDone={load} setError={setError} />}
      {finance && <ChangeRequests crs={crs} canDecide={profile?.role === "finance_manager"} myId={profile?.id} onDone={load} setError={setError} />}
      <section>
        <h2 className="mb-2 font-semibold">Active rules {active?.version ? `(v${active.version.version_no})` : ""}</h2>
        {!active ? <Spinner label="Loading rules…" /> : !active.rules.length ? <EmptyState title="No active policy." /> : <RuleTable rules={active.rules} />}
      </section>
    </div>
  );
}

function RuleTable({ rules }: { rules: Rule[] }) {
  return (
    <div className="card overflow-x-auto p-0">
      <table className="w-full min-w-[640px]">
        <thead className="border-b border-slate-200 bg-slate-50"><tr><th className="th">Rule</th><th className="th">Type</th><th className="th">Values</th><th className="th">Clause</th></tr></thead>
        <tbody>{rules.map((r) => (
          <tr key={r.rule_key} className="border-b border-slate-100 align-top last:border-0">
            <td className="td font-mono text-xs">{r.rule_key}</td><td className="td">{r.rule_type}</td>
            <td className="td"><code className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(r.params)}</code></td>
            <td className="td" title={r.source_quote || ""}>{r.clause_ref || "—"}</td>
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function Converter({ onDone, setError }: { onDone: () => void; setError: (s: string | null) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [ver, setVer] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [unmapped, setUnmapped] = useState<string[]>([]);
  const [cands, setCands] = useState<Candidate[]>([]);
  const [editing, setEditing] = useState<Record<string, string>>({});

  const loadRun = (id: string) => api<{ candidates: Candidate[] }>(`/policy/conversions/${id}`).then((r) => setCands(r.candidates));

  async function convert(e: React.FormEvent) {
    e.preventDefault();
    if (!file) return;
    setError(null);
    try {
      setBusy("Uploading document…");
      const fd = new FormData(); fd.append("file", file); fd.append("doc_version", ver);
      const doc = await api<{ id: string }>("/policy/documents", { method: "POST", body: fd });
      setBusy("Reading the policy section by section. This can take a minute…");
      const run = await api<{ run_id: string; unmapped: string[] }>("/policy/conversions", { method: "POST", json: { document_id: doc.id } });
      setRunId(run.run_id); setUnmapped(run.unmapped);
      await loadRun(run.run_id);
    } catch (err: any) { setError(err.message); } finally { setBusy(null); }
  }

  async function review(c: Candidate, action: "accept" | "reject" | "edit") {
    setError(null);
    try {
      let params: unknown;
      if (action === "edit") {
        try { params = JSON.parse(editing[c.id]); } catch { setError("Values must be valid JSON"); return; }
      }
      const updated = await api<Candidate>(`/policy/candidates/${c.id}`, { method: "PATCH", json: { action, params } });
      setCands((xs) => xs.map((x) => (x.id === c.id ? updated : x)));
      setEditing((e) => { const n = { ...e }; delete n[c.id]; return n; });
    } catch (err: any) { setError(err.message); }
  }

  async function acceptUnchanged() {
    for (const c of cands.filter((x) => x.diff_status === "unchanged" && x.numbers_verified && x.review_status === "pending")) await review(c, "accept");
  }

  async function propose() {
    if (!runId) return;
    setError(null);
    try {
      await api("/policy/change-requests", { method: "POST", json: { run_id: runId } });
      setRunId(null); setCands([]); setFile(null); setVer(""); onDone();
    } catch (err: any) { setError(err.message); }
  }

  const pending = cands.filter((c) => c.review_status === "pending").length;
  const shown = cands.filter((c) => c.diff_status !== "unchanged" || c.review_status !== "accepted");

  return (
    <section className="card space-y-4" aria-labelledby="conv-h">
      <h2 id="conv-h" className="font-semibold">Policy Converter</h2>
      <p className="text-sm text-slate-600">Upload a new policy version (DOCX, PDF or Markdown, under 4 MB). The AI proposes rules with the exact clause they came from; every number is checked against the document. Nothing changes until a Finance Manager approves.</p>
      <form onSubmit={convert} className="grid gap-3 sm:grid-cols-[1fr_10rem_auto] sm:items-end">
        <div><label className="label" htmlFor="pdoc">Policy document</label>
          <input id="pdoc" type="file" className="input" accept=".docx,.pdf,.md,text/markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={(e) => setFile(e.target.files?.[0] || null)} /></div>
        <div><label className="label" htmlFor="pver">Document version</label>
          <input id="pver" className="input" maxLength={20} placeholder="e.g. 1.4" value={ver} onChange={(e) => setVer(e.target.value)} /></div>
        <button className="btn-primary" disabled={!file || !ver.trim() || !!busy}>Convert</button>
      </form>
      {busy && <Spinner label={busy} />}
      {unmapped.length > 0 && <p className="rounded-md bg-amber-50 p-3 text-sm">Sections with no rule found (check manually): {unmapped.join("; ")}</p>}
      {cands.length > 0 && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm" aria-live="polite"><strong>{pending}</strong> of {cands.length} candidate rules still to review.</p>
            <button className="btn-secondary px-3 py-1" onClick={acceptUnchanged}>Accept all unchanged + verified</button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[820px]">
              <thead className="border-b border-slate-200 bg-slate-50"><tr><th className="th">Change</th><th className="th">Rule</th><th className="th">Values</th><th className="th">Source</th><th className="th">Checks</th><th className="th">Review</th></tr></thead>
              <tbody>{shown.map((c) => (
                <tr key={c.id} className="border-b border-slate-100 align-top">
                  <td className="td"><span className={`rounded px-2 py-0.5 text-xs font-medium ${c.diff_status === "new" ? "bg-sky-100 text-sky-900" : c.diff_status === "changed" ? "bg-amber-100 text-amber-900" : c.diff_status === "removed" ? "bg-red-100 text-red-900" : "bg-slate-100"}`}>{c.diff_status}</span></td>
                  <td className="td"><span className="font-mono text-xs">{c.rule_key}</span><span className="block text-xs text-slate-500">{c.rule_type}</span></td>
                  <td className="td">{c.id in editing
                    ? <><label className="sr-only" htmlFor={`e-${c.id}`}>Edit values as JSON</label><textarea id={`e-${c.id}`} className="input font-mono text-xs" rows={4} value={editing[c.id]} onChange={(e) => setEditing({ ...editing, [c.id]: e.target.value })} /></>
                    : <code className="whitespace-pre-wrap break-all text-xs">{JSON.stringify(c.params)}</code>}</td>
                  <td className="td max-w-xs text-xs"><span className="font-medium">{c.clause_ref}</span> “{c.source_quote}”</td>
                  <td className="td text-xs">{c.numbers_verified ? <span className="text-emerald-700">✓ Numbers found in document</span> : <span className="text-red-700">✗ Numbers not found. Edit to accept</span>}<span className="block text-slate-500">{Math.round(c.confidence * 100)}% confidence</span></td>
                  <td className="td">
                    {c.review_status !== "pending" ? <span className="text-xs font-medium">{c.review_status}</span> : (
                      <div className="flex flex-col gap-1">
                        {c.id in editing ? <button className="btn-primary px-2 py-1 text-xs" onClick={() => review(c, "edit")}>Save edit</button> : (
                          <>
                            <button className="btn-primary px-2 py-1 text-xs" disabled={!c.numbers_verified && c.diff_status !== "removed"} onClick={() => review(c, "accept")}>{c.diff_status === "removed" ? "Remove" : "Accept"}</button>
                            {c.diff_status !== "removed" && <button className="btn-secondary px-2 py-1 text-xs" onClick={() => setEditing({ ...editing, [c.id]: JSON.stringify(c.params, null, 1) })}>Edit</button>}
                          </>
                        )}
                        <button className="btn-secondary px-2 py-1 text-xs" onClick={() => review(c, "reject")}>{c.diff_status === "removed" ? "Keep current" : "Reject"}</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <button className="btn-primary" disabled={pending > 0} onClick={propose}>Submit for Finance Manager approval</button>
        </>
      )}
    </section>
  );
}

function ChangeRequests({ crs, canDecide, myId, onDone, setError }: { crs: CR[]; canDecide: boolean; myId?: string; onDone: () => void; setError: (s: string | null) => void }) {
  const [comment, setComment] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<string | null>(null);
  async function decide(id: string, decision: "approved" | "rejected") {
    setError(null);
    try { await api(`/policy/change-requests/${id}/decision`, { method: "POST", json: { decision, comment: comment[id] || null } }); onDone(); }
    catch (err: any) { setError(err.message); }
  }
  if (!crs.length) return null;
  return (
    <section aria-labelledby="cr-h">
      <h2 id="cr-h" className="mb-2 font-semibold">Change requests</h2>
      <ul className="space-y-3">{crs.map((cr) => (
        <li key={cr.id} className="card">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm"><strong className="capitalize">{cr.status}</strong> · proposed {new Date(cr.created_at).toLocaleString()} · {cr.rules.length} rules{cr.comment ? ` · “${cr.comment}”` : ""}</p>
            <button className="btn-secondary px-3 py-1" aria-expanded={open === cr.id} onClick={() => setOpen(open === cr.id ? null : cr.id)}>{open === cr.id ? "Hide rules" : "Show rules"}</button>
          </div>
          {open === cr.id && <div className="mt-3"><RuleTable rules={cr.rules} /></div>}
          {canDecide && cr.status === "pending" && (cr.proposed_by === myId ? <p className="mt-2 text-sm text-slate-600">You proposed this change, so another Finance Manager must decide.</p> : (
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <div className="grow"><label className="label" htmlFor={`c-${cr.id}`}>Comment (required to reject)</label>
                <input id={`c-${cr.id}`} className="input" maxLength={1000} value={comment[cr.id] || ""} onChange={(e) => setComment({ ...comment, [cr.id]: e.target.value })} /></div>
              <button className="btn-primary" onClick={() => decide(cr.id, "approved")}>Approve and activate</button>
              <button className="btn-danger" disabled={!comment[cr.id]?.trim()} onClick={() => decide(cr.id, "rejected")}>Reject</button>
            </div>
          ))}
        </li>
      ))}</ul>
    </section>
  );
}
