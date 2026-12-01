import clsx from "clsx";
import { AlertTriangle, Inbox, Loader2, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import type { TaskStatus } from "../api/types";

// ------------------------------------------------------------------ status colours
export const TASK_STATUS_STYLE: Record<TaskStatus, string> = {
  PENDING: "text-sky border-sky/40 bg-sky-dim",
  ASSIGNED: "text-warn border-warn/40 bg-warn-dim",
  RUNNING: "text-cyan border-cyan/40 bg-cyan-dim",
  COMPLETED: "text-ok border-ok/40 bg-ok-dim",
  RETRY_WAIT: "text-warn border-warn/40 bg-warn-dim",
  FAILED: "text-bad border-bad/40 bg-bad-dim",
};

export const HEALTH_STYLE: Record<string, string> = {
  HEALTHY: "text-ok border-ok/40 bg-ok-dim",
  ACTIVE: "text-ok border-ok/40 bg-ok-dim",
  SUSPECT: "text-warn border-warn/40 bg-warn-dim",
  DRAINING: "text-violet border-violet/40 bg-violet-dim",
  DEAD: "text-bad border-bad/40 bg-bad-dim",
  STOPPED: "text-ink-muted border-navy-600 bg-navy-800",
  healthy: "text-ok border-ok/40 bg-ok-dim",
  degraded: "text-warn border-warn/40 bg-warn-dim",
  down: "text-bad border-bad/40 bg-bad-dim",
};

export const SEVERITY_STYLE: Record<string, string> = {
  DEBUG: "text-ink-faint border-navy-600 bg-navy-800",
  INFO: "text-sky border-sky/30 bg-sky-dim",
  WARNING: "text-warn border-warn/40 bg-warn-dim",
  ERROR: "text-bad border-bad/40 bg-bad-dim",
  CRITICAL: "text-navy-950 border-bad bg-bad",
};

export function Badge({ children, className, title }: { children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={clsx("inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-2 py-0.5 text-[11px] font-semibold tracking-wide", className)}>
      {children}
    </span>
  );
}

export function StatusBadge({ status }: { status: TaskStatus }) {
  return <Badge className={TASK_STATUS_STYLE[status]}>{status.replace("_", " ")}</Badge>;
}

export function HealthBadge({ health }: { health: string }) {
  return <Badge className={HEALTH_STYLE[health] ?? HEALTH_STYLE.STOPPED}>{health}</Badge>;
}

export function SeverityBadge({ severity }: { severity: string }) {
  return <Badge className={SEVERITY_STYLE[severity] ?? SEVERITY_STYLE.INFO}>{severity}</Badge>;
}

export function Dot({ ok, warn, pulse }: { ok: boolean; warn?: boolean; pulse?: boolean }) {
  const color = ok ? "bg-ok" : warn ? "bg-warn" : "bg-bad";
  return (
    <span className="relative inline-flex h-2.5 w-2.5">
      {pulse && <span className={clsx("absolute inline-flex h-full w-full rounded-full animate-pulseRing", color)} />}
      <span className={clsx("relative inline-flex h-2.5 w-2.5 rounded-full", color)} />
    </span>
  );
}

// ------------------------------------------------------------------ layout pieces
export function Card({ title, subtitle, actions, children, className, bodyClass }: {
  title?: ReactNode; subtitle?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; bodyClass?: string;
}) {
  return (
    <section className={clsx("panel", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-start justify-between gap-2 border-b border-navy-700/80 px-4 py-3">
          <div>
            {title && <h2 className="label">{title}</h2>}
            {subtitle && <p className="mt-0.5 text-xs text-ink-muted">{subtitle}</p>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={clsx("p-4", bodyClass)}>{children}</div>
    </section>
  );
}

export function PageHeader({ eyebrow, title, description, actions }: { eyebrow: string; title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <div className="label">{eyebrow}</div>
        <h1 className="mt-1 text-2xl font-bold tracking-tight text-ink md:text-3xl">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-ink-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Stat({ label, value, hint, tone = "default", icon }: {
  label: string; value: ReactNode; hint?: ReactNode; tone?: "default" | "ok" | "warn" | "bad" | "cyan" | "violet"; icon?: ReactNode;
}) {
  const toneClass = { default: "text-ink", ok: "text-ok", warn: "text-warn", bad: "text-bad", cyan: "text-cyan", violet: "text-violet" }[tone];
  return (
    <div className="panel flex min-w-0 flex-col justify-between px-4 py-3">
      <div className="flex items-center justify-between gap-2 text-[11px] font-semibold uppercase tracking-wider text-ink-faint">
        <span className="truncate">{label}</span>
        {icon && <span className="text-ink-faint">{icon}</span>}
      </div>
      <div className={clsx("mt-1 truncate text-2xl font-bold tabular-nums", toneClass)}>{value}</div>
      {hint && <div className="mt-0.5 truncate text-xs text-ink-muted">{hint}</div>}
    </div>
  );
}

export function ProgressBar({ value, tone = "cyan" }: { value: number; tone?: "cyan" | "ok" | "warn" | "bad" }) {
  const color = { cyan: "bg-cyan", ok: "bg-ok", warn: "bg-warn", bad: "bg-bad" }[tone];
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-navy-700">
      <div className={clsx("h-full rounded-full transition-all duration-500", color)} style={{ width: `${Math.max(0, Math.min(100, value * 100))}%` }} />
    </div>
  );
}

export function KeyValue({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(110px,auto)_1fr] gap-x-4 gap-y-1.5 text-sm">
      {items.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-ink-faint">{k}</dt>
          <dd className="min-w-0 break-words text-ink">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function JsonBlock({ value, maxHeight = "18rem" }: { value: unknown; maxHeight?: string }) {
  return (
    <pre className="mono overflow-auto rounded-lg border border-navy-700 bg-navy-950/70 p-3 text-xs leading-relaxed text-ink-muted" style={{ maxHeight }}>
      {JSON.stringify(value, null, 2)}
    </pre>
  );
}

// ------------------------------------------------------------------ states
export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-sm text-ink-muted" role="status">
      <Loader2 className="h-4 w-4 animate-spin text-cyan" /> {label}
    </div>
  );
}

export function Empty({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 py-10 text-center">
      <Inbox className="h-6 w-6 text-ink-faint" />
      <div className="text-sm font-medium text-ink-muted">{title}</div>
      {hint && <div className="max-w-sm text-xs text-ink-faint">{hint}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const message = error instanceof Error ? error.message : String(error);
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-8 text-center" role="alert">
      <AlertTriangle className="h-6 w-6 text-bad" />
      <div className="text-sm text-bad">{message}</div>
      {onRetry && <button className="btn-ghost" onClick={onRetry}>Retry</button>}
    </div>
  );
}

// ------------------------------------------------------------------ overlays
export function Drawer({ open, onClose, title, children, wide }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-navy-950/70 backdrop-blur-sm" onClick={onClose}>
      <aside className={clsx("h-full w-full overflow-y-auto border-l border-navy-700 bg-navy-850 shadow-2xl", wide ? "max-w-4xl" : "max-w-2xl")} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-navy-700 bg-navy-850/95 px-5 py-3 backdrop-blur">
          <div className="min-w-0 truncate text-base font-semibold">{title}</div>
          <button className="btn-ghost px-2 py-1" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></button>
        </div>
        <div className="space-y-5 p-5">{children}</div>
      </aside>
    </div>
  );
}

export function Modal({ open, onClose, title, children }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-navy-950/75 p-4 backdrop-blur-sm" onClick={onClose}>
      <div className="panel w-full max-w-md p-5" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="mb-4 flex items-center justify-between">
          <h3 className="text-lg font-semibold">{title}</h3>
          <button className="btn-ghost px-2 py-1" onClick={onClose} aria-label="Close"><X className="h-4 w-4" /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ toasts
interface Toast { id: number; tone: "ok" | "bad" | "info"; message: string }
const ToastContext = createContext<(tone: Toast["tone"], message: string) => void>(() => undefined);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((tone: Toast["tone"], message: string) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, tone, message }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 5000);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div className="fixed bottom-4 right-4 z-[60] flex max-w-sm flex-col gap-2" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={clsx("panel px-4 py-3 text-sm", t.tone === "ok" && "border-ok/50 text-ok", t.tone === "bad" && "border-bad/50 text-bad", t.tone === "info" && "border-cyan/50 text-cyan")}>
            {t.message}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  return useContext(ToastContext);
}
