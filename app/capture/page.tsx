"use client";
import imageCompression from "browser-image-compression";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { RequireRole } from "@/components/Shell";
import { ErrorBanner, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useSession } from "@/lib/session";
import { supabase } from "@/lib/supabase";
import type { ClaimDetail } from "@/lib/types";

const MAX_BYTES = 1_048_576, MAX_BATCH = 5, MAX_CLAIM = 10;
const CURRENCIES = ["IDR", "SGD", "MYR", "USD", "EUR"];
type Step = "purpose" | "dates" | "destinations" | "currency" | "pax" | "upload" | "processing" | "more";
type Msg = { role: "agent" | "user"; text: string };
type Card = { name: string; state: "queued" | "uploading" | "reading" | "done" | "attention" | "failed"; note?: string };

export default function CapturePage() {
  return <RequireRole><Suspense><Capture /></Suspense></RequireRole>;
}

function Capture() {
  const { places } = useSession();
  const router = useRouter();
  const params = useSearchParams();
  const [step, setStep] = useState<Step>("purpose");
  const [msgs, setMsgs] = useState<Msg[]>([{ role: "agent", text: "Hi! I'll help you prepare an expense claim. What was the trip for?" }]);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ purpose: "", start: "", end: "", destinations: [] as string[], currency: "IDR", paxCount: 1,
    pax: [] as { name: string; department: string }[] });
  const [claimId, setClaimId] = useState<string | null>(null);
  const [count, setCount] = useState(0);
  const [cards, setCards] = useState<Card[]>([]);
  const [dragging, setDragging] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }); }, [msgs, cards]);

  // Resume a draft: /capture?claim=<id>
  useEffect(() => {
    const id = params.get("claim");
    if (!id) return;
    api<ClaimDetail>(`/claims/${id}`).then((d) => {
      if (d.claim.status !== "draft") return;
      setClaimId(id); setCount(d.receipts.length); setStep(d.receipts.length >= MAX_CLAIM ? "more" : "upload");
      setMsgs([{ role: "agent", text: `Continuing "${d.claim.purpose}". It has ${d.receipts.length} of ${MAX_CLAIM} receipts. Upload more, or go to review.` }]);
    }).catch((e) => setError(e.message));
  }, [params]);

  const say = (user: string, agent: string, next: Step) => {
    setMsgs((m) => [...m, { role: "user", text: user }, { role: "agent", text: agent }]);
    setStep(next);
    if (claimId) {
      api(`/claims/${claimId}/chat`, { method: "POST", json: { role: "user", content: user } }).catch(() => {});
    }
  };

  async function createClaim() {
    setError(null);
    if (form.paxCount > 1 && form.pax.some((p) => !p.name.trim() || !p.department.trim())) {
      setError("Enter the name and department of every pax (policy §3.9)."); return;
    }
    try {
      const claim = await api<{ id: string }>("/claims", { method: "POST", json: {
        purpose: form.purpose, trip_start: form.start, trip_end: form.end, destinations: form.destinations,
        report_currency: form.currency, pax_count: form.paxCount,
        pax: form.paxCount > 1 ? form.pax.map((p, i) => ({ ...p, is_claimant: i === 0 })) : [] } });
      setClaimId(claim.id);
      const paxText = form.paxCount > 1 ? `${form.paxCount} pax: ${form.pax.map((p) => `${p.name} (${p.department})`).join(", ")}` : "Just me";
      say(paxText, `Claim created. Upload up to ${MAX_BATCH} receipts at a time (JPG, PNG or PDF, max 1 MB each, ${MAX_CLAIM} per claim). Photos are compressed automatically.`, "upload");
    } catch (e: any) { setError(e.message); }
  }

  async function handleFiles(list: FileList | File[] | null) {
    if (!list || !claimId) return;
    setError(null);
    const files = Array.from(list);
    if (files.length > MAX_BATCH) { setError(`Max ${MAX_BATCH} receipts per upload. You selected ${files.length}.`); return; }
    if (count + files.length > MAX_CLAIM) { setError(`This claim has ${MAX_CLAIM - count} receipt slot(s) left (policy §3.8).`); return; }
    const prepared: { file: Blob; name: string; type: "jpg" | "png" | "pdf" }[] = [];
    for (const f of files) {
      const type = f.type === "application/pdf" ? "pdf" : f.type === "image/png" ? "png" : f.type === "image/jpeg" ? "jpg" : null;
      if (!type) { setError(`${f.name}: only JPG, PNG or PDF files are accepted.`); return; }
      let blob: Blob = f;
      if (type !== "pdf" && f.size > MAX_BYTES) {
        blob = await imageCompression(f, { maxSizeMB: 0.9, maxWidthOrHeight: 2200, useWebWorker: true });
      }
      if (blob.size > MAX_BYTES) {
        setError(`${f.name} is larger than 1 MB${type === "pdf" ? "" : " even after compression"}. Try cropping to just the receipt.`); return;
      }
      prepared.push({ file: blob, name: f.name, type });
    }
    setMsgs((m) => [...m, { role: "user", text: `Uploaded ${prepared.length} receipt(s)` }]);
    setStep("processing");
    const base = cards.length;
    setCards((c) => [...c, ...prepared.map((p) => ({ name: p.name, state: "queued" as const }))]);
    const update = (i: number, patch: Partial<Card>) => setCards((c) => c.map((x, j) => (j === base + i ? { ...x, ...patch } : x)));
    let added = 0;
    // One receipt per request (PRD §3: stays within serverless limits; one failure does not stop the rest)
    for (let i = 0; i < prepared.length; i++) {
      const p = prepared[i];
      try {
        update(i, { state: "uploading" });
        const sig = await api<{ receipt_id: string; path: string; upload_url: string }>("/uploads/sign", {
          method: "POST", json: { claim_id: claimId, file_type: p.type, file_size: p.file.size, file_name: p.name.slice(0, 200) } });
        const token = new URL(sig.upload_url).searchParams.get("token") || "";
        const up = await supabase().storage.from("receipts").uploadToSignedUrl(sig.path, token, p.file, { contentType: p.file.type || undefined });
        if (up.error) throw new Error("Upload failed. Check your connection and try again.");
        added++;
        update(i, { state: "reading", note: "Reading → converting → checking" });
        const d = await api<ClaimDetail>(`/receipts/${sig.receipt_id}/process`, { method: "POST" });
        const r = d.receipts.find((x) => x.id === sig.receipt_id);
        const blockers = d.flags.filter((f) => f.receipt_id === sig.receipt_id && f.severity === "blocker" && !f.resolved);
        const summary = r?.fields.total ? `${r.fields.merchant || "Unknown merchant"} · ${r.fields.currency || ""} ${r.fields.total}` : "Some fields could not be read";
        update(i, { state: blockers.length ? "attention" : "done", note: blockers.length ? `${summary}. Needs your attention in review.` : summary });
      } catch (e: any) {
        update(i, { state: "failed", note: e.message });
      }
    }
    const total = count + added;
    setCount(total);
    setMsgs((m) => [...m, { role: "agent", text: total >= MAX_CLAIM
      ? `That's ${total} of ${MAX_CLAIM} receipts, the maximum for one claim. Let's review everything.`
      : `Any more receipts? (${total} of ${MAX_CLAIM} used)` }]);
    setStep("more");
  }

  const placeKeys = Object.keys(places);
  const today = new Date().toISOString().slice(0, 10);

  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="mb-4 text-2xl font-bold">Capture Claim</h1>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      <div className="card space-y-3" aria-live="polite">
        {msgs.map((m, i) => (
          <div key={i} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
            <p className={`max-w-[85%] rounded-2xl px-4 py-2 text-sm ${m.role === "user" ? "bg-brand text-white" : "bg-slate-100 text-slate-900"}`}>
              <span className="sr-only">{m.role === "user" ? "You: " : "Agent: "}</span>{m.text}
            </p>
          </div>
        ))}
        {cards.length > 0 && (
          <ul className="space-y-2 pt-2" aria-label="Receipt processing">
            {cards.map((c, i) => (
              <li key={i} className="flex items-center justify-between gap-3 rounded-lg border border-slate-200 px-3 py-2 text-sm">
                <span className="truncate font-medium">{c.name}</span>
                <span className="shrink-0 text-xs text-slate-600">
                  {c.state === "uploading" || c.state === "reading" ? <Spinner label={c.state === "uploading" ? "Uploading…" : c.note || "Reading…"} />
                    : c.state === "done" ? <>✅ {c.note}</> : c.state === "attention" ? <>⚠️ {c.note}</>
                    : c.state === "failed" ? <span className="text-red-700">⛔ {c.note}</span> : "Queued"}
                </span>
              </li>
            ))}
          </ul>
        )}
        <div ref={endRef} />
      </div>

      <div className="card mt-4">
        {step === "purpose" && (
          <form onSubmit={(e) => { e.preventDefault(); if (form.purpose.trim().length >= 3) say(form.purpose, "When did the trip start and end?", "dates"); }} className="flex gap-2">
            <label htmlFor="purpose" className="sr-only">Trip purpose</label>
            <input id="purpose" className="input" maxLength={500} placeholder="e.g. Vendor audit in Surabaya" value={form.purpose}
              onChange={(e) => setForm({ ...form, purpose: e.target.value })} autoFocus />
            <button className="btn-primary" disabled={form.purpose.trim().length < 3}>Send</button>
          </form>
        )}
        {step === "dates" && (
          <form onSubmit={(e) => { e.preventDefault(); if (form.start && form.end && form.end >= form.start) say(`${form.start} to ${form.end}`, "Where did you go? Pick one or more destinations.", "destinations"); }} className="grid gap-3 sm:grid-cols-3">
            <div><label className="label" htmlFor="start">Start</label><input id="start" type="date" max={today} className="input" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} /></div>
            <div><label className="label" htmlFor="end">End</label><input id="end" type="date" min={form.start} className="input" value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></div>
            <div className="flex items-end"><button className="btn-primary w-full" disabled={!form.start || !form.end || form.end < form.start}>Send</button></div>
          </form>
        )}
        {step === "destinations" && (
          <div>
            <fieldset className="flex flex-wrap gap-2">
              <legend className="label">Destinations</legend>
              {placeKeys.map((k) => {
                const on = form.destinations.includes(k);
                return (
                  <button key={k} type="button" aria-pressed={on} onClick={() => setForm({ ...form, destinations: on ? form.destinations.filter((x) => x !== k) : [...form.destinations, k] })}
                    className={`rounded-full border px-3 py-1 text-sm ${on ? "border-brand bg-brand text-white" : "border-slate-300 bg-white hover:bg-slate-100"}`}>
                    {places[k].label}{places[k].home ? " (home)" : ""}
                  </button>
                );
              })}
            </fieldset>
            <button className="btn-primary mt-3" disabled={!form.destinations.length} onClick={() => say(form.destinations.map((d) => places[d].label).join(", "),
              "Which currency should the report use? Amounts will be converted with the exchange rate for each receipt's date. Reimbursement is always paid in IDR.", "currency")}>Send</button>
          </div>
        )}
        {step === "currency" && (
          <div className="flex flex-wrap items-end gap-2">
            <div><label className="label" htmlFor="cur">Report currency</label>
              <select id="cur" className="input" value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>
                {CURRENCIES.map((c) => <option key={c}>{c}</option>)}
              </select></div>
            <button className="btn-primary" onClick={() => say(form.currency, "How many people (pax) does this claim cover? If more than one, I need each person's name and department.", "pax")}>Send</button>
          </div>
        )}
        {step === "pax" && (
          <div className="space-y-3">
            <div className="flex items-end gap-2">
              <div><label className="label" htmlFor="paxc">Number of pax</label>
                <input id="paxc" type="number" min={1} max={20} className="input w-28" value={form.paxCount}
                  onChange={(e) => { const n = Math.max(1, Math.min(20, Number(e.target.value) || 1));
                    setForm({ ...form, paxCount: n, pax: Array.from({ length: n }, (_, i) => form.pax[i] || { name: "", department: "" }) }); }} /></div>
            </div>
            {form.paxCount > 1 && form.pax.map((p, i) => (
              <div key={i} className="grid gap-2 sm:grid-cols-2">
                <div><label className="label" htmlFor={`pn${i}`}>Pax {i + 1} name{i === 0 ? " (you)" : ""}</label>
                  <input id={`pn${i}`} className="input" maxLength={120} value={p.name} onChange={(e) => setForm({ ...form, pax: form.pax.map((x, j) => j === i ? { ...x, name: e.target.value } : x) })} /></div>
                <div><label className="label" htmlFor={`pd${i}`}>Department</label>
                  <input id={`pd${i}`} className="input" maxLength={120} value={p.department} onChange={(e) => setForm({ ...form, pax: form.pax.map((x, j) => j === i ? { ...x, department: e.target.value } : x) })} /></div>
              </div>
            ))}
            <button className="btn-primary" onClick={createClaim}>Create claim</button>
          </div>
        )}
        {step === "upload" && (
          <div
            onDragEnter={(e) => { e.preventDefault(); setDragging(true); }}
            onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; setDragging(true); }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false); }}
            onDrop={(e) => { e.preventDefault(); setDragging(false); handleFiles(Array.from(e.dataTransfer.files)); }}>
            <label htmlFor="files" className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-10 text-center transition-colors focus-within:border-brand ${dragging ? "border-brand bg-sky-50" : "border-slate-300 hover:border-brand"}`}>
              <span aria-hidden className="mb-2 text-3xl">{dragging ? "📥" : "🧾"}</span>
              <span className="font-medium">{dragging ? "Drop receipts here" : `Drag receipts here, or click to choose (up to ${Math.min(MAX_BATCH, MAX_CLAIM - count)})`}</span>
              <span className="mt-1 text-sm text-slate-600">JPG, PNG or PDF · max 1 MB each · {count} of {MAX_CLAIM} used</span>
              <input id="files" type="file" multiple accept="image/jpeg,image/png,application/pdf" className="sr-only"
                onChange={(e) => { handleFiles(e.target.files); e.target.value = ""; }} />
            </label>
          </div>
        )}
        {step === "processing" && <Spinner label="Processing receipts one at a time…" />}
        {step === "more" && claimId && (
          <div className="flex flex-wrap gap-2">
            {count < MAX_CLAIM && <button className="btn-secondary" onClick={() => { setMsgs((m) => [...m, { role: "user", text: "Yes, more receipts" }]); setStep("upload"); }}>Yes, add more ({MAX_CLAIM - count} left)</button>}
            <button className="btn-primary" onClick={() => router.push(`/claims/${claimId}`)}>No, review all {count} receipt(s) →</button>
          </div>
        )}
      </div>
      {claimId && <p className="mt-3 text-sm text-slate-600">Draft saved. You can come back to it from the <Link className="underline" href="/dashboard">Dashboard</Link>.</p>}
    </div>
  );
}
