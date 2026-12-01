import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Minus, Plus, Save } from "lucide-react";
import { useEffect, useState } from "react";
import { CartesianGrid, ComposedChart, Area, Legend, Line, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import { useLive } from "../api/live";
import type { Decision, Sample, Scaling, ScalingConfig } from "../api/types";
import { axisProps, ChartBox, gridProps, legendProps, S, timeTick, tooltipProps } from "../components/charts";
import { useAdminAction } from "../components/common";
import { Badge, Card, Empty, ErrorState, KeyValue, Loading, PageHeader, Stat } from "../components/ui";
import { fmtTime, relTime } from "../lib/format";

const FIELDS: { key: keyof ScalingConfig; label: string; step: number; hint: string }[] = [
  { key: "min_workers", label: "Minimum workers", step: 1, hint: "never scale below" },
  { key: "max_workers", label: "Maximum workers", step: 1, hint: "hard upper bound (≤ 16)" },
  { key: "worker_capacity", label: "Slots per new worker", step: 1, hint: "concurrent tasks per worker" },
  { key: "scale_step", label: "Scale-up step", step: 1, hint: "workers added per decision" },
  { key: "scale_up_backlog_per_worker", label: "Scale-up backlog / worker", step: 0.5, hint: "queued tasks per worker" },
  { key: "scale_up_utilization", label: "Scale-up utilization", step: 0.05, hint: "0..1 busy-slot ratio" },
  { key: "scale_up_sustain_seconds", label: "Scale-up sustain (s)", step: 1, hint: "pressure must last" },
  { key: "scale_down_utilization", label: "Scale-down utilization", step: 0.05, hint: "0..1, below scale-up" },
  { key: "scale_down_backlog", label: "Scale-down backlog", step: 1, hint: "max queued tasks" },
  { key: "scale_down_sustain_seconds", label: "Scale-down sustain (s)", step: 1, hint: "low load must last" },
  { key: "cooldown_seconds", label: "Cooldown (s)", step: 1, hint: "between scaling actions" },
  { key: "interval_seconds", label: "Monitoring interval (s)", step: 0.5, hint: "control-loop period" },
  { key: "graceful_timeout_seconds", label: "Graceful shutdown (s)", step: 1, hint: "drain time before kill" },
];

const ACTION_STYLE: Record<string, string> = {
  scale_up: "text-ok border-ok/40 bg-ok-dim", scale_down: "text-violet border-violet/40 bg-violet-dim",
  replace: "text-warn border-warn/40 bg-warn-dim", reconcile: "text-sky border-sky/40 bg-sky-dim",
  manual_target: "text-cyan border-cyan/40 bg-cyan-dim", hold: "text-ink-muted border-navy-600",
};

function Timer({ since, need, label }: { since: string | null; need: number; label: string }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 500); return () => clearInterval(t); }, []);
  if (!since) return <div className="text-xs text-ink-faint">{label}: not active</div>;
  const elapsed = (Date.now() - new Date(since).getTime()) / 1000;
  const pct = Math.min(1, elapsed / Math.max(need, 0.001));
  return (
    <div className="text-xs text-ink-muted">
      <div className="flex justify-between"><span>{label}</span><span className="tabular-nums">{elapsed.toFixed(0)}s / {need}s</span></div>
      <div className="mt-1 h-1.5 rounded-full bg-navy-700"><div className="h-full rounded-full bg-warn" style={{ width: `${pct * 100}%` }} /></div>
    </div>
  );
}

