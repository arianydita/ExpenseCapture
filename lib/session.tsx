"use client";
import { createContext, useContext, useEffect, useState } from "react";
import { api } from "./api";
import { supabase } from "./supabase";
import type { Place, Profile } from "./types";

interface SessionState { loading: boolean; profile: Profile | null; places: Record<string, Place>; refresh: () => Promise<void>; signOut: () => Promise<void>; }
const Ctx = createContext<SessionState>({ loading: true, profile: null, places: {}, refresh: async () => {}, signOut: async () => {} });

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ loading: boolean; profile: Profile | null; places: Record<string, Place> }>({ loading: true, profile: null, places: {} });

  async function refresh() {
    try {
      const { data } = await supabase().auth.getSession();
      if (!data.session) { setState({ loading: false, profile: null, places: {} }); return; }
      const me = await api<{ profile: Profile; places: Record<string, Place> }>("/me");
      setState({ loading: false, profile: me.profile, places: me.places });
    } catch {
      setState({ loading: false, profile: null, places: {} });
    }
  }
  async function signOut() { await supabase().auth.signOut(); setState({ loading: false, profile: null, places: {} }); }

  useEffect(() => {
    refresh();
    const { data } = supabase().auth.onAuthStateChange(() => { refresh(); });
    return () => data.subscription.unsubscribe();
  }, []);

  return <Ctx.Provider value={{ ...state, refresh, signOut }}>{children}</Ctx.Provider>;
}

export const useSession = () => useContext(Ctx);
