import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, LineChart, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from "recharts";
import { api } from "../api/client";
import { axisProps, C, ChartBox, gridProps, legendProps, S, timeTick, tooltipProps } from "../components/charts";
import { Card, Empty, ErrorState, Loading, PageHeader, ProgressBar, Stat } from "../components/ui";
import { fmtMs, fmtNum, fmtPct } from "../lib/format";

interface AnalyticsData {
  window_minutes: number;
  per_minute: { bucket: string; submitted: number; completed: number; failed: number; avg_latency_ms: number | null; p95_latency_ms: number | null; avg_queue_wait_ms: number | null; avg_execution_ms: number | null }[];
  per_type: { type: string; total: number; completed: number; failed: number; retried: number; avg_execution_ms: number | null; p50_execution_ms: number | null; p95_execution_ms: number | null; avg_queue_wait_ms: number | null }[];
  attempt_outcomes: { status: string; error_type: string; n: number }[];
  attempts_histogram: { attempts: number; tasks: number }[];
  recovery: { task_id: string; error_type: string; detection_ms: number; recovery_ms: number; failed_worker: string; next_worker: string; detected_at: string }[];
  workers: { id: string; name: string; status: string; capacity: number; attempts: number; succeeded: number; busy_seconds: number; alive_seconds: number; utilization: number }[];
  totals: { completed: number; failed: number; retried: number; retries: number; completion_rate: number | null };
  benchmarks: { experiment: string; label: string; trial: number; config: Record<string, any>; metrics: Record<string, any> }[];
}

const WINDOWS = [[15, "15 min"], [60, "1 hour"], [360, "6 hours"], [1440, "24 hours"]] as const;

function ScalabilityResults({ runs }: { runs: AnalyticsData["benchmarks"] }) {
  const a = runs.filter((r) => r.experiment === "A");
  if (!a.length) return <Empty title="No scalability runs recorded yet" hint="Run benchmarks/run_experiments.py (Experiment A); its results are recorded here." />;
  type Entry = { workers: number; workload: string; throughput: number[]; speedup: number[]; efficiency: number[] };
  const byKey = new Map<string, Entry>();
  for (const r of a) {
    const key = `${r.config.workload}-${r.config.workers}`;
    const e: Entry = byKey.get(key) ?? { workers: r.config.workers, workload: r.config.workload, throughput: [], speedup: [], efficiency: [] };
    e.throughput.push(r.metrics.throughput_per_s);
    if (r.metrics.speedup != null) e.speedup.push(r.metrics.speedup);
    if (r.metrics.efficiency != null) e.efficiency.push(r.metrics.efficiency);
    byKey.set(key, e);
  }
  const mean = (xs: number[]) => (xs.length ? xs.reduce((s, x) => s + x, 0) / xs.length : null);
  const workloads = [...new Set([...byKey.values()].map((v) => v.workload))];
  const counts = [...new Set([...byKey.values()].map((v) => v.workers))].sort((x, y) => x - y);
  const rows = counts.map((n) => {
    const row: Record<string, number | null> = { workers: n, ideal: n };
    for (const w of workloads) {
      const e = byKey.get(`${w}-${n}`);
      row[`${w}_throughput`] = e ? mean(e.throughput) : null;
      row[`${w}_speedup`] = e ? mean(e.speedup) : null;
    }
    return row;
  });
  const colors = S;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <div>
        <div className="mb-2 text-xs text-ink-muted">Throughput (tasks/s, mean of trials)</div>
        <ChartBox height={240}>
          <BarChart data={rows} margin={{ left: -12 }}>
            <CartesianGrid {...gridProps} /><XAxis dataKey="workers" {...axisProps} label={{ value: "workers", fill: C.text, fontSize: 11, position: "insideBottomRight", offset: -2 }} /><YAxis {...axisProps} />
            <Tooltip {...tooltipProps} /><Legend {...legendProps} />
            {workloads.map((w, i) => <Bar key={w} dataKey={`${w}_throughput`} name={w} fill={colors[i % colors.length]} radius={[4, 4, 0, 0]} isAnimationActive={false} />)}
          </BarChart>
        </ChartBox>
      </div>
      <div>
        <div className="mb-2 text-xs text-ink-muted">Speedup T1/TN vs ideal linear speedup</div>
        <ChartBox height={240}>
          <LineChart data={rows} margin={{ left: -12 }}>
            <CartesianGrid {...gridProps} /><XAxis dataKey="workers" {...axisProps} /><YAxis {...axisProps} />
            <Tooltip {...tooltipProps} /><Legend {...legendProps} />
            <Line dataKey="ideal" name="ideal" stroke={C.axis} strokeDasharray="5 5" dot={false} isAnimationActive={false} />
            {workloads.map((w, i) => <Line key={w} dataKey={`${w}_speedup`} name={w} stroke={colors[i % colors.length]} strokeWidth={2} isAnimationActive={false} />)}
          </LineChart>
        </ChartBox>
      </div>
    </div>
  );
}

