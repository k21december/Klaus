import type { Health, ServerEvent, TaskSummary, WorkersResponse } from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/$/, "");

function url(path: string): string {
  return `${API_BASE}${path}`;
}

export function wsUrl(): string {
  if (API_BASE) {
    const parsed = new URL(API_BASE);
    parsed.protocol = parsed.protocol === "https:" ? "wss:" : "ws:";
    parsed.pathname = "/api/ws";
    parsed.search = "";
    return parsed.toString();
  }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}/api/ws`;
}

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (typeof body.detail === "string" && body.detail) return body.detail;
  } catch {
    /* non-JSON error page */
  }
  return `Request failed (${response.status}).`;
}

const creds: RequestInit = { credentials: "include" };

export async function fetchHealth(): Promise<Health> {
  const response = await fetch(url("/api/health"));
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as Health;
}

export type Account = { email: string; is_owner: boolean };

export async function fetchMe(): Promise<Account | null> {
  const response = await fetch(url("/api/me"), creds);
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as Account;
}

export async function login(email: string, password: string): Promise<Account> {
  const response = await fetch(url("/api/auth/login"), {
    ...creds,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as Account;
}

export async function signup(email: string, password: string): Promise<Account> {
  const response = await fetch(url("/api/auth/signup"), {
    ...creds,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as Account;
}

export async function logout(): Promise<void> {
  await fetch(url("/api/auth/logout"), { ...creds, method: "POST" });
}

export async function fetchWorkers(): Promise<WorkersResponse> {
  const response = await fetch(url("/api/workers"), creds);
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as WorkersResponse;
}

export async function fetchTasks(): Promise<TaskSummary[]> {
  const response = await fetch(url("/api/tasks"), creds);
  if (!response.ok) throw new Error(await readError(response));
  const body = (await response.json()) as { tasks: TaskSummary[] };
  return body.tasks;
}

export type TaskDone = {
  id: string;
  status: string;
  result: string;
  error: string | null;
  latency_ms: number | null;
};

export function runGoal(
  goal: string,
  handlers: {
    onEvent: (event: ServerEvent) => void;
    onDone: (task: TaskDone) => void;
    onError: (message: string) => void;
  },
): () => void {
  const socket = new WebSocket(wsUrl());
  let settled = false;
  const fail = (message: string) => {
    if (settled) return;
    settled = true;
    handlers.onError(message);
    socket.close();
  };
  socket.onmessage = (ev) => {
    let message: {
      type?: string;
      event?: ServerEvent;
      task?: TaskDone;
      message?: string;
    };
    try {
      message = JSON.parse(String(ev.data)) as typeof message;
    } catch {
      fail("Klaus sent an unreadable message.");
      return;
    }
    if (message.type === "ready") {
      socket.send(JSON.stringify({ type: "run", goal }));
      return;
    }
    if (message.type === "event" && message.event) {
      handlers.onEvent(message.event);
      return;
    }
    if (message.type === "done" && message.task) {
      settled = true;
      handlers.onDone(message.task);
      socket.close();
      return;
    }
    if (message.type === "error") {
      fail(message.message || "Request failed.");
    }
  };
  socket.onerror = () => fail("Could not connect to Klaus.");
  socket.onclose = () => {
    if (!settled) fail("Connection closed before the task finished.");
  };
  return () => {
    settled = true;
    socket.close();
  };
}
