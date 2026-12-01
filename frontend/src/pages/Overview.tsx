import { useQuery } from "@tanstack/react-query";
import { Activity, CheckCircle2, Clock, Cpu, Hourglass, Layers, RefreshCcw, Timer, XCircle, Zap } from "lucide-react";
import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, Legend, Line, Tooltip, XAxis, YAxis } from "recharts";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useLive } from "../api/live";
import type { Health, Metrics, Sample, Worker } from "../api/types";
import { axisProps, C, ChartBox, gridProps, legendProps, S, timeTick, tooltipProps } from "../components/charts";
import { EventList } from "../components/common";
import { Card, Dot, Empty, ErrorState, HealthBadge, Loading, PageHeader, ProgressBar, Stat } from "../components/ui";
import { fmtMs, fmtNum, fmtPct } from "../lib/format";

function useMetrics(): { metrics: Metrics | undefined; error: unknown; refetch: () => void } {
  const live = useLive();
  const q = useQuery({ queryKey: ["metrics"], queryFn: () => api<Metrics>("/metrics"), refetchInterval: live.conn === "open" ? false : 4000 });
  return { metrics: live.metrics ?? q.data, error: q.error, refetch: q.refetch };
}

function ComponentHealth() {
  const q = useQuery({ queryKey: ["health"], queryFn: () => api<Health>("/system/health"), refetchInterval: 5000 });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorState error={q.error} onRetry={q.refetch} />;
  const c = q.data!.components;
  const rows: [string, boolean, string][] = [
    ["API service", c.api.ok, `v${c.api.version}`],
    ["PostgreSQL", c.database.ok, c.database.ok ? `${c.database.latency_ms} ms` : String(c.database.error ?? "down")],
    ["Task broker", c.broker.ok, c.broker.ok ? `${c.broker.latency_ms} ms · leader ${c.broker.recovery_leader ? "yes" : "no"}` : "unreachable"],
    ["Autoscaler", c.autoscaler.ok, c.autoscaler.ok ? `${c.autoscaler.mode} · heartbeat ${c.autoscaler.heartbeat_age_s}s` : "no heartbeat"],
    ...c.agents.map((a) => [`Agent ${a.agent_id ?? a.url}`, a.ok, a.ok ? `${a.backend} · ${a.managed} managed` : "unreachable"] as [string, boolean, string]),
    ["Workers", c.workers.ok, `${c.workers.ACTIVE} active · ${c.workers.SUSPECT} suspect · ${c.workers.DRAINING} draining`],
  ];
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-sm text-ink-muted">Overall</span>
        <HealthBadge health={q.data!.status} />
      </div>
      <ul className="space-y-2">
        {rows.map(([name, ok, detail]) => (
          <li key={name} className="flex items-center gap-3 text-sm">
            <Dot ok={ok} />
            <span className="w-32 shrink-0 text-ink">{name}</span>
            <span className="truncate text-xs text-ink-muted">{detail}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function WorkerStrip({ workers }: { workers: Worker[] }) {
  const live = workers.filter((w) => ["ACTIVE", "SUSPECT", "DRAINING"].includes(w.status));
  if (!live.length) return <Empty title="No live workers" hint="The autoscaler starts workers automatically." />;
  return (
    <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
      {live.map((w) => (
        <div key={w.id} className="rounded-lg border border-navy-700 bg-navy-900/60 px-3 py-2">
          <div className="flex items-center justify-between gap-2 text-sm">
            <span className="flex items-center gap-2 truncate font-medium"><Dot ok={w.status === "ACTIVE"} warn={w.status !== "DEAD"} /> {w.name}</span>
            <span className="text-xs text-ink-muted">{w.active_tasks}/{w.capacity}</span>
          </div>
          <div className="mt-2"><ProgressBar value={w.utilization} tone={w.utilization >= 1 ? "warn" : "cyan"} /></div>
        </div>
      ))}
    </div>
  );
}

export function OverviewPage() {
  const live = useLive();
  const { metrics: m, error, refetch } = useMetrics();
  const series = useQuery({ queryKey: ["timeseries", 15], queryFn: () => api<Sample[]>("/metrics/timeseries", { query: { minutes: 15 } }), refetchInterval: 5000 });
  const workersQ = useQuery({ queryKey: ["workers"], queryFn: () => api<Worker[]>("/workers"), refetchInterval: live.conn === "open" ? false : 4000 });
  const workers = live.workers ?? workersQ.data ?? [];

  if (!m) return error ? <ErrorState error={error} onRetry={refetch} /> : <Loading label="Connecting to the control plane…" />;

  const statusData = [
    { name: "Pending", value: m.pending, color: C.sky },
    { name: "Assigned", value: m.assigned, color: C.warn },
    { name: "Running", value: m.running, color: C.cyan },
    { name: "Retry wait", value: m.retry_wait, color: C.warn },
    { name: "Completed", value: m.completed, color: C.ok },
    { name: "Failed", value: m.failed, color: C.bad },
  ];

  return (
    <div>
      <PageHeader eyebrow="01 / Overview" title="System overview"
        description="Live state of the distributed task queue. Every number is computed from persisted task, attempt and worker records."
        actions={<Link className="btn-primary" to="/tasks">Submit tasks</Link>} />

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Stat label="Submitted" value={fmtNum(m.submitted)} icon={<Layers className="h-4 w-4" />} hint={`${fmtNum(m.queue_depth)} waiting in queue`} />
        <Stat label="Pending" value={fmtNum(m.pending)} tone="cyan" icon={<Hourglass className="h-4 w-4" />} hint={`${m.retry_wait} in retry wait`} />
        <Stat label="Running" value={fmtNum(m.running + m.assigned)} tone="cyan" icon={<Activity className="h-4 w-4" />} hint={`${m.assigned} assigned, ${m.running} running`} />
        <Stat label="Completed" value={fmtNum(m.completed)} tone="ok" icon={<CheckCircle2 className="h-4 w-4" />} hint={`${m.completed_1m} in the last minute`} />
        <Stat label="Failed" value={fmtNum(m.failed)} tone={m.failed ? "bad" : "default"} icon={<XCircle className="h-4 w-4" />} hint="after bounded retries" />
        <Stat label="Retried" value={fmtNum(m.retried)} tone={m.retried ? "warn" : "default"} icon={<RefreshCcw className="h-4 w-4" />} hint={`${m.retries} extra attempts`} />
        <Stat label="Active workers" value={fmtNum(m.workers.live)} tone="ok" icon={<Cpu className="h-4 w-4" />} hint={`${m.workers.busy} busy · ${m.workers.idle} idle`} />
        <Stat label="Utilization" value={fmtPct(m.workers.utilization)} icon={<Cpu className="h-4 w-4" />} hint={`${m.workers.busy_slots}/${m.workers.total_slots} slots`} />
        <Stat label="Throughput" value={`${fmtNum(m.throughput_per_s_1m, 2)}/s`} tone="cyan" icon={<Zap className="h-4 w-4" />} hint={`${fmtNum(m.throughput_per_min_5m, 1)}/min over 5 min`} />
        <Stat label="Avg execution" value={fmtMs(m.avg_execution_ms)} icon={<Timer className="h-4 w-4" />} hint={`5 min: ${fmtMs(m.avg_execution_ms_5m)}`} />
        <Stat label="Avg queue wait" value={fmtMs(m.avg_queue_wait_ms)} icon={<Clock className="h-4 w-4" />} hint={`5 min: ${fmtMs(m.avg_queue_wait_ms_5m)}`} />
        <Stat label="p95 latency" value={fmtMs(m.p95_latency_ms)} icon={<Clock className="h-4 w-4" />} hint={`p50 ${fmtMs(m.p50_latency_ms)}`} />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Queue, capacity and throughput" subtitle="Sampled every 5 s by the autoscaler (last 15 min)" className="xl:col-span-2">
          {series.data && series.data.length > 1 ? (
            <div className="space-y-2">
              <div className="text-[11px] text-ink-muted">Queue depth and live workers (count)</div>
              <ChartBox height={170}>
                <ComposedChart data={series.data} syncId="overview" margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid {...gridProps} />
                  <XAxis dataKey="ts" tickFormatter={timeTick} {...axisProps} minTickGap={40} />
                  <YAxis {...axisProps} allowDecimals={false} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} />
                  <Legend {...legendProps} />
                  <Area type="monotone" dataKey="queue_depth" name="Queue depth" stroke={S[0]} fill={S[0]} fillOpacity={0.15} strokeWidth={2} isAnimationActive={false} />
                  <Line type="stepAfter" dataKey="live_workers" name="Live workers" stroke={S[1]} strokeWidth={2} dot={false} isAnimationActive={false} />
                </ComposedChart>
              </ChartBox>
              <div className="text-[11px] text-ink-muted">Throughput (completed tasks per second)</div>
              <ChartBox height={130}>
                <ComposedChart data={series.data} syncId="overview" margin={{ top: 4, right: 8, left: -12, bottom: 0 }}>
                  <CartesianGrid {...gridProps} />
                  <XAxis dataKey="ts" tickFormatter={timeTick} {...axisProps} minTickGap={40} />
                  <YAxis {...axisProps} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} />
                  <Line type="monotone" dataKey="throughput_per_s" name="Throughput (tasks/s)" stroke={S[0]} strokeWidth={2} dot={false} isAnimationActive={false} />
                </ComposedChart>
              </ChartBox>
            </div>
          ) : <Empty title="Collecting samples…" hint="The autoscaler records a sample every 5 seconds." />}
        </Card>
        <Card title="System health" subtitle="Probed every 5 s">
          <ComponentHealth />
        </Card>
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Task states" subtitle="All tasks by lifecycle state">
          <ChartBox height={220}>
            <BarChart data={statusData} layout="vertical" margin={{ left: 10, right: 16 }}>
              <CartesianGrid {...gridProps} horizontal={false} vertical />
              <XAxis type="number" {...axisProps} allowDecimals={false} />
              <YAxis type="category" dataKey="name" {...axisProps} width={80} />
              <Tooltip {...tooltipProps} />
              <Bar dataKey="value" radius={[0, 4, 4, 0]} isAnimationActive={false}>
                {statusData.map((d) => <Cell key={d.name} fill={d.color} />)}
              </Bar>
            </BarChart>
          </ChartBox>
        </Card>
        <Card title="Workers" subtitle="Slots in use per live worker" actions={<Link className="text-xs text-cyan hover:underline" to="/workers">Manage →</Link>}>
          <WorkerStrip workers={workers} />
        </Card>
        <Card title="Live system events" subtitle="Streamed over WebSocket" actions={<Link className="text-xs text-cyan hover:underline" to="/logs">All logs →</Link>} bodyClass="max-h-[320px] overflow-y-auto py-1">
          <EventList events={live.events.slice(0, 40)} compact emptyHint="Events appear as soon as tasks or workers change state." />
        </Card>
      </div>
    </div>
  );
}
