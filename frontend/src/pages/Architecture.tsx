import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import type { Topology, TopologyNode } from "../api/types";
import { axisProps, C, ChartBox, gridProps, legendProps, S, tooltipProps } from "../components/charts";
import { Card, Empty, ErrorState, JsonBlock, KeyValue, Loading, PageHeader, ProgressBar } from "../components/ui";
import { fmtNum } from "../lib/format";

const W = 1100;
const NODE_W = 170;
const NODE_H = 64;

const KIND_ACCENT: Record<string, string> = {
  client: C.sky, api: C.cyan, broker: C.warn, database: C.violet, autoscaler: C.ok, agent: C.ok, worker: C.ok,
};

function workerColor(n: TopologyNode): string {
  const colors: Record<string, string> = { ACTIVE: C.ok, SUSPECT: C.warn, DRAINING: C.violet, DEAD: C.bad };
  return colors[n.status ?? "ACTIVE"] ?? C.axis;
}

interface Placed extends TopologyNode { x: number; y: number; w: number; h: number }

function layout(nodes: TopologyNode[]): { placed: Placed[]; height: number } {
  const fixed: Record<string, [number, number]> = {
    client: [20, 190], api: [240, 190], broker: [470, 190], database: [355, 380], autoscaler: [470, 30],
  };
  const workers = nodes.filter((n) => n.kind === "worker");
  const agents = nodes.filter((n) => n.kind === "agent");
  const height = Math.max(470, 40 + workers.length * 64);
  const placed: Placed[] = [];
  for (const n of nodes) {
    if (n.kind in fixed) placed.push({ ...n, x: fixed[n.kind][0], y: fixed[n.kind][1], w: NODE_W, h: NODE_H });
  }
  agents.forEach((n, i) => placed.push({ ...n, x: 700, y: 30 + i * 80, w: 150, h: NODE_H }));
  workers.forEach((n, i) => placed.push({ ...n, x: 900, y: 20 + i * 64, w: 180, h: 54 }));
  return { placed, height };
}

function edgePath(a: Placed, b: Placed): string {
  const ax = a.x + a.w / 2, ay = a.y + a.h / 2, bx = b.x + b.w / 2, by = b.y + b.h / 2;
  // anchor on facing sides
  const [sx, sy] = bx > a.x + a.w ? [a.x + a.w, ay] : bx < a.x ? [a.x, ay] : by > ay ? [ax, a.y + a.h] : [ax, a.y];
  const [tx, ty] = ax < b.x ? [b.x, by] : ax > b.x + b.w ? [b.x + b.w, by] : ay < by ? [bx, b.y] : [bx, b.y + b.h];
  const mx = (sx + tx) / 2;
  return `M ${sx} ${sy} C ${mx} ${sy}, ${mx} ${ty}, ${tx} ${ty}`;
}

function Diagram({ topo, selected, onSelect }: { topo: Topology; selected: string | null; onSelect: (id: string) => void }) {
  const { placed, height } = useMemo(() => layout(topo.nodes), [topo.nodes]);
  const byId = Object.fromEntries(placed.map((p) => [p.id, p]));
  return (
    <svg viewBox={`0 0 ${W} ${height}`} className="h-auto w-full" role="img" aria-label="Live system topology">
      {topo.edges.map((e, i) => {
        const a = byId[e.from], b = byId[e.to];
        if (!a || !b) return null;
        const active = e.active || (e.from === "client" && e.to === "api");
        return (
          <g key={i}>
            <path d={edgePath(a, b)} fill="none" stroke={active ? C.cyan : "#22405f"} strokeWidth={active ? 2 : 1.5}
              strokeDasharray={active ? "6 6" : "4 6"} className={active ? "animate-dash" : undefined} opacity={active ? 0.9 : 0.7}>
              <title>{e.label}</title>
            </path>
          </g>
        );
      })}
      {placed.map((n) => {
        const color = n.kind === "worker" ? workerColor(n) : n.ok ? KIND_ACCENT[n.kind] : C.bad;
        const sub = n.kind === "worker"
          ? `${n.detail.active_tasks}/${n.detail.capacity} slots · ${n.status}`
          : n.kind === "broker" ? `queue ${n.detail.queue?.pending ?? 0} · in-flight ${n.detail.queue?.in_flight ?? 0}`
          : n.kind === "autoscaler" ? `${n.detail.mode ?? "?"} · desired ${n.detail.desired_workers ?? "?"}`
          : n.kind === "database" ? (n.ok ? `${n.detail.latency_ms ?? "?"} ms` : "unreachable")
          : n.kind === "agent" ? `${n.detail.backend ?? ""} · ${n.detail.managed ?? 0} managed`
          : n.kind === "client" ? `${n.detail.websocket_clients ?? 0} live dashboards` : n.ok ? "online" : "offline";
        const busy = n.kind === "worker" && n.detail.active_tasks > 0;
        return (
          <g key={n.id} transform={`translate(${n.x},${n.y})`} className="cursor-pointer" onClick={() => onSelect(n.id)} data-testid={`node-${n.kind}`}>
            <rect width={n.w} height={n.h} rx={10} fill="#0b1c2e" stroke={selected === n.id ? "#e7f0fb" : color} strokeWidth={selected === n.id ? 2 : 1.4} />
            {busy && <rect x={0} y={n.h - 4} width={(n.w * n.detail.active_tasks) / n.detail.capacity} height={4} rx={2} fill={C.cyan} opacity={0.85} />}
            <circle cx={16} cy={20} r={5} fill={color}>
              {(n.kind !== "worker" || busy) && <animate attributeName="opacity" values="1;0.35;1" dur="1.8s" repeatCount="indefinite" />}
            </circle>
            <text x={28} y={24} fill="#e7f0fb" fontSize={13} fontWeight={700}>{n.label.length > 19 ? n.label.slice(0, 18) + "…" : n.label}</text>
            <text x={14} y={44} fill="#93a9c2" fontSize={11}>{sub}</text>
          </g>
        );
      })}
    </svg>
  );
}

