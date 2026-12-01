// Admin unlock state: destructive controls need the X-Admin-Token (and demo mode on the server).
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import { api, getAdminToken, setAdminToken } from "../api/client";

interface AdminState {
  unlocked: boolean;
  promptOpen: boolean;
  openPrompt: () => void;
  closePrompt: () => void;
  unlock: (token: string) => Promise<void>;
  lock: () => void;
}

const AdminContext = createContext<AdminState | null>(null);

export function AdminProvider({ children }: { children: ReactNode }) {
  const [unlocked, setUnlocked] = useState(() => !!getAdminToken());
  const [promptOpen, setPromptOpen] = useState(false);

  const unlock = useCallback(async (token: string) => {
    await api("/admin/verify", { method: "POST", headers: { "X-Admin-Token": token } });
    setAdminToken(token);
    setUnlocked(true);
    setPromptOpen(false);
  }, []);

  const lock = useCallback(() => {
    setAdminToken(null);
    setUnlocked(false);
  }, []);

  return (
    <AdminContext.Provider value={{ unlocked, promptOpen, openPrompt: () => setPromptOpen(true), closePrompt: () => setPromptOpen(false), unlock, lock }}>
      {children}
    </AdminContext.Provider>
  );
}

export function useAdmin(): AdminState {
  const ctx = useContext(AdminContext);
  if (!ctx) throw new Error("useAdmin must be used inside <AdminProvider>");
  return ctx;
}
