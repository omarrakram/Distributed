import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { CheckCircle2, Loader2, Play, RotateCcw, Server, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { DemoRun, DemoScenario } from "../api/types";
import { useAdminAction } from "../components/common";
import { Badge, Card, Empty, ErrorState, JsonBlock, Loading, Modal, PageHeader } from "../components/ui";
import { relTime } from "../lib/format";

const STORY = [
  ["Submit", "Send a batch of tasks"], ["Distribute", "Tasks run on ≥3 workers"], ["Fail", "Kill a busy worker"],
  ["Recover", "Unfinished task retried"], ["Verify", "Inspect results + metrics"],
];

function RunStatus({ status }: { status: string }) {
  if (status === "passed") return <Badge className="text-ok border-ok/40 bg-ok-dim"><CheckCircle2 className="h-3 w-3" /> PASSED</Badge>;
  if (status === "failed") return <Badge className="text-bad border-bad/40 bg-bad-dim"><XCircle className="h-3 w-3" /> FAILED</Badge>;
  return <Badge className="text-cyan border-cyan/40 bg-cyan-dim"><Loader2 className="h-3 w-3 animate-spin" /> RUNNING</Badge>;
}

function RunView({ runId }: { runId: string }) {
  const q = useQuery({
    queryKey: ["demo-run", runId], queryFn: () => api<DemoRun>(`/demo/runs/${runId}`),
    refetchInterval: (query) => (query.state.data?.status === "running" || !query.state.data ? 1000 : false),
  });
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Block body on purpose: scrollIntoView may return a Promise, which must not become the effect cleanup.
    end.current?.scrollIntoView({ block: "nearest" });
  }, [q.data?.steps.length]);
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorState error={q.error} />;
  const run = q.data!;
  return (
    <div className="space-y-3" data-testid="demo-run">
      <div className="flex items-center justify-between"><span className="text-sm text-ink-muted">Scenario {run.scenario}</span><RunStatus status={run.status} /></div>
      <ol className="max-h-[360px] space-y-1.5 overflow-y-auto rounded-lg border border-navy-700 bg-navy-950/60 p-3">
        {run.steps.map((s, i) => (
          <li key={i} className={clsx("flex gap-3 text-sm", s.level === "WARNING" && "text-warn", s.level === "ERROR" && "text-bad")}>
            <span className="mono w-14 shrink-0 text-right text-[11px] text-ink-faint">{s.t.toFixed(1)}s</span>
            <span className="min-w-0">{s.message}</span>
          </li>
        ))}
        {run.status === "running" && <li className="flex items-center gap-2 text-xs text-ink-faint"><Loader2 className="h-3 w-3 animate-spin" /> waiting for the system…</li>}
        <div ref={end} />
      </ol>
      {run.error && <div className="text-sm text-bad">{run.error}</div>}
      {run.status !== "running" && Object.keys(run.summary).length > 0 && (<><div className="label">Measured summary</div><JsonBlock value={run.summary} /></>)}
    </div>
  );
}