export function AnalyticsPage() {
  const [minutes, setMinutes] = useState(60);
  const [namespace, setNamespace] = useState("");
  const q = useQuery({ queryKey: ["analytics", minutes, namespace], queryFn: () => api<AnalyticsData>("/analytics", { query: { minutes, namespace } }), refetchInterval: 10000 });
  const d = q.data;
  const outcomes = d?.attempt_outcomes.map((o) => ({ name: o.error_type === "-" ? o.status : `${o.status} · ${o.error_type}`, n: o.n })) ?? [];

  return (
    <div>
      <PageHeader eyebrow="06 / Analytics" title="Performance analytics" description="Computed from task timestamps, attempt records and autoscaler samples — nothing is synthesised."
        actions={
          <div className="flex gap-2">
            <select className="input w-auto" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} aria-label="Time window">
              {WINDOWS.map(([m, l]) => <option key={m} value={m}>Last {l}</option>)}
            </select>
            <select className="input w-auto" value={namespace} onChange={(e) => setNamespace(e.target.value)} aria-label="Namespace">
              <option value="">all namespaces</option>{["default", "demo", "bench"].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </div>
        } />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : d && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Completed" value={fmtNum(d.totals.completed)} tone="ok" />
            <Stat label="Failed" value={fmtNum(d.totals.failed)} tone={d.totals.failed ? "bad" : "default"} />
            <Stat label="Completion rate" value={fmtPct(d.totals.completion_rate)} tone="cyan" hint="completed / finished" />
            <Stat label="Retried tasks" value={fmtNum(d.totals.retried)} tone="warn" hint={`${d.totals.retries} extra attempts`} />
            <Stat label="Recoveries" value={fmtNum(d.recovery.length)} tone="violet" hint="lost / timed-out attempts re-run" />
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-2">
            <Card title="Throughput per minute" subtitle="Completed vs submitted vs failed">
              <ChartBox height={240}>
                <BarChart data={d.per_minute} margin={{ left: -12 }}>
                  <CartesianGrid {...gridProps} /><XAxis dataKey="bucket" tickFormatter={timeTick} {...axisProps} minTickGap={30} /><YAxis {...axisProps} allowDecimals={false} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} /><Legend {...legendProps} />
                  <Bar dataKey="submitted" name="Submitted" fill={S[3]} isAnimationActive={false} />
                  <Bar dataKey="completed" name="Completed" fill={C.ok} isAnimationActive={false} />
                  <Bar dataKey="failed" name="Failed" fill={C.bad} isAnimationActive={false} />
                </BarChart>
              </ChartBox>
            </Card>
            <Card title="Latency and queue waiting time" subtitle="Per minute of completion (ms)">
              <ChartBox height={240}>
                <ComposedChart data={d.per_minute} margin={{ left: 0 }}>
                  <CartesianGrid {...gridProps} /><XAxis dataKey="bucket" tickFormatter={timeTick} {...axisProps} minTickGap={30} /><YAxis {...axisProps} />
                  <Tooltip {...tooltipProps} labelFormatter={(v) => timeTick(String(v))} formatter={(v: number) => fmtMs(v)} /><Legend {...legendProps} />
                  <Line dataKey="avg_latency_ms" name="Avg latency" stroke={S[0]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                  <Line dataKey="p95_latency_ms" name="p95 latency" stroke={S[1]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                  <Line dataKey="avg_queue_wait_ms" name="Avg queue wait" stroke={S[2]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                  <Line dataKey="avg_execution_ms" name="Avg execution" stroke={S[3]} strokeWidth={2} dot={{ r: 2 }} isAnimationActive={false} />
                </ComposedChart>
              </ChartBox>
            </Card>
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <Card title="Execution time by task type" className="xl:col-span-2" bodyClass="p-0">
              {!d.per_type.length ? <Empty title="No tasks in this window" /> : (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead><tr className="border-b border-navy-700">{["Type", "Total", "Completed", "Failed", "Retried", "Avg exec", "p50", "p95", "Avg wait"].map((h) => <th key={h} className="table-head px-3 py-2">{h}</th>)}</tr></thead>
                    <tbody>{d.per_type.map((t) => (
                      <tr key={t.type} className="border-b border-navy-800">
                        <td className="mono px-3 py-2">{t.type}</td><td className="whitespace-nowrap px-3 py-2">{t.total}</td><td className="px-3 py-2 text-ok">{t.completed}</td>
                        <td className="px-3 py-2 text-bad">{t.failed}</td><td className="px-3 py-2 text-warn">{t.retried}</td>
                        <td className="whitespace-nowrap px-3 py-2">{fmtMs(t.avg_execution_ms)}</td><td className="whitespace-nowrap px-3 py-2">{fmtMs(t.p50_execution_ms)}</td>
                        <td className="whitespace-nowrap px-3 py-2">{fmtMs(t.p95_execution_ms)}</td><td className="whitespace-nowrap px-3 py-2">{fmtMs(t.avg_queue_wait_ms)}</td>
                      </tr>))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
            <Card title="Worker utilization" subtitle="Busy time / (alive time × slots) in the window">
              {!d.workers.length ? <Empty title="No worker activity" /> : (
                <div className="max-h-[280px] space-y-2 overflow-y-auto">
                  {d.workers.map((w) => (
                    <div key={w.id} className="text-xs">
                      <div className="flex justify-between text-ink-muted"><span className="text-ink">{w.name} <span className="text-ink-faint">({w.status.toLowerCase()})</span></span><span>{fmtPct(w.utilization)} · {w.succeeded} ok</span></div>
                      <div className="mt-1"><ProgressBar value={w.utilization} tone={w.utilization > 0.9 ? "warn" : "cyan"} /></div>
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <Card title="Attempt outcomes" subtitle="Retry and failure statistics">
              {!outcomes.length ? <Empty title="No attempts" /> : (
                <ChartBox height={Math.max(160, outcomes.length * 30)}>
                  <BarChart data={outcomes} layout="vertical" margin={{ left: 40, right: 16 }}>
                    <CartesianGrid {...gridProps} horizontal={false} vertical /><XAxis type="number" {...axisProps} allowDecimals={false} /><YAxis type="category" dataKey="name" {...axisProps} width={150} />
                    <Tooltip {...tooltipProps} /><Bar dataKey="n" name="attempts" fill={S[1]} radius={[0, 4, 4, 0]} isAnimationActive={false} />
                  </BarChart>
                </ChartBox>
              )}
            </Card>
            <Card title="Attempts per finished task">
              {!d.attempts_histogram.length ? <Empty title="No finished tasks" /> : (
                <ChartBox height={200}>
                  <BarChart data={d.attempts_histogram} margin={{ left: -12 }}>
                    <CartesianGrid {...gridProps} /><XAxis dataKey="attempts" {...axisProps} /><YAxis {...axisProps} allowDecimals={false} />
                    <Tooltip {...tooltipProps} /><Bar dataKey="tasks" fill={S[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ChartBox>
              )}
            </Card>
            <Card title="Recovery delay" subtitle="Failure detection vs task resumed (ms, from last sign of life)">
              {!d.recovery.length ? <Empty title="No recoveries in this window" hint="Kill or freeze a busy worker to generate one." /> : (
                <ChartBox height={200}>
                  <ScatterChart margin={{ left: 0 }}>
                    <CartesianGrid {...gridProps} /><XAxis dataKey="detection_ms" name="detection" unit=" ms" {...axisProps} /><YAxis dataKey="recovery_ms" name="resumed" unit=" ms" {...axisProps} />
                    <ZAxis range={[60, 60]} /><Tooltip {...tooltipProps} formatter={(v: number) => fmtMs(v)} />
                    <Scatter data={d.recovery} fill={S[2]} isAnimationActive={false} />
                  </ScatterChart>
                </ChartBox>
              )}
            </Card>
          </div>
          <Card className="mt-4" title="Scalability experiment results" subtitle="Recorded by the benchmark runner (Experiment A, fixed worker counts, autoscaling disabled)">
            <ScalabilityResults runs={d.benchmarks} />
          </Card>
        </>
      )}
    </div>
  );
}