function NodeDetail({ node }: { node: TopologyNode | undefined }) {
  if (!node) return <Empty title="Select a node" hint="Click any component in the diagram to inspect its live state." />;
  if (node.kind === "worker") {
    const d = node.detail;
    return (
      <div className="space-y-4">
        <KeyValue items={[["Status", node.status], ["Host", d.host], ["Agent", d.agent_id ?? "unmanaged"], ["Heartbeat age", `${d.heartbeat_age_s}s`],
          ["Slots", `${d.active_tasks}/${d.capacity}`], ["Completed (5 min)", fmtNum(d.completed_5m ?? 0)]]} />
        <div className="space-y-2">
          <div className="label">Current tasks</div>
          {d.current_tasks?.length ? d.current_tasks.map((t: any) => (
            <div key={t.task_id} className="rounded-lg border border-navy-700 p-2 text-xs">
              <div className="flex justify-between"><span className="mono text-ink">{t.type}</span><span className="text-ink-muted">attempt {t.attempt_count} · {t.status}</span></div>
              <div className="mt-1.5"><ProgressBar value={t.progress ?? 0} /></div>
              {t.progress_message && <div className="mt-1 text-ink-faint">{t.progress_message}</div>}
            </div>
          )) : <div className="text-sm text-ink-muted">Idle</div>}
        </div>
      </div>
    );
  }
  return <JsonBlock value={node.detail} maxHeight="26rem" />;
}

export function ArchitecturePage() {
  const [selected, setSelected] = useState<string | null>("broker");
  const q = useQuery({ queryKey: ["topology"], queryFn: () => api<Topology>("/system/topology"), refetchInterval: 2000 });
  const topo = q.data;
  const workers = topo?.nodes.filter((n) => n.kind === "worker") ?? [];
  const broker = topo?.nodes.find((n) => n.kind === "broker");
  const dist = workers.map((w) => ({ name: w.label, active: w.detail.active_tasks, completed: w.detail.completed_5m ?? 0 }));

  return (
    <div>
      <PageHeader eyebrow="02 / Architecture" title="Live architecture"
        description="Every box is a separate process. Colours reflect real health checks; animated links are workers currently executing tasks through the broker protocol." />
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : topo && (
        <>
          <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
            <Card title="Topology" subtitle="Client → API → PostgreSQL ← Broker ↔ Workers; Autoscaler → Agent → worker processes" bodyClass="p-2">
              <Diagram topo={topo} selected={selected} onSelect={setSelected} />
              <div className="flex flex-wrap gap-4 px-3 pb-2 text-[11px] text-ink-muted">
                {[["Healthy", C.ok], ["Suspect", C.warn], ["Draining", C.violet], ["Failed / dead", C.bad]].map(([l, c]) => (
                  <span key={l} className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: c }} />{l}</span>
                ))}
                <span className="flex items-center gap-1.5"><span className="h-0.5 w-5 bg-cyan" />active task traffic</span>
              </div>
            </Card>
            <Card title={topo.nodes.find((n) => n.id === selected)?.label ?? "Details"} subtitle="Live node state">
              <NodeDetail node={topo.nodes.find((n) => n.id === selected)} />
            </Card>
          </div>
          <div className="mt-4 grid gap-4 xl:grid-cols-3">
            <Card title="Live task distribution" subtitle="Active slots and completions (last 5 min) per worker" className="xl:col-span-2">
              {dist.length ? (
                <ChartBox height={240}>
                  <BarChart data={dist} margin={{ left: -16, right: 8 }}>
                    <CartesianGrid {...gridProps} />
                    <XAxis dataKey="name" {...axisProps} />
                    <YAxis {...axisProps} allowDecimals={false} />
                    <Tooltip {...tooltipProps} />
                    <Legend {...legendProps} />
                    <Bar dataKey="active" name="Running now" fill={S[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                    <Bar dataKey="completed" name="Completed (5 min)" fill={S[1]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  </BarChart>
                </ChartBox>
              ) : <Empty title="No workers registered" />}
            </Card>
            <Card title="Broker internals" subtitle="Dispatcher, recovery and fencing counters">
              {broker ? (
                <KeyValue items={[
                  ["Pending / retry", `${broker.detail.queue?.pending ?? 0} / ${broker.detail.queue?.retry_wait ?? 0}`],
                  ["In flight", broker.detail.queue?.in_flight ?? 0],
                  ["Waiting claims", broker.detail.waiting_workers ?? "—"],
                  ["Assignments", fmtNum(broker.detail.dispatcher?.assignments)],
                  ["Dispatch cycles", fmtNum(broker.detail.dispatcher?.cycles)],
                  ["Redeliveries", fmtNum(broker.detail.dispatcher?.redeliveries)],
                  ["Recovered tasks", fmtNum(broker.detail.recovery?.recovered)],
                  ["Dead workers seen", fmtNum(broker.detail.recovery?.dead)],
                  ["Stale msgs rejected", fmtNum(broker.detail.rejections?.stale)],
                  ["Duplicate acks", fmtNum(broker.detail.rejections?.duplicate_acks)],
                  ["Recovery leader", broker.detail.recovery_leader ? "this instance" : "no"],
                ]} />
              ) : <Empty title="Broker unreachable" />}
              <p className={clsx("mt-3 text-[11px] text-ink-faint")}>Counters are per broker process and reset when it restarts; task state itself lives in PostgreSQL.</p>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