export function DemoPage() {
  const q = useQuery({ queryKey: ["demo-scenarios"], queryFn: () => api<{ demo_mode: boolean; running: string | null; scenarios: DemoScenario[] }>("/demo/scenarios"), refetchInterval: 2000 });
  const { run, busy } = useAdminAction();
  const [activeRun, setActiveRun] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);

  const start = async (key: string) => {
    const r = await run(`scenario-${key}`, () => api<{ run_id: string }>(`/demo/scenarios/${key}/run`, { method: "POST", admin: true }), () => `Scenario ${key} started`);
    if (r) setActiveRun(r.run_id);
  };
  const restart = (service: string) => run(`restart-${service}`, () => api(`/system/services/${service}/restart`, { method: "POST", admin: true }), () => `Restarting ${service}…`);

  return (
    <div>
      <PageHeader eyebrow="08 / Demonstration" title="Demonstration scenarios"
        description="Self-verifying scenarios that drive the real system — real worker processes, real crashes — and check the outcome from database records."
        actions={
          <>
            <button className="btn-ghost" onClick={() => restart("broker")} disabled={!!busy} title="Restart the broker container (persistence demo)"><Server className="h-4 w-4" /> Restart broker</button>
            <button className="btn-ghost" onClick={() => restart("api")} disabled={!!busy} title="Restart the API container; the dashboard reconnects"><Server className="h-4 w-4" /> Restart API</button>
            <button className="btn-danger" onClick={() => setConfirmReset(true)} disabled={!!busy}><RotateCcw className="h-4 w-4" /> Reset demo data</button>
          </>
        } />
      <Card title="Live demo storyline" subtitle="Proposal slide 18 — run B to show steps 2–5 end to end">
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          {STORY.map(([title, text], i) => (
            <div key={title} className={clsx("rounded-lg border p-3", i === 2 ? "border-bad/50 bg-bad/5" : "border-navy-700 bg-navy-900/60")}>
              <div className={clsx("grid h-7 w-7 place-items-center rounded-full text-xs font-bold text-navy-950", i === 2 ? "bg-bad" : "bg-cyan")}>{i + 1}</div>
              <div className="mt-2 text-sm font-semibold">{title}</div>
              <div className="text-xs text-ink-muted">{text}</div>
            </div>
          ))}
        </div>
      </Card>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={q.refetch} /> : (
        <div className="mt-4 grid gap-4 xl:grid-cols-[1fr_480px]">
          <div className="grid gap-3 md:grid-cols-2">
            {!q.data!.demo_mode && <div className="md:col-span-2"><Empty title="Demo mode is disabled on the server" hint="Set DTQ_DEMO_MODE=true to enable fault injection and scenarios." /></div>}
            {q.data!.scenarios.map((s) => (
              <div key={s.key} className="panel flex flex-col p-4" data-testid={`scenario-${s.key}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-3">
                    <div className="grid h-9 w-9 place-items-center rounded-lg border border-cyan/40 bg-cyan-dim font-bold text-cyan">{s.key}</div>
                    <div className="font-semibold">{s.title}</div>
                  </div>
                  {s.last_run && <RunStatus status={s.last_run.status} />}
                </div>
                <p className="mt-2 flex-1 text-sm text-ink-muted">{s.description}</p>
                <div className="mt-3 flex items-center justify-between text-xs text-ink-faint">
                  <span>~{s.duration_hint_s}s{s.last_run ? ` · last run ${relTime(s.last_run.started_at)}` : ""}</span>
                  <div className="flex gap-2">
                    {s.last_run && <button className="btn-ghost px-2 py-1 text-xs" onClick={() => setActiveRun(s.last_run!.id)}>View</button>}
                    <button className="btn-primary px-3 py-1 text-xs" disabled={!!busy || !!q.data!.running || !q.data!.demo_mode} onClick={() => start(s.key)}>
                      <Play className="h-3 w-3" /> Run
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
          <Card title="Scenario run" subtitle={q.data!.running ? `Scenario ${q.data!.running} in progress` : "Select or start a scenario"}>
            {activeRun ? <RunView runId={activeRun} /> : <Empty title="No scenario selected" hint="Unlock admin controls, then press Run on any scenario." />}
          </Card>
        </div>
      )}
      <Modal open={confirmReset} onClose={() => setConfirmReset(false)} title="Reset demonstration data?">
        <p className="text-sm text-ink-muted">Deletes only tasks in the <span className="mono text-ink">demo</span> namespace (with their attempts and events) and the scenario run history. Other tasks are untouched.</p>
        <div className="mt-4 flex justify-end gap-2">
          <button className="btn-ghost" onClick={() => setConfirmReset(false)}>Cancel</button>
          <button className="btn-danger" onClick={async () => { setConfirmReset(false); await run("reset", () => api<{ tasks_deleted: number }>("/demo/reset", { method: "POST", admin: true }), (r) => `Removed ${r.tasks_deleted} demo task(s)`); setActiveRun(null); }}>Reset</button>
        </div>
      </Modal>
    </div>
  );
}
