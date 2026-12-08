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
};

export type StepView = {
  worker: string;
  action: string;
  reason: string;
  kwargs: string;
  status: "pending" | "running" | "success" | "error" | "unavailable";
  output: string;
};

export type Turn = {
  id: string;
  goal: string;
  steps: StepView[];
  answer: string;
  status: "running" | "done" | "error";
  latencyMs: number | null;
};

export type ServerEvent = {
  type: string;
  [key: string]: unknown;
};

export type Health = {
  status: string;
  version: string;
  auth_configured: boolean;
  public_signups: boolean;
  detail: string;
  planner: PlannerInfo | null;
};
