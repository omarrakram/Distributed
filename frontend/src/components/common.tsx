import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import type { SystemEvent } from "../api/types";
import { useAdmin } from "../lib/admin";
import { fmtTime, shortId } from "../lib/format";
import { Empty, SeverityBadge, useToast } from "./ui";

export function EventList({ events, compact, emptyHint }: { events: SystemEvent[]; compact?: boolean; emptyHint?: string }) {
  if (!events.length) return <Empty title="No events yet" hint={emptyHint} />;
  return (
    <ul className="divide-y divide-navy-700/70">
      {events.map((e) => (
        <li key={e.id} className={clsx("flex gap-3 py-2 text-sm", e.severity === "CRITICAL" && "bg-bad/5")}>
          <span className="mono w-[88px] shrink-0 pt-0.5 text-[11px] text-ink-faint">{fmtTime(e.ts)}</span>
          <span className="w-[76px] shrink-0"><SeverityBadge severity={e.severity} /></span>
          <div className="min-w-0 flex-1">
            <div className="text-ink">{e.message}</div>
            {!compact && (
              <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-ink-faint">
                <span className="mono">{e.component} · {e.event_type}</span>
                {e.task_id && <Link className="mono text-cyan hover:underline" to={`/tasks?task=${e.task_id}`}>task {shortId(e.task_id)}</Link>}
                {e.worker_id && <Link className="mono text-violet hover:underline" to={`/logs?worker_id=${e.worker_id}`}>worker {shortId(e.worker_id)}</Link>}
              </div>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Wrap an admin-only mutation: prompts for the token when locked, reports success/failure as toasts. */
export function useAdminAction() {
  const admin = useAdmin();
  const toast = useToast();
  const qc = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async <T,>(key: string, fn: () => Promise<T>, success?: (r: T) => string) => {
    if (!admin.unlocked) {
      admin.openPrompt();
      return undefined;
    }
    setBusy(key);
    try {
      const result = await fn();
      if (success) toast("ok", success(result));
      await qc.invalidateQueries();
      return result;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        admin.lock();
        admin.openPrompt();
      }
      toast("bad", err instanceof Error ? err.message : String(err));
      return undefined;
    } finally {
      setBusy(null);
    }
  }, [admin, toast, qc]);
  return { run, busy };
}
