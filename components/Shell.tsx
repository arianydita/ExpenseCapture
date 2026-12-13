"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { DEMO_ROLES, demoSignIn } from "@/lib/supabase";
import { useSession } from "@/lib/session";
import { useAwaitingCount } from "@/lib/awaiting";
import { ErrorBanner, Spinner } from "./ui";

const ROLE_LABEL: Record<string, string> = Object.fromEntries(DEMO_ROLES.map((r) => [r.key, r.label]));

export function Header() {
  const { profile, signOut } = useSession();
  const path = usePathname();
  const waiting = useAwaitingCount(profile, path);
  const link = (href: string, label: string, badge = 0) => (
    <Link href={href} className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm ${path.startsWith(href) ? "bg-white/15 font-semibold" : "hover:bg-white/10"}`}
      aria-current={path.startsWith(href) ? "page" : undefined}>
      {label}
      {badge > 0 && <span className="rounded-full bg-amber-300 px-1.5 text-xs font-bold text-slate-900" aria-label={`${badge} waiting for your decision`}>{badge}</span>}
    </Link>
  );
  return (
    <header className="bg-brand text-white">
      <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3">
        <Link href="/" className="font-semibold tracking-tight">ExpenseCapture</Link>
        {profile && (
          <nav className="flex items-center gap-1" aria-label="Main">
            {link("/dashboard", "Dashboard", waiting)}
            {link("/capture", "Capture Claim")}
            {(profile.role === "finance_officer" || profile.role === "finance_manager") && link("/policy", "Policy")}
          </nav>
        )}
        {profile && (
          <div className="flex items-center gap-3 text-sm">
            <span className="hidden sm:inline">{profile.name} · <span className="opacity-80">{ROLE_LABEL[profile.role]}</span></span>
            <button className="rounded-md border border-white/40 px-2 py-1 hover:bg-white/10" onClick={signOut}>Switch role</button>
          </div>
        )}
      </div>
      <p className="bg-amber-100 px-4 py-1.5 text-center text-xs text-amber-900">
        Public demo for Nusantara Corp (fictional). Upload <strong>dummy receipts only</strong>: receipts are read by Google Gemini (free tier), whose inputs may be used by Google. Data resets nightly.
      </p>
    </header>
  );
}

/** One-click demo login (PRD §3: public demo, no real sign-up). */
export function DemoRolePicker({ intro }: { intro?: string }) {
  const { refresh } = useSession();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="mx-auto max-w-3xl">
      <h2 className="text-lg font-semibold">Choose a demo role</h2>
      <p className="mb-4 text-sm text-slate-600">{intro || "Each role sees what that person would see. Switch roles any time from the header."}</p>
      <ErrorBanner message={error} onClose={() => setError(null)} />
      <ul className="grid gap-3 sm:grid-cols-2">
        {DEMO_ROLES.map((r) => (
          <li key={r.key}>
            <button disabled={!!busy} onClick={async () => {
              setBusy(r.key); setError(null);
              try { await demoSignIn(r.key); await refresh(); } catch (e: any) { setError(e.message); } finally { setBusy(null); }
            }} className="card w-full text-left hover:border-brand focus-visible:border-brand">
              <span className="block font-semibold">{r.label}</span>
              <span className="block text-sm text-slate-600">{r.who}</span>
              <span className="mt-1 block text-xs text-slate-500">{r.does}</span>
              {busy === r.key && <span className="mt-2 block"><Spinner label="Signing in…" /></span>}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function RequireRole({ children }: { children: React.ReactNode }) {
  const { loading, profile } = useSession();
  if (loading) return <div className="py-16 text-center"><Spinner label="Loading…" /></div>;
  if (!profile) return <DemoRolePicker />;
  return <>{children}</>;
}
