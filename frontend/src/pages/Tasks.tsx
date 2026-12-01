import { useQuery, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ChevronLeft, ChevronRight, Play, RefreshCw, Search } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { Task, TaskDetail, TaskStatus, TaskType } from "../api/types";
import { EventList } from "../components/common";
import { Badge, Card, Drawer, Empty, ErrorState, JsonBlock, KeyValue, Loading, PageHeader, StatusBadge, TASK_STATUS_STYLE, useToast } from "../components/ui";
import { fmtDateTime, fmtMs, fmtTime, shortId } from "../lib/format";

const STATUSES: TaskStatus[] = ["PENDING", "ASSIGNED", "RUNNING", "RETRY_WAIT", "COMPLETED", "FAILED"];

const PRESETS: { label: string; type: string; payload: Record<string, unknown>; count: number; max_attempts?: number }[] = [
  { label: "12 × delay 3 s", type: "delay", payload: { seconds: 3 }, count: 12 },
  { label: "8 × primes (2M)", type: "prime_count", payload: { start: 0, end: 2000000 }, count: 8 },
  { label: "6 × matrix 150²", type: "matrix_multiply", payload: { size: 150, seed: 1 }, count: 6 },
  { label: "4 × image pipeline", type: "image_process", payload: { width: 512, height: 512, pattern: "rings", operations: ["grayscale", "blur", "edge_detect"] }, count: 4 },
  { label: "Transient failure ×2", type: "fail_transient", payload: { fail_times: 2, seconds: 1 }, count: 1, max_attempts: 4 },
  { label: "Permanent failure", type: "fail_permanent", payload: { message: "intentional permanent failure", retryable: true, seconds: 0.5 }, count: 1, max_attempts: 3 },
];

