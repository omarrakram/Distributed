import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Minus, Pause, Plus, Power, Skull } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useLive } from "../api/live";
import type { Scaling, Worker } from "../api/types";
import { useAdminAction } from "../components/common";
import { Badge, Card, Empty, ErrorState, HealthBadge, Loading, Modal, PageHeader, ProgressBar, Stat } from "../components/ui";
import { fmtNum, relTime, shortId } from "../lib/format";

function heartbeatTone(age: number): string {
  return age < 4 ? "text-ok" : age < 8 ? "text-warn" : "text-bad";
}

function WorkerCard({ w, onAction, busy }: { w: Worker; onAction: (kind: "drain" | "kill" | "pause", w: Worker) => void; busy: string | null }) {
  const live = ["ACTIVE", "SUSPECT", "DRAINING"].includes(w.status);
  return (
    <div className={clsx("panel flex flex-col p-4", !live && "opacity-60")} data-testid="worker-card">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-base font-semibold">{w.name}</div>
          <div className="mono truncate text-[11px] text-ink-faint">{shortId(w.id)} · {w.host}{w.pid ? ` · pid ${w.pid}` : ""}</div>
        </div>
        <HealthBadge health={w.health} />
      </div>
      <div className="mt-3 grid grid-cols-3 gap-2 text-center text-xs">
        <div className="rounded-lg bg-navy-900/70 py-2"><div className={clsx("text-sm font-semibold tabular-nums", live ? heartbeatTone(w.heartbeat_age_s) : "text-ink-faint")}>{live ? `${w.heartbeat_age_s.toFixed(1)}s` : "—"}</div><div className="text-ink-faint">heartbeat</div></div>
        <div className="rounded-lg bg-navy-900/70 py-2"><div className="text-sm font-semibold tabular-nums">{fmtNum(w.tasks_completed)}</div><div className="text-ink-faint">completed</div></div>
        <div className="rounded-lg bg-navy-900/70 py-2"><div className={clsx("text-sm font-semibold tabular-nums", w.tasks_failed ? "text-warn" : "")}>{fmtNum(w.tasks_failed)}</div><div className="text-ink-faint">failed</div></div>
      </div>
      <div className="mt-3">
        <div className="mb-1 flex justify-between text-xs text-ink-muted"><span>Capacity {w.active_tasks}/{w.capacity} slots</span><span>{Math.round(w.utilization * 100)}%</span></div>
        <div className="flex gap-1">
          {Array.from({ length: w.capacity }).map((_, i) => (
            <div key={i} className={clsx("h-2 flex-1 rounded-sm", i < w.active_tasks ? "bg-cyan" : "bg-navy-700")} />
          ))}
        </div>
      </div>
      <div className="mt-3 min-h-[52px] space-y-2">
        {w.current_tasks.length ? w.current_tasks.map((t) => (
          <Link key={t.task_id} to={`/tasks?task=${t.task_id}`} className="block rounded-md border border-navy-700 px-2 py-1.5 text-xs hover:border-cyan/50">
            <div className="flex justify-between"><span className="mono text-ink">{t.type} · {shortId(t.task_id)}</span><span className="text-ink-muted">#{t.attempt_count} {t.status}</span></div>
            <div className="mt-1"><ProgressBar value={t.progress ?? 0} /></div>
          </Link>
        )) : <div className="text-xs text-ink-faint">{live ? "Idle — waiting for work (long-poll claim)" : w.stop_reason ?? "Stopped"}</div>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-navy-700 pt-3 text-[11px] text-ink-faint">
        <Badge className="border-navy-600 text-ink-muted">{w.managed ? `agent ${w.agent_id} · ${w.process_state ?? "?"}` : "unmanaged"}</Badge>
        <span>registered {relTime(w.registered_at)}</span>
      </div>
      {live && (
        <div className="mt-3 grid grid-cols-3 gap-2">
          <button className="btn-ghost px-2 py-1.5 text-xs" disabled={!!busy || w.status === "DRAINING"} onClick={() => onAction("drain", w)} title="Drain: stop claiming, finish current tasks, exit">
            <Power className="h-3.5 w-3.5" /> Stop
          </button>
          <button className="btn-warn px-2 py-1.5 text-xs" disabled={!!busy || !w.managed} onClick={() => onAction("pause", w)} title="Fault injection: freeze the process (SIGSTOP / docker pause)">
            <Pause className="h-3.5 w-3.5" /> Freeze
          </button>
          <button className="btn-danger px-2 py-1.5 text-xs" disabled={!!busy || !w.managed} onClick={() => onAction("kill", w)} title="Fault injection: SIGKILL the worker">
            <Skull className="h-3.5 w-3.5" /> Kill
          </button>
        </div>
      )}
    </div>
  );
}

export function WorkersPage() {
  const live = useLive();
  const [showStopped, setShowStopped] = useState(false);
  const [confirm, setConfirm] = useState<{ kind: "drain" | "kill" | "pause"; w: Worker } | null>(null);
  const [pauseSeconds, setPauseSeconds] = useState(25);
  const { run, busy } = useAdminAction();
  const q = useQuery({ queryKey: ["workers", showStopped], queryFn: () => api<Worker[]>("/workers", { query: { include_stopped: showStopped } }), refetchInterval: 2000 });
  const scaling = useQuery({ queryKey: ["scaling"], queryFn: () => api<Scaling>("/scaling"), refetchInterval: 3000 });
  const workers = (showStopped ? q.data : live.workers ?? q.data) ?? [];
  const liveWorkers = workers.filter((w) => ["ACTIVE", "SUSPECT", "DRAINING"].includes(w.status));
  const slots = liveWorkers.reduce((a, w) => a + w.capacity, 0);
  const busySlots = liveWorkers.reduce((a, w) => a + w.active_tasks, 0);

  const doAction = async () => {
    if (!confirm) return;
    const { kind, w } = confirm;
    setConfirm(null);
    if (kind === "drain") await run(`drain-${w.id}`, () => api(`/workers/${w.id}/drain`, { method: "POST", admin: true }), () => `Graceful stop of ${w.name} queued`);
    if (kind === "kill") await run(`kill-${w.id}`, () => api(`/workers/${w.id}/kill`, { method: "POST", admin: true }), () => `${w.name} killed (SIGKILL) — watch recovery in the logs`);
    if (kind === "pause") await run(`pause-${w.id}`, () => api(`/workers/${w.id}/pause`, { body: { seconds: pauseSeconds }, admin: true }), () => `${w.name} frozen for ${pauseSeconds}s`);
  };
  const scale = (delta: number) => run(`scale${delta}`, () => api<{ manual_target: number }>("/scaling/target", { body: { delta }, admin: true }), (r) => `Manual capacity target set to ${r.manual_target}`);
  const cfg = scaling.data?.config;

  return (
    <div>
      <PageHeader eyebrow="04 / Workers" title="Worker management"
        description="Independent worker processes registered with the broker. Heartbeats arrive every 2 s; a worker is suspected after 6 s and declared dead after 10 s of silence."
        actions={
          <>
            <button className="btn-ghost" onClick={() => scale(-1)} disabled={!!busy}><Minus className="h-4 w-4" /> Remove worker</button>
            <button className="btn-primary" onClick={() => scale(1)} disabled={!!busy}><Plus className="h-4 w-4" /> Add worker</button>
          </>
        } />
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Live workers" value={liveWorkers.length} tone="ok" hint={`${liveWorkers.filter((w) => w.status === "SUSPECT").length} suspect · ${liveWorkers.filter((w) => w.status === "DRAINING").length} draining`} />
        <Stat label="Busy slots" value={`${busySlots}/${slots}`} tone="cyan" hint={slots ? `${Math.round((busySlots / slots) * 100)}% utilization` : "no capacity"} />
        <Stat label="Scaling mode" value={cfg?.mode ?? "—"} tone="violet" hint={cfg ? (cfg.mode === "manual" ? `target ${cfg.manual_target}` : `range ${cfg.min_workers}–${cfg.max_workers}`) : undefined} />
        <Stat label="Desired / actual" value={scaling.data ? `${scaling.data.state.desired_workers} / ${scaling.data.state.managed_workers}` : "—"} hint="controller target vs managed processes" />
      </div>
      {cfg?.mode === "auto" && <p className="mb-4 text-xs text-ink-muted">Add/remove switches the autoscaler to manual mode. Kill and freeze are fault injection: the controller replaces crashed workers to keep the desired capacity.</p>}
      <div className="mb-3 flex items-center justify-end">
        <label className="flex items-center gap-2 text-xs text-ink-muted"><input type="checkbox" checked={showStopped} onChange={(e) => setShowStopped(e.target.checked)} /> include stopped / dead workers</label>
      </div>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : !workers.length ? (
        <Card><Empty title="No workers registered" hint="Workers register with the broker when the agent or an operator starts them." /></Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {workers.map((w) => <WorkerCard key={w.id} w={w} busy={busy} onAction={(kind, worker) => setConfirm({ kind, w: worker })} />)}
        </div>
      )}
      <Modal open={!!confirm} onClose={() => setConfirm(null)} title={confirm ? { drain: "Gracefully stop", kill: "Kill", pause: "Freeze" }[confirm.kind] + ` ${confirm.w.name}?` : ""}>
        {confirm && (
          <div className="space-y-4 text-sm text-ink-muted">
            {confirm.kind === "drain" && <p>The worker stops claiming work, finishes its {confirm.w.active_tasks} running task(s) within the graceful timeout, deregisters and exits.</p>}
            {confirm.kind === "kill" && <p>Fault injection: the process receives SIGKILL immediately. Its {confirm.w.active_tasks} running task(s) will be detected via missed heartbeats and reassigned to another worker.</p>}
            {confirm.kind === "pause" && (
              <>
                <p>Fault injection: the process is frozen (it cannot send heartbeats). If frozen longer than the dead timeout, its tasks are reassigned; when it wakes up its stale results are rejected by fencing tokens.</p>
                <label className="block text-xs">Freeze for (seconds)
                  <input className="input mt-1" type="number" min={1} max={300} value={pauseSeconds} onChange={(e) => setPauseSeconds(Number(e.target.value))} />
                </label>
              </>
            )}
            <div className="flex justify-end gap-2">
              <button className="btn-ghost" onClick={() => setConfirm(null)}>Cancel</button>
              <button className={confirm.kind === "drain" ? "btn-primary" : confirm.kind === "kill" ? "btn-danger" : "btn-warn"} onClick={doAction}>Confirm</button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
