export type PlannerInfo = {
  name: string;
  model?: string;
  detail?: string;
};

export type WorkerInfo = {
  name: string;
  status: string;
  detail: string;
  actions: Record<string, string>;
};

export type Integrations = {
  planner_mode: string;
  openai_configured: boolean;
  discord_configured: boolean;
  notion_configured: boolean;
  ntfy_configured: boolean;
  public_signups: boolean;
  owner_configured: boolean;
};

export type WorkersResponse = {
  planner: PlannerInfo;
  integrations: Integrations;
  workers: WorkerInfo[];
};

export type TaskSummary = {
  id: string;
  goal: string;
  status: string;
  result: string;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  latency_ms: number | null;
  tokens_in?: number;
  tokens_out?: number;
  cost_usd?: number;
  trace_id?: string | null;
};

/** One step of a run replayed from its trace (klaus/core/tracing.py replay()). */
export type ReplayStep =
  | { kind: "plan"; t: number; round: number; steps: { worker: string; action: string }[] }
  | { kind: "reflect"; t: number; observed: string; next: string }
  | {
      kind: "llm"; t: number; purpose: string; model: string; tokens_in: number;
      tokens_out: number; cost_usd: number; duration_ms: number; error: string;
    }
  | {
      kind: "tool"; t: number; worker: string; action: string; args: Record<string, unknown>;
      status: string; result: string; error: string; retries: number; duration_ms: number;
      queue_wait_s: number | null;
    }
  | { kind: "final"; t: number; answer: string; successes: number; total: number; latency_ms: number }
  | { kind: "error"; t: number; message: string };

export type RunTrace = {
  run: TaskSummary;
  trace_id: string;
  replay: {
    goal: string;
    steps: ReplayStep[];
    totals: {
      llm_calls: number; tokens_in: number; tokens_out: number; cost_usd: number;
      tool_calls: number; duration_ms: number;
    };
  };
};

export type StepStatus = "pending" | "running" | "success" | "error" | "unavailable";

export type StepView = {
  worker: string;
  action: string;
  reason: string;
  args: string;
  status: StepStatus;
  output: string;
  durationMs: number | null;
};

export type Turn = {
  id: string;
  goal: string;
  steps: StepView[];
  answer: string;
  status: "running" | "done" | "error";
  latencyMs: number | null;
  approval?: ApprovalRequest | null;
};

export type ApprovalRequest = {
  id: string;
  worker: string;
  action: string;
  reason: string;
  args: Record<string, string>;
};

// Mirrors the WebSocket contract in klaus/core/events.py. Change both together.
export type PlannedStep = {
  worker: string;
  action: string;
  reason: string;
  args: Record<string, string>;
  depends_on?: number[];
};

export type ServerMessage =
  | { type: "ready"; planner: PlannerInfo }
  | { type: "task"; task_id: string; goal: string }
  | { type: "planner"; name: string; model?: string; detail?: string }
  | { type: "plan"; round: number; steps: PlannedStep[] }
  | { type: "reflect"; step: "reflect"; round: number; observed: string; next: string; source: "model" | "loop" }
  | ({ type: "tool_call"; n: number } & PlannedStep)
  | {
      type: "tool_result";
      n: number;
      worker: string;
      action: string;
      status: "success" | "error" | "unavailable";
      result?: string;
      error?: string;
      duration_ms?: number;
    }
  | {
      type: "final";
      task_id: string;
      status: "success";
      result: string;
      successes: number;
      total: number;
      latency_ms: number;
    }
  | ({ type: "approval_required"; step_reason: string } & ApprovalRequest)
  | { type: "approval"; id: string; approved: boolean; by: string }
  | { type: "error"; message: string; task_id?: string };

export type ConnectionState = "connecting" | "open" | "reconnecting" | "offline";

export type Health = {
  status: string;
  version: string;
  auth_configured: boolean;
  public_signups: boolean;
  detail: string;
  planner: PlannerInfo | null;
};