export function AutoscalingPage() {
  const live = useLive();
  const q = useQuery({ queryKey: ["scaling"], queryFn: () => api<Scaling>("/scaling"), refetchInterval: live.conn === "open" ? 5000 : 2000 });
  const decisions = useQuery({ queryKey: ["decisions"], queryFn: () => api<Decision[]>("/scaling/decisions", { query: { limit: 100 } }), refetchInterval: 3000 });
  const samples = useQuery({ queryKey: ["timeseries", 30], queryFn: () => api<Sample[]>("/metrics/timeseries", { query: { minutes: 30 } }), refetchInterval: 5000 });
  const { run, busy } = useAdminAction();
  const scaling = live.scaling ?? q.data;
  const [draft, setDraft] = useState<Partial<ScalingConfig>>({});
  useEffect(() => { if (scaling && !Object.keys(draft).length) setDraft(scaling.config); }, [scaling]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!scaling) return q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : <Loading />;
  const { config: cfg, state } = scaling;
  const changed = FIELDS.filter((f) => draft[f.key] !== undefined && Number(draft[f.key]) !== Number(cfg[f.key]));
  const save = () => run("save", () => api<ScalingConfig>("/scaling/config", {
    method: "PUT", admin: true, body: Object.fromEntries(changed.map((f) => [f.key, Number(draft[f.key])])),
  }), () => "Autoscaler configuration saved");
  const setMode = (mode: "auto" | "manual") => run("mode", () => api("/scaling/mode", { body: { mode }, admin: true }), () => `Mode set to ${mode}`);
  const setTarget = (delta: number) => run("target", () => api<ScalingConfig>("/scaling/target", { body: { delta }, admin: true }), (r) => `Manual target ${r.manual_target}`);
  const heartbeatOk = state.heartbeat_age_s !== null && state.heartbeat_age_s < 15;

  return (
    <div>
      <PageHeader eyebrow="05 / Autoscaling" title="Dynamic worker scaling"
        description="MEASURE queue depth and busy workers → DECIDE against thresholds sustained over time → ACT by starting or draining real worker processes within [min, max] → WAIT for the cooldown." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Mode" value={cfg.mode.toUpperCase()} tone={cfg.mode === "auto" ? "ok" : "violet"} hint={cfg.mode === "manual" ? `fixed target ${cfg.manual_target}` : `range ${cfg.min_workers}–${cfg.max_workers}`} />
        <Stat label="Desired workers" value={state.desired_workers} tone="cyan" hint="controller target" />
        <Stat label="Actual workers" value={state.managed_workers} tone={state.managed_workers === state.desired_workers ? "ok" : "warn"} hint="running processes (agents)" />
        <Stat label="Queue depth" value={state.last_metrics?.queue_depth ?? "—"} hint={`utilization ${Math.round((state.last_metrics?.utilization ?? 0) * 100)}%`} />
        <Stat label="Controller" value={heartbeatOk ? "alive" : "stale"} tone={heartbeatOk ? "ok" : "bad"} hint={state.heartbeat_age_s !== null ? `heartbeat ${state.heartbeat_age_s.toFixed(1)}s ago` : "no heartbeat"} />
      </div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Card title="Controller" subtitle={state.leader_id ? `leader ${state.leader_id}` : "no leader"}>
          <div className="mb-4 flex gap-2">
            {(["auto", "manual"] as const).map((m) => (
              <button key={m} className={clsx("btn flex-1 border", cfg.mode === m ? "border-cyan bg-cyan-dim text-cyan" : "border-navy-600 bg-navy-800 text-ink-muted")}
                onClick={() => cfg.mode !== m && setMode(m)} disabled={!!busy}>{m === "auto" ? "Automatic" : "Manual"}</button>
            ))}
          </div>
          <div className="mb-4 flex items-center justify-between rounded-lg border border-navy-700 p-3">
            <div><div className="text-xs text-ink-muted">Manual capacity</div><div className="text-2xl font-bold tabular-nums">{cfg.manual_target}</div></div>
            <div className="flex gap-2">
              <button className="btn-ghost px-2" onClick={() => setTarget(-1)} disabled={!!busy} aria-label="Decrease capacity"><Minus className="h-4 w-4" /></button>
              <button className="btn-ghost px-2" onClick={() => setTarget(1)} disabled={!!busy} aria-label="Increase capacity"><Plus className="h-4 w-4" /></button>
            </div>
          </div>
          <div className="space-y-3">
            <Timer since={state.pressure_since} need={cfg.scale_up_sustain_seconds} label="Scale-up pressure sustained" />
            <Timer since={state.idle_since} need={cfg.scale_down_sustain_seconds} label="Low load sustained" />
            <KeyValue items={[["Last decision", state.last_decision ?? "—"], ["Last scaling action", relTime(state.last_scale_at)],
              ["Agents", scaling.agents.map((a) => `${a.agent_id ?? a.url} (${a.ok ? a.backend : "down"})`).join(", ") || "—"]]} />
          </div>
        </Card>

        <Card title="Capacity vs demand" subtitle="Desired/managed workers against queue depth (last 30 min)" className="xl:col-span-2">
          {samples.data && samples.data.length > 1 ? (
            <div className="space-y-2">
              <div className="text-[11px] text-ink-muted">Workers (desired, running processes, busy)</div>
              <ChartBox height={180}>
                <ComposedChart data={samples.data} syncId="scaling" margin={{ left: -12, right: 8, top: 4 }}>
                  <CartesianGrid {...gridProps} />
                  <XAxis dataKey="ts" tickFormatter={timeTick} {...axisProps} minTickGap={40} />
                  <YAxis {...axisProps} allowDecimals={false} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} />
                  <Legend {...legendProps} />
                  <Line type="stepAfter" dataKey="desired_workers" name="Desired" stroke={S[0]} strokeWidth={2} dot={false} isAnimationActive={false} />
                  <Line type="stepAfter" dataKey="managed_workers" name="Managed processes" stroke={S[1]} strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
                  <Line type="stepAfter" dataKey="busy_workers" name="Busy workers" stroke={S[2]} strokeWidth={2} dot={false} isAnimationActive={false} />
                </ComposedChart>
              </ChartBox>
              <div className="text-[11px] text-ink-muted">Queue depth (eligible tasks waiting)</div>
              <ChartBox height={120}>
                <ComposedChart data={samples.data} syncId="scaling" margin={{ left: -12, right: 8, top: 4 }}>
                  <CartesianGrid {...gridProps} />
                  <XAxis dataKey="ts" tickFormatter={timeTick} {...axisProps} minTickGap={40} />
                  <YAxis {...axisProps} allowDecimals={false} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} />
                  <Area type="monotone" dataKey="queue_depth" name="Queue depth" stroke={S[3]} fill={S[3]} fillOpacity={0.15} strokeWidth={2} isAnimationActive={false} />
                </ComposedChart>
              </ChartBox>
            </div>
          ) : <Empty title="Collecting samples…" />}
        </Card>
      </div>

      <Card className="mt-4" title="Scaling policy" subtitle={`Last changed ${relTime(cfg.updated_at)} by ${cfg.updated_by}; the database enforces the same bounds`}
        actions={<button className="btn-primary" disabled={!changed.length || !!busy} onClick={save}><Save className="h-4 w-4" /> Save {changed.length ? `(${changed.length})` : ""}</button>}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {FIELDS.map((f) => (
            <label key={f.key} className="space-y-1 text-xs text-ink-muted">
              <span className="flex justify-between"><span>{f.label}</span>{Number(draft[f.key]) !== Number(cfg[f.key]) && <span className="text-warn">changed</span>}</span>
              <input className="input" type="number" step={f.step} value={String(draft[f.key] ?? "")}
                onChange={(e) => setDraft((d) => ({ ...d, [f.key]: e.target.value === "" ? undefined : Number(e.target.value) }))} />
              <span className="text-[11px] text-ink-faint">{f.hint}</span>
            </label>
          ))}
        </div>
      </Card>

      <Card className="mt-4" title="Scaling decisions" subtitle="Every action and its reason (persisted)" bodyClass="p-0">
        {!decisions.data?.length ? <Empty title="No decisions yet" /> : (
          <div className="max-h-[420px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-navy-850"><tr className="border-b border-navy-700">{["Time", "Action", "Workers", "Mode", "Reason", "Outcome"].map((h) => <th key={h} className="table-head px-3 py-2">{h}</th>)}</tr></thead>
              <tbody>
                {decisions.data.map((d) => (
                  <tr key={d.id} className="border-b border-navy-800 align-top">
                    <td className="mono px-3 py-2 text-xs text-ink-muted">{fmtTime(d.ts)}</td>
                    <td className="px-3 py-2"><Badge className={ACTION_STYLE[d.action] ?? ACTION_STYLE.hold}>{d.action}</Badge></td>
                    <td className="px-3 py-2 tabular-nums">{d.from_workers} → {d.to_workers}</td>
                    <td className="px-3 py-2 text-xs text-ink-muted">{d.mode}</td>
                    <td className="px-3 py-2 text-xs text-ink">{d.reason}</td>
                    <td className="px-3 py-2 text-xs text-ink-muted">{d.outcome}{d.error ? `: ${d.error}` : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
