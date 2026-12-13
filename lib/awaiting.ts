"use client";
import { useEffect, useState } from "react";
import { supabase } from "./supabase";
import type { Claim, Profile } from "./types";

/** Which claim status waits for which approver (mirrors decide_claim in the database). */
export const STEP_FOR_STATUS: Partial<Record<Claim["status"], { role: Profile["role"] | "manager_of_owner"; label: string }>> = {
  submitted: { role: "manager_of_owner", label: "Manager" },
  manager_approved: { role: "division_head", label: "Division Head" },
  dh_approved: { role: "finance_officer", label: "Finance Officer" },
};

type Row = Pick<Claim, "id" | "status" | "owner_id"> & { owner: { manager_id: string | null } | null };

export function isAwaitingMe(c: Row, me: Pick<Profile, "id" | "role">): boolean {
  if (c.owner_id === me.id) return false;
  const step = STEP_FOR_STATUS[c.status];
  if (!step) return false;
  return step.role === "manager_of_owner" ? c.owner?.manager_id === me.id : step.role === me.role;
}

/** Number of claims waiting for this user's decision. Re-checked on page change and every minute. */
export function useAwaitingCount(me: Pick<Profile, "id" | "role"> | null, refreshKey: string): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!me || me.role === "traveller" || me.role === "finance_manager") { setN(0); return; }
    let alive = true;
    const load = () => supabase().from("claims")
      .select("id,status,owner_id,owner:profiles!claims_owner_id_fkey(manager_id)")
      .in("status", Object.keys(STEP_FOR_STATUS))
      .then(({ data }) => { if (alive && data) setN((data as unknown as Row[]).filter((c) => isAwaitingMe(c, me)).length); });
    load();
    const t = setInterval(load, 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [me?.id, me?.role, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps
  return n;
}