function SubmitPanel({ types }: { types: TaskType[] }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [type, setType] = useState(types[0]?.type ?? "delay");
  const [payloadText, setPayloadText] = useState(() => JSON.stringify(types[0]?.example ?? { seconds: 5 }, null, 2));
  const [count, setCount] = useState(1);
  const [maxAttempts, setMaxAttempts] = useState(3);
  const [timeout, setTimeoutS] = useState("");
  const [priority, setPriority] = useState(0);
  const [idemKey, setIdemKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const spec = types.find((t) => t.type === type);

  const chooseType = (t: string) => {
    setType(t);
    setPayloadText(JSON.stringify(types.find((x) => x.type === t)?.example ?? {}, null, 2));
  };

  const submit = async (payload: Record<string, unknown>, taskType: string, n: number, attempts: number) => {
    setBusy(true);
    setError(null);
    try {
      const base = { type: taskType, payload, max_attempts: attempts, priority, ...(timeout ? { timeout_seconds: Number(timeout) } : {}) };
      if (n > 1) {
        const r = await api<{ count: number; batch_id: string }>("/tasks/batch", { body: { template: base, count: n } });
        toast("ok", `Submitted batch of ${r.count} ${taskType} tasks (${shortId(r.batch_id)})`);
      } else {
        const r = await api<Task>("/tasks", { body: { ...base, ...(idemKey ? { idempotency_key: idemKey } : {}) } });
        toast("ok", `Task ${shortId(r.id)} accepted (${r.status})`);
      }
      await qc.invalidateQueries({ queryKey: ["tasks"] });
    } catch (err) {
      const msg = err instanceof ApiError && Array.isArray(err.details)
        ? `${err.message}: ${(err.details as { loc: string[]; msg: string }[]).map((d) => `${d.loc.slice(1).join(".")} ${d.msg}`).join("; ")}`
        : err instanceof Error ? err.message : String(err);
      setError(msg);
      toast("bad", msg);
    } finally {
      setBusy(false);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(payloadText || "{}");
    } catch {
      setError("Payload is not valid JSON");
      return;
    }
    void submit(payload, type, count, maxAttempts);
  };

  return (
    <Card title="Submit tasks" subtitle="Payloads are validated server-side against typed specifications with hard limits">
      <div className="mb-4 flex flex-wrap gap-2">
        {PRESETS.map((p) => (
          <button key={p.label} type="button" className="btn-ghost px-2.5 py-1 text-xs" disabled={busy}
            onClick={() => void submit(p.payload, p.type, p.count, p.max_attempts ?? 3)}>
            <Play className="h-3 w-3" /> {p.label}
          </button>
        ))}
      </div>
      <form onSubmit={onSubmit} className="grid gap-3 md:grid-cols-2">
        <label className="space-y-1 text-xs text-ink-muted">Task type
          <select className="input" value={type} onChange={(e) => chooseType(e.target.value)} aria-label="Task type">
            {types.map((t) => <option key={t.type} value={t.type}>{t.title} ({t.type})</option>)}
          </select>
        </label>
        <div className="grid grid-cols-3 gap-2">
          <label className="space-y-1 text-xs text-ink-muted">Count
            <input className="input" type="number" min={1} max={1000} value={count} onChange={(e) => setCount(Math.max(1, Number(e.target.value)))} aria-label="Count" />
          </label>
          <label className="space-y-1 text-xs text-ink-muted">Max attempts
            <input className="input" type="number" min={1} max={10} value={maxAttempts} onChange={(e) => setMaxAttempts(Number(e.target.value))} />
          </label>
          <label className="space-y-1 text-xs text-ink-muted">Priority
            <input className="input" type="number" min={-10} max={10} value={priority} onChange={(e) => setPriority(Number(e.target.value))} />
          </label>
        </div>
        <label className="space-y-1 text-xs text-ink-muted md:row-span-2">Payload (JSON)
          <textarea className="input mono h-40 resize-y text-xs" value={payloadText} onChange={(e) => setPayloadText(e.target.value)} spellCheck={false} aria-label="Payload" />
        </label>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1 text-xs text-ink-muted">Timeout (s)
              <input className="input" type="number" min={1} max={3600} placeholder="type default" value={timeout} onChange={(e) => setTimeoutS(e.target.value)} />
            </label>
            <label className="space-y-1 text-xs text-ink-muted">Idempotency key
              <input className="input" placeholder="optional" value={idemKey} onChange={(e) => setIdemKey(e.target.value)} disabled={count > 1} />
            </label>
          </div>
          {spec && (
            <div className="rounded-lg border border-navy-700 bg-navy-900/60 p-3 text-xs text-ink-muted">
              <Badge className={spec.kind === "cpu" ? "text-warn border-warn/40 bg-warn-dim" : "text-sky border-sky/40 bg-sky-dim"}>{spec.kind === "cpu" ? "CPU-bound" : "waiting-bound"}</Badge>
              <p className="mt-2">{spec.description}</p>
              <p className="mt-1 text-ink-faint">Fields: {Object.entries(spec.schema.properties ?? {}).map(([k, v]) => `${k}${v.maximum !== undefined ? ` ≤ ${v.maximum}` : ""}`).join(", ")}</p>
            </div>
          )}
        </div>
        {error && <div className="text-sm text-bad md:col-span-2">{error}</div>}
        <div className="md:col-span-2">
          <button type="submit" className="btn-primary" disabled={busy}>{busy ? "Submitting…" : count > 1 ? `Submit batch of ${count}` : "Submit task"}</button>
        </div>
      </form>
    </Card>
  );
}

function TaskDrawer({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["task", id], enabled: !!id, queryFn: () => api<TaskDetail>(`/tasks/${id}`),
    refetchInterval: (query) => (query.state.data && ["COMPLETED", "FAILED"].includes(query.state.data.status) ? false : 1000),
  });
  const t = q.data;
  return (
    <Drawer open={!!id} onClose={onClose} wide title={t ? <span className="flex items-center gap-3"><span className="mono">{t.type}</span><StatusBadge status={t.status} /><span className="mono text-xs text-ink-faint">{t.id}</span></span> : "Task"}>
      {q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} /> : t && (
        <>
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Summary">
              <KeyValue items={[
                ["Attempts", `${t.attempt_count} / ${t.max_attempts}`], ["Worker", t.assigned_worker_name ?? "—"],
                ["Namespace", t.namespace], ["Priority", t.priority], ["Timeout", `${t.timeout_seconds}s`],
                ["Idempotency key", t.idempotency_key ?? "—"], ["Created", fmtDateTime(t.created_at)],
                ["Queue wait", fmtMs(t.queue_wait_ms)], ["Execution", fmtMs(t.execution_ms)], ["End-to-end", fmtMs(t.latency_ms)],
              ]} />
            </Card>
            <Card title="Payload"><JsonBlock value={t.payload} maxHeight="14rem" /></Card>
          </div>
          {t.result && (
            <Card title="Committed result" subtitle="Written once by the attempt holding the current fencing token">
              {typeof t.result.thumbnail === "string" && <img src={t.result.thumbnail as string} alt="processed thumbnail" className="mb-3 rounded border border-navy-700" />}
              <JsonBlock value={{ ...t.result, thumbnail: t.result.thumbnail ? "(image shown above)" : undefined }} />
            </Card>
          )}
          {t.last_error && (
            <Card title={t.status === "FAILED" ? "Terminal error" : "Last error"}>
              <KeyValue items={[["Type", t.last_error.type], ["Attempt", t.last_error.attempt], ["Message", t.last_error.message]]} />
            </Card>
          )}
          <Card title="Attempt history" subtitle="Every assignment, including lost and timed-out attempts" bodyClass="p-0">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead><tr className="border-b border-navy-700">{["#", "Worker", "Outcome", "Assigned", "Started", "Finished", "Duration", "Error"].map((h) => <th key={h} className="table-head px-3 py-2">{h}</th>)}</tr></thead>
                <tbody>
                  {t.attempts.map((a) => (
                    <tr key={a.id} className="border-b border-navy-800 align-top">
                      <td className="px-3 py-2 font-semibold">{a.attempt_no}</td>
                      <td className="px-3 py-2">{a.worker_name}</td>
                      <td className="px-3 py-2"><Badge className={clsx(a.status === "SUCCEEDED" ? "text-ok border-ok/40 bg-ok-dim" : ["RUNNING", "ASSIGNED"].includes(a.status) ? "text-cyan border-cyan/40 bg-cyan-dim" : "text-bad border-bad/40 bg-bad-dim")}>{a.status}</Badge></td>
                      <td className="mono px-3 py-2 text-xs">{fmtTime(a.assigned_at)}</td>
                      <td className="mono px-3 py-2 text-xs">{fmtTime(a.started_at)}</td>
                      <td className="mono px-3 py-2 text-xs">{fmtTime(a.finished_at)}</td>
                      <td className="px-3 py-2 text-xs">{fmtMs(a.duration_ms)}</td>
                      <td className="px-3 py-2 text-xs text-ink-muted">{a.error_type ? `${a.error_type}: ${a.error_message ?? ""}` : a.status === "RUNNING" ? `${Math.round((a.progress ?? 0) * 100)}% ${a.progress_message ?? ""}` : ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
          <Card title="Lifecycle transitions" subtitle="Recorded by a database trigger; illegal transitions are rejected">
            <ol className="space-y-2">
              {t.transitions.map((tr) => (
                <li key={tr.id} className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="mono w-24 text-[11px] text-ink-faint">{fmtTime(tr.at)}</span>
                  {tr.from_status ? <StatusBadge status={tr.from_status} /> : <Badge className="text-ink-faint border-navy-600">NEW</Badge>}
                  <span className="text-ink-faint">→</span>
                  <StatusBadge status={tr.to_status} />
                  <span className="text-xs text-ink-muted">{tr.reason}{tr.worker_name ? ` · ${tr.worker_name}` : ""}</span>
                </li>
              ))}
            </ol>
          </Card>
          <Card title="Events" bodyClass="py-1"><EventList events={[...t.events].reverse()} /></Card>
        </>
      )}
    </Drawer>
  );
}

export function TasksPage() {
  const [params, setParams] = useSearchParams();
  const [statuses, setStatuses] = useState<TaskStatus[]>([]);
  const [type, setType] = useState("");
  const [namespace, setNamespace] = useState("");
  const [search, setSearch] = useState("");
  const [retried, setRetried] = useState(false);
  const [page, setPage] = useState(0);
  const pageSize = 25;
  const openId = params.get("task");

  const types = useQuery({ queryKey: ["task-types"], queryFn: () => api<TaskType[]>("/task-types") });
  const query = useMemo(() => ({ status: statuses, type, namespace, q: search, retried: retried || undefined, limit: pageSize, offset: page * pageSize }),
    [statuses, type, namespace, search, retried, page]);
  const tasks = useQuery({ queryKey: ["tasks", query], queryFn: () => api<{ items: Task[]; total: number }>("/tasks", { query }), refetchInterval: 2000 });
  useEffect(() => {
    setPage(0);
  }, [statuses, type, namespace, search, retried]);

  const toggleStatus = (s: TaskStatus) => setStatuses((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]));
  const total = tasks.data?.total ?? 0;

  return (
    <div>
      <PageHeader eyebrow="03 / Tasks" title="Task management" description="Submit individual tasks or batches, search and filter, and inspect results, attempt history and recovery events." />
      {types.data ? <SubmitPanel types={types.data} /> : types.error ? <ErrorState error={types.error} /> : <Loading />}

      <Card className="mt-4" title="Tasks" subtitle={`${total} matching task(s) · refreshes every 2 s`}
        actions={<button className="btn-ghost px-2 py-1" onClick={() => tasks.refetch()} aria-label="Refresh"><RefreshCw className="h-4 w-4" /></button>} bodyClass="p-0">
        <div className="flex flex-wrap items-center gap-2 border-b border-navy-700 p-3">
          {STATUSES.map((s) => (
            <button key={s} onClick={() => toggleStatus(s)} className={clsx("rounded-md border px-2 py-1 text-[11px] font-semibold", statuses.includes(s) ? TASK_STATUS_STYLE[s] : "border-navy-600 text-ink-faint hover:text-ink")}>
              {s.replace("_", " ")}
            </button>
          ))}
          <select className="input w-auto py-1 text-xs" value={type} onChange={(e) => setType(e.target.value)} aria-label="Filter by type">
            <option value="">all types</option>
            {types.data?.map((t) => <option key={t.type} value={t.type}>{t.type}</option>)}
          </select>
          <select className="input w-auto py-1 text-xs" value={namespace} onChange={(e) => setNamespace(e.target.value)} aria-label="Filter by namespace">
            <option value="">all namespaces</option>
            {["default", "demo", "bench"].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
          <label className="flex items-center gap-1.5 text-xs text-ink-muted"><input type="checkbox" checked={retried} onChange={(e) => setRetried(e.target.checked)} /> retried only</label>
          <div className="relative ml-auto">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-ink-faint" />
            <input className="input w-64 py-1.5 pl-8 text-xs" placeholder="task id prefix or idempotency key" value={search} onChange={(e) => setSearch(e.target.value.trim())} aria-label="Search tasks" />
          </div>
        </div>
        {tasks.isLoading ? <Loading /> : tasks.error ? <ErrorState error={tasks.error} onRetry={tasks.refetch} /> : !tasks.data?.items.length ? (
          <Empty title="No tasks match" hint="Submit a task above or clear the filters." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="tasks-table">
              <thead><tr className="border-b border-navy-700">{["Task", "Type", "Status", "Attempts", "Worker", "Created", "Queue wait", "Latency"].map((h) => <th key={h} className="table-head px-3 py-2">{h}</th>)}</tr></thead>
              <tbody>
                {tasks.data.items.map((t) => (
                  <tr key={t.id} className="cursor-pointer border-b border-navy-800 hover:bg-navy-800/60" onClick={() => setParams({ task: t.id })}>
                    <td className="mono px-3 py-2 text-xs text-cyan">{shortId(t.id)}</td>
                    <td className="px-3 py-2">{t.type}</td>
                    <td className="px-3 py-2"><StatusBadge status={t.status} /></td>
                    <td className={clsx("px-3 py-2 tabular-nums", t.attempt_count > 1 && "text-warn")}>{t.attempt_count}/{t.max_attempts}</td>
                    <td className="px-3 py-2 text-ink-muted">{t.assigned_worker_name ?? "—"}</td>
                    <td className="mono px-3 py-2 text-xs text-ink-muted">{fmtTime(t.created_at)}</td>
                    <td className="px-3 py-2 text-xs">{fmtMs(t.queue_wait_ms)}</td>
                    <td className="px-3 py-2 text-xs">{fmtMs(t.latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="flex items-center justify-end gap-2 p-3 text-xs text-ink-muted">
          <span>{total ? `${page * pageSize + 1}–${Math.min(total, (page + 1) * pageSize)} of ${total}` : "0"}</span>
          <button className="btn-ghost px-2 py-1" disabled={page === 0} onClick={() => setPage((p) => p - 1)} aria-label="Previous page"><ChevronLeft className="h-4 w-4" /></button>
          <button className="btn-ghost px-2 py-1" disabled={(page + 1) * pageSize >= total} onClick={() => setPage((p) => p + 1)} aria-label="Next page"><ChevronRight className="h-4 w-4" /></button>
        </div>
      </Card>
      <TaskDrawer id={openId} onClose={() => setParams({})} />
    </div>
  );
}
