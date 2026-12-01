// Shapes returned by the API (see docs/API_CONTRACTS.md).
export type TaskStatus = "PENDING" | "ASSIGNED" | "RUNNING" | "COMPLETED" | "RETRY_WAIT" | "FAILED";
export type WorkerStatus = "ACTIVE" | "SUSPECT" | "DRAINING" | "DEAD" | "STOPPED";

export interface Task {
  id: string; seq: number; type: string; namespace: string; status: TaskStatus; priority: number;
  payload: Record<string, unknown>; attempt_count: number; max_attempts: number; timeout_seconds: number;
  assigned_worker_id: string | null; assigned_worker_name: string | null; result: Record<string, unknown> | null;
  last_error: { type: string; message: string; attempt: number } | null; idempotency_key: string | null;
  batch_id: string | null; created_at: string; first_assigned_at: string | null; started_at: string | null;
  completed_at: string | null; failed_at: string | null; available_at: string; lease_expires_at: string | null;
  queue_wait_ms: number | null; execution_ms: number | null; latency_ms: number | null;
}

export interface Attempt {
  id: string; attempt_no: number; worker_id: string; worker_name: string; status: string;
  assigned_at: string; started_at: string | null; finished_at: string | null; last_renewed_at: string | null;
  progress: number | null; progress_message: string | null; duration_ms: number | null;
  error_type: string | null; error_message: string | null;
}

export interface Transition {
  id: number; from_status: TaskStatus | null; to_status: TaskStatus; attempt_no: number;
  worker_name: string | null; reason: string | null; at: string;
}

export interface SystemEvent {
  id: number; ts: string; severity: "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL"; component: string;
  event_type: string; message: string; task_id: string | null; worker_id: string | null;
  namespace: string | null; details: Record<string, unknown>;
}

export interface TaskDetail extends Task { attempts: Attempt[]; transitions: Transition[]; events: SystemEvent[]; }

export interface CurrentTask {
  task_id: string; type: string; status: TaskStatus; attempt_count: number; started_at: string | null;
  progress: number | null; progress_message: string | null;
}

export interface Worker {
  id: string; name: string; host: string; pid: number | null; agent_id: string | null; capacity: number;
  status: WorkerStatus; health: string; registered_at: string; last_heartbeat_at: string; heartbeat_age_s: number;
  active_tasks: number; utilization: number; tasks_completed: number; tasks_failed: number;
  current_tasks: CurrentTask[]; managed: boolean; process_state: string | null; stopped_at: string | null;
  stop_reason: string | null;
}

export interface Metrics {
  submitted: number; pending: number; assigned: number; running: number; retry_wait: number; completed: number;
  failed: number; retried: number; retries: number; completed_1m: number; completed_5m: number;
  avg_execution_ms: number | null; avg_queue_wait_ms: number | null; avg_execution_ms_5m: number | null;
  avg_queue_wait_ms_5m: number | null; p50_latency_ms: number | null; p95_latency_ms: number | null;
  throughput_per_s_1m: number; throughput_per_min_5m: number; queue_depth: number;
  workers: { live: number; busy: number; idle: number; total_slots: number; busy_slots: number; utilization: number };
  worker_states: Record<string, number>;
}

export interface ScalingConfig {
  mode: "auto" | "manual"; min_workers: number; max_workers: number; manual_target: number; worker_capacity: number;
  scale_up_backlog_per_worker: number; scale_up_utilization: number; scale_down_utilization: number;
  scale_down_backlog: number; scale_up_sustain_seconds: number; scale_down_sustain_seconds: number;
  cooldown_seconds: number; interval_seconds: number; scale_step: number; graceful_timeout_seconds: number;
  updated_at: string; updated_by: string;
}

export interface AgentInfo {
  url: string; ok: boolean; agent_id: string | null; backend: string | null; max_workers: number;
  error: string | null; workers: { name: string; state: string; handle: string; capacity: number; uptime_s: number }[];
}

export interface Scaling {
  config: ScalingConfig;
  state: {
    desired_workers: number; actual_workers: number; managed_workers: number; leader_id: string | null;
    heartbeat_at: string | null; heartbeat_age_s: number | null; pressure_since: string | null;
    idle_since: string | null; last_scale_at: string | null; last_decision: string | null;
    last_metrics: Record<string, number>;
  };
  agents: AgentInfo[];
}

export interface Decision {
  id: number; ts: string; mode: string; action: string; from_workers: number; to_workers: number;
  reason: string; metrics: Record<string, number>; outcome: string; error: string | null;
}

export interface Sample {
  id: number; ts: string; queue_depth: number; retry_wait: number; running: number; assigned: number;
  completed_total: number; failed_total: number; live_workers: number; busy_workers: number; idle_workers: number;
  total_slots: number; busy_slots: number; utilization: number; desired_workers: number; managed_workers: number;
  throughput_per_s: number | null;
}

export interface TaskType {
  type: string; title: string; kind: "cpu" | "io"; description: string; example: Record<string, unknown>;
  schema: { properties?: Record<string, { type?: string; default?: unknown; minimum?: number; maximum?: number; description?: string }> };
}

export interface HealthComponent { ok: boolean; [key: string]: unknown; }
export interface Health {
  status: "healthy" | "degraded" | "down"; checked_at: string;
  components: {
    api: HealthComponent; database: HealthComponent; broker: HealthComponent; autoscaler: HealthComponent;
    agents: (HealthComponent & { url: string; agent_id: string | null; backend: string | null; managed: number })[];
    workers: HealthComponent & { live: number; ACTIVE: number; SUSPECT: number; DRAINING: number; DEAD: number };
  };
}

export interface TopologyNode {
  id: string; kind: "client" | "api" | "broker" | "database" | "autoscaler" | "agent" | "worker"; label: string;
  ok: boolean; status?: WorkerStatus; detail: Record<string, any>;
}
export interface Topology { status: string; nodes: TopologyNode[]; edges: { from: string; to: string; label: string; active?: boolean }[]; }

export interface DemoScenario {
  key: string; title: string; description: string; duration_hint_s: number;
  last_run: { id: string; status: string; started_at: string; finished_at: string | null; error: string | null } | null;
}
export interface DemoRun {
  id: string; scenario: string; status: "running" | "passed" | "failed"; started_at: string; finished_at: string | null;
  steps: { t: number; at: string; level: string; message: string; data: Record<string, unknown> }[];
  summary: Record<string, unknown>; error: string | null;
}
