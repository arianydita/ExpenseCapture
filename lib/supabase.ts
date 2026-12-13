import { createClient, SupabaseClient } from "@supabase/supabase-js";

let client: SupabaseClient | null = null;

/** Browser client: anon key + the user's session. Reads are limited by Postgres RLS. */
export function supabase(): SupabaseClient {
  if (!client) {
    const url = (process.env.NEXT_PUBLIC_SUPABASE_URL || "").trim().replace(/\/+$/, "").replace(/\/(rest|auth|storage)\/v1$/, "");
    const key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
    if (!url || !key) throw new Error("Supabase is not configured (see .env.example)");
    client = createClient(url, key, { auth: { persistSession: true, autoRefreshToken: true } });
  }
  return client;
}

export const DEMO_DOMAIN = "demo.expensecapture.app";
export const DEMO_ROLES = [
  { key: "traveller", label: "Traveller", who: "Tari Wijaya · Staff, Operations", does: "Capture and submit claims" },
  { key: "manager", label: "Manager", who: "Maya Putri · Tari's manager", does: "First approval" },
  { key: "division_head", label: "Division Head", who: "Dewi Santoso", does: "Approves large or international claims" },
  { key: "finance_officer", label: "Finance Officer", who: "Fajar Nugroho", does: "Final claim approval · proposes policy rules" },
  { key: "finance_manager", label: "Finance Manager", who: "Fitri Lestari", does: "Approves policy changes" },
] as const;

export async function demoSignIn(roleKey: string) {
  const email = `${roleKey.replace("_", ".")}@${DEMO_DOMAIN}`;
  const password = process.env.NEXT_PUBLIC_DEMO_PASSWORD || "";
  const { error } = await supabase().auth.signInWithPassword({ email, password });
  if (error) throw new Error("Demo sign-in failed. The demo may be resetting; try again in a minute.");
}
