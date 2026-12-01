import clsx from "clsx";
import {
  Activity, BarChart3, Boxes, Cpu, FlaskConical, Gauge, KeyRound, ListChecks, Lock, Menu, Network, ScrollText, Unlock, X,
} from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useLive } from "../api/live";
import type { Health } from "../api/types";
import { useAdmin } from "../lib/admin";
import { Badge, Dot, HEALTH_STYLE, Modal } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: Gauge },
  { to: "/architecture", label: "Architecture", icon: Network },
  { to: "/tasks", label: "Tasks", icon: ListChecks },
  { to: "/workers", label: "Workers", icon: Cpu },
  { to: "/autoscaling", label: "Autoscaling", icon: Boxes },
  { to: "/analytics", label: "Analytics", icon: BarChart3 },
  { to: "/logs", label: "System logs", icon: ScrollText },
  { to: "/demo", label: "Demo scenarios", icon: FlaskConical },
];

function AdminDialog() {
  const admin = useAdmin();
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await admin.unlock(token.trim());
      setToken("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "invalid token");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={admin.promptOpen} onClose={admin.closePrompt} title="Unlock admin controls">
      <form onSubmit={submit} className="space-y-3">
        <p className="text-sm text-ink-muted">
          Scaling changes, graceful stops, fault injection and demo scenarios require the administrator token
          (<span className="mono text-ink">DTQ_ADMIN_TOKEN</span>). Fault injection additionally requires demo mode on the server.
        </p>
        <input className="input mono" type="password" autoFocus placeholder="admin token" value={token}
          onChange={(e) => setToken(e.target.value)} aria-label="Admin token" />
        {error && <div className="text-sm text-bad">{error}</div>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn-ghost" onClick={admin.closePrompt}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={!token || busy}>{busy ? "Verifying…" : "Unlock"}</button>
        </div>
      </form>
    </Modal>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const live = useLive();
  const admin = useAdmin();
  const location = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);
  const health = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/system/health"), refetchInterval: 5000 });
  const status = health.data?.status ?? (health.isError ? "down" : undefined);

  const nav = (
    <nav className="flex flex-col gap-1 p-3">
      {NAV.map(({ to, label, icon: Icon }) => (
        <NavLink key={to} to={to} end={to === "/"} onClick={() => setMobileOpen(false)}
          className={({ isActive }) => clsx(
            "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition",
            isActive ? "bg-cyan-dim text-cyan shadow-[inset_2px_0_0_#4fd8d6]" : "text-ink-muted hover:bg-navy-800 hover:text-ink",
          )}>
          <Icon className="h-4 w-4" /> {label}
        </NavLink>
      ))}
    </nav>
  );

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-navy-700 bg-navy-950/80 backdrop-blur lg:flex">
        <div className="flex items-center gap-3 border-b border-navy-700 px-5 py-4">
          <div className="grid h-9 w-9 place-items-center rounded-lg border border-cyan/40 bg-cyan-dim"><Activity className="h-5 w-5 text-cyan" /></div>
          <div>
            <div className="text-sm font-bold leading-tight tracking-wide">DISTRIBUTED</div>
            <div className="text-sm font-bold leading-tight tracking-wide text-cyan">TASK QUEUE</div>
          </div>
        </div>
        {nav}
        <div className="mt-auto border-t border-navy-700 p-4 text-[11px] leading-relaxed text-ink-faint">
          Fault tolerance + dynamic worker scaling.<br />Custom broker · PostgreSQL · real worker processes.
        </div>
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 bg-navy-950/80 lg:hidden" onClick={() => setMobileOpen(false)}>
          <aside className="h-full w-64 border-r border-navy-700 bg-navy-900" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b border-navy-700 px-4 py-3">
              <span className="text-sm font-bold">DTQ Control Center</span>
              <button className="btn-ghost px-2 py-1" onClick={() => setMobileOpen(false)} aria-label="Close menu"><X className="h-4 w-4" /></button>
            </div>
            {nav}
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex items-center gap-3 border-b border-navy-700 bg-navy-900/85 px-4 py-3 backdrop-blur md:px-6">
          <button className="btn-ghost px-2 py-1 lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open menu"><Menu className="h-4 w-4" /></button>
          <div className="hidden text-xs text-ink-faint sm:block">{NAV.find((n) => n.to === location.pathname)?.label ?? "Control center"}</div>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Badge className={HEALTH_STYLE[status ?? "degraded"]} title="Overall system health (GET /api/v1/system/health)">
              System {status ?? "…"}
            </Badge>
            <span className="flex items-center gap-2 rounded-md border border-navy-600 bg-navy-800 px-2 py-1 text-[11px] text-ink-muted" data-testid="ws-status">
              <Dot ok={live.conn === "open"} warn={live.conn === "connecting"} pulse={live.conn === "open"} />
              {live.conn === "open" ? "Live" : live.conn === "connecting" ? "Connecting" : "Reconnecting"}
            </span>
            {admin.unlocked ? (
              <button className="btn-ghost px-2 py-1 text-xs text-ok" onClick={admin.lock} title="Lock admin controls">
                <Unlock className="h-3.5 w-3.5" /> Admin
              </button>
            ) : (
              <button className="btn-ghost px-2 py-1 text-xs" onClick={admin.openPrompt} title="Unlock admin controls">
                <Lock className="h-3.5 w-3.5" /> <KeyRound className="h-3.5 w-3.5" /> Unlock
              </button>
            )}
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1500px] flex-1 px-4 py-6 md:px-6">{children}</main>
      </div>
      <AdminDialog />
    </div>
  );
}
