import type { ConnectionState, Health, RunTrace, ServerMessage, TaskSummary, WorkersResponse } from "./types";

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

/** Approve or deny a paused run (owner only). */
export async function decideApproval(id: string, approve: boolean): Promise<void> {
  const response = await fetch(url(`/api/approvals/${encodeURIComponent(id)}`), {
    ...creds,
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approve }),
  });
  if (!response.ok) throw new Error(await readError(response));
}

export async function fetchRuns(): Promise<TaskSummary[]> {
  const response = await fetch(url("/api/runs"), creds);
  if (!response.ok) throw new Error(await readError(response));
  return ((await response.json()) as { runs: TaskSummary[] }).runs;
}

export async function fetchRunTrace(id: string): Promise<RunTrace> {
  const response = await fetch(url(`/api/runs/${encodeURIComponent(id)}/trace`), creds);
  if (!response.ok) throw new Error(await readError(response));
  return (await response.json()) as RunTrace;
}

export const MAX_RECONNECTS = 5;

export type ConsoleSocket = {
  /** Returns false when the socket is not open, so the caller can say so. */
  send: (goal: string) => boolean;
  retry: () => void;
  close: () => void;
};

/**
 * One socket for the whole signed-in session. After an unexpected drop it
 * reconnects with exponential backoff (1s, 2s, 4s, 8s, 15s) and gives up
 * after MAX_RECONNECTS tries; `retry()` starts over. An error before
 * `ready` means the session is not valid, so it does not retry that.
 */
export function connectConsole(handlers: {
  onMessage: (message: ServerMessage) => void;
  onState: (state: ConnectionState, attempt: number) => void;
}): ConsoleSocket {
  let socket: WebSocket | null = null;
  let attempt = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let stopped = false;

  const open = () => {
    clearTimeout(timer);
    let ready = false;
    let rejected = false;
    handlers.onState(attempt ? "reconnecting" : "connecting", attempt);
    const current = new WebSocket(wsUrl());
    socket = current;
    current.onmessage = (ev) => {
      let message: ServerMessage;
      try {
        message = JSON.parse(String(ev.data)) as ServerMessage;
      } catch {
        return;
      }
      if (message.type === "ready") {
        ready = true;
        attempt = 0;
        handlers.onState("open", 0);
      } else if (message.type === "error" && !ready) {
        rejected = true;
      }
      handlers.onMessage(message);
    };
    current.onclose = () => {
      if (socket !== current || stopped) return;
      socket = null;
      if (rejected || attempt >= MAX_RECONNECTS) {
        handlers.onState("offline", attempt);
        return;
      }
      attempt += 1;
      handlers.onState("reconnecting", attempt);
      timer = setTimeout(open, Math.min(1000 * 2 ** (attempt - 1), 15000));
    };
  };

  open();
  return {
    send(goal) {
      if (!socket || socket.readyState !== WebSocket.OPEN) return false;
      socket.send(JSON.stringify({ type: "run", goal }));
      return true;
    },
    retry() {
      attempt = 0;
      socket?.close();
      socket = null;
      open();
    },
    close() {
      stopped = true;
      clearTimeout(timer);
      socket?.close();
      socket = null;
    },
  };
}
