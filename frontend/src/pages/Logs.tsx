import { useInfiniteQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Pause, Play, Search, X } from "lucide-react";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useLive } from "../api/live";
import type { SystemEvent } from "../api/types";
import { EventList } from "../components/common";
import { Card, ErrorState, Loading, PageHeader, SEVERITY_STYLE } from "../components/ui";

const SEVERITIES = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"];
const COMPONENTS = ["api", "broker", "recovery", "worker", "autoscaler", "fault-injection", "demo"];
const QUICK: [string, string][] = [["All", ""], ["Tasks", "task."], ["Workers", "worker."], ["Recovery", "task.recovered"], ["Scaling", "scale."], ["Stale / duplicate", "task.stale_"]];

export function LogsPage() {
  const live = useLive();
  const [params, setParams] = useSearchParams();
  const [severities, setSeverities] = useState<string[]>([]);
  const [components, setComponents] = useState<string[]>([]);
  const [eventType, setEventType] = useState("");
  const [search, setSearch] = useState("");
  const [tail, setTail] = useState(true);
  const taskId = params.get("task_id") ?? "";
  const workerId = params.get("worker_id") ?? "";

  const filters = useMemo(() => ({ severity: severities, component: components, event_type: eventType, search, task_id: taskId, worker_id: workerId }),
    [severities, components, eventType, search, taskId, workerId]);
  const q = useInfiniteQuery({
    queryKey: ["events", filters],
    queryFn: ({ pageParam }) => api<SystemEvent[]>("/events", { query: { ...filters, limit: 200, before_id: pageParam ?? undefined } }),
    initialPageParam: null as number | null,
    getNextPageParam: (last) => (last.length === 200 ? last[last.length - 1].id : undefined),
    refetchInterval: tail ? 2000 : false,
  });
  const rows = q.data?.pages.flat() ?? [];

  // Live events pushed over WebSocket are merged when they match the filters.
  const matches = (e: SystemEvent) =>
    (!severities.length || severities.includes(e.severity)) && (!components.length || components.includes(e.component)) &&
    (!eventType || e.event_type.startsWith(eventType)) && (!search || e.message.toLowerCase().includes(search.toLowerCase())) &&
    (!taskId || e.task_id === taskId) && (!workerId || e.worker_id === workerId);
  const merged = useMemo(() => {
    if (!tail) return rows;
    const seen = new Set(rows.map((r) => r.id));
    return [...live.events.filter((e) => matches(e) && !seen.has(e.id)), ...rows].sort((a, b) => b.id - a.id);
  }, [rows, live.events, tail]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (list: string[], set: (v: string[]) => void, value: string) => set(list.includes(value) ? list.filter((x) => x !== value) : [...list, value]);

  return (
    <div>
      <PageHeader eyebrow="07 / System logs" title="System events" description="Structured, timestamped events written by every component (persisted in system_events and streamed live)."
        actions={<button className={tail ? "btn-primary" : "btn-ghost"} onClick={() => setTail((t) => !t)}>{tail ? <><Pause className="h-4 w-4" /> Live tail on</> : <><Play className="h-4 w-4" /> Live tail off</>}</button>} />
      <Card bodyClass="p-0">
        <div className="space-y-3 border-b border-navy-700 p-3">
          <div className="flex flex-wrap gap-2">
            {QUICK.map(([label, prefix]) => (
              <button key={label} onClick={() => setEventType(prefix)} className={clsx("rounded-md border px-2.5 py-1 text-xs", eventType === prefix ? "border-cyan bg-cyan-dim text-cyan" : "border-navy-600 text-ink-muted hover:text-ink")}>{label}</button>
            ))}
            <div className="relative ml-auto">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-faint" />
              <input className="input w-64 py-1.5 pl-8 text-xs" placeholder="search messages" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search events" />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] uppercase tracking-wider text-ink-faint">Severity</span>
            {SEVERITIES.map((s) => (
              <button key={s} onClick={() => toggle(severities, setSeverities, s)} className={clsx("rounded-md border px-2 py-0.5 text-[11px] font-semibold", severities.includes(s) ? SEVERITY_STYLE[s] : "border-navy-600 text-ink-faint")}>{s}</button>
            ))}
            <span className="ml-3 text-[11px] uppercase tracking-wider text-ink-faint">Component</span>
            {COMPONENTS.map((c) => (
              <button key={c} onClick={() => toggle(components, setComponents, c)} className={clsx("rounded-md border px-2 py-0.5 text-[11px]", components.includes(c) ? "border-violet bg-violet-dim text-violet" : "border-navy-600 text-ink-faint")}>{c}</button>
            ))}
          </div>
          {(taskId || workerId) && (
            <div className="flex flex-wrap gap-2 text-xs">
              {taskId && <span className="flex items-center gap-1 rounded-md border border-cyan/40 bg-cyan-dim px-2 py-1 text-cyan">task {taskId.slice(0, 8)} <button onClick={() => { params.delete("task_id"); setParams(params); }} aria-label="Clear task filter"><X className="h-3 w-3" /></button></span>}
              {workerId && <span className="flex items-center gap-1 rounded-md border border-violet/40 bg-violet-dim px-2 py-1 text-violet">worker {workerId.slice(0, 8)} <button onClick={() => { params.delete("worker_id"); setParams(params); }} aria-label="Clear worker filter"><X className="h-3 w-3" /></button></span>}
            </div>
          )}
        </div>
        <div className="max-h-[68vh] overflow-y-auto px-4 py-1" data-testid="event-list">
          {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : <EventList events={merged} emptyHint="Try removing some filters." />}
        </div>
        {q.hasNextPage && (
          <div className="border-t border-navy-700 p-3 text-center">
            <button className="btn-ghost" onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>{q.isFetchingNextPage ? "Loading…" : "Load older events"}</button>
          </div>
        )}
      </Card>
    </div>
  );
}
