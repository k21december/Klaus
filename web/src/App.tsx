import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  connectConsole,
  decideApproval,
  fetchHealth,
  fetchMe,
  fetchTasks,
  fetchWorkers,
  login,
  logout,
  MAX_RECONNECTS,
  signup,
  type ConsoleSocket,
} from "./api";
import { applyEvent } from "./events";
import { RunList, RunViewer } from "./RunViewer";
import type {
  ApprovalRequest,
  ConnectionState,
  Health,
  Integrations,
  ServerMessage,
  TaskSummary,
  Turn,
  WorkerInfo,
} from "./types";

const MAX_GOAL_CHARS = 2000; // same cap as the server (klaus/web/app.py)

const EXAMPLES = [
  "What time is it?",
  "What is 17 * 23?",
  "List project templates",
  "Remember that the demo passphrase is cedar-lantern and then tell me what you remember",
];

function newTurn(goal: string): Turn {
  return {
    id: `local-${Date.now()}`,
    goal,
    steps: [],
    answer: "",
    status: "running",
    latencyMs: null,
  };
}

export function Mark({ size = 18 }: { size?: number }) {
  return (
    <svg className="mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="8" fill="currentColor" />
      <path
        fill="#09090b"
        d="M9.2 7.2h3.4v6.2l5.4-6.2h4.4l-6.7 7.5 7.2 8.3h-4.6l-5.7-6.8v6.8H9.2V7.2z"
      />
    </svg>
  );
}

export function App() {
  const [authed, setAuthed] = useState(false);
  const [email, setEmail] = useState("");
  const [health, setHealth] = useState<Health | null>(null);
  const [healthError, setHealthError] = useState("");
  const [workers, setWorkers] = useState<WorkerInfo[]>([]);
  const [integrations, setIntegrations] = useState<Integrations | null>(null);
  const [plannerDetail, setPlannerDetail] = useState("");
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [running, setRunning] = useState(false);
  const [banner, setBanner] = useState("");
  const [panel, setPanel] = useState<"workers" | "history" | "runs">("workers");
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [connection, setConnection] = useState<{ state: ConnectionState; attempt: number }>({
    state: "connecting",
    attempt: 0,
  });
  const socketRef = useRef<ConsoleSocket | null>(null);
  const activeRef = useRef<string | null>(null);

  const refresh = useCallback(async () => {
    const [workerBody, taskBody] = await Promise.all([fetchWorkers(), fetchTasks()]);
    setWorkers(workerBody.workers);
    setIntegrations(workerBody.integrations);
    setPlannerDetail(workerBody.planner.detail ?? workerBody.planner.name);
    setTasks(taskBody);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchHealth()
      .then((next) => {
        if (!cancelled) setHealth(next);
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setHealthError(error instanceof Error ? error.message : "Klaus is unreachable.");
        }
      });
    fetchMe()
      .then((me) => {
        if (cancelled || !me) return;
        setEmail(me.email);
        setAuthed(true);
        return refresh();
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [refresh]);

  const updateTurn = useCallback((id: string, change: (turn: Turn) => Turn) => {
    setTurns((current) => current.map((item) => (item.id === id ? change(item) : item)));
  }, []);

  useEffect(() => {
    if (!authed) return;
    const socket = connectConsole({
      onMessage: (message: ServerMessage) => {
        const active = activeRef.current;
        if (message.type === "ready") return;
        if (!active) {
          if (message.type === "error") setBanner(message.message);
          return;
        }
        updateTurn(active, (turn) => applyEvent(turn, message));
        if (message.type === "final" || message.type === "error") {
          activeRef.current = null;
          setRunning(false);
          void refresh().catch(() => setBanner("Task finished, but the sidebar failed to refresh."));
        }
      },
      onState: (state, attempt) => {
        setConnection({ state, attempt });
        const active = activeRef.current;
        if (state !== "open" && active) {
          // The server cancels a task whose socket goes away, so this turn is over.
          activeRef.current = null;
          setRunning(false);
          updateTurn(active, (turn) =>
            applyEvent(turn, {
              type: "error",
              message: "Connection lost before the task finished. Klaus cancelled it on the server.",
            }),
          );
        }
      },
    });
    socketRef.current = socket;
    return () => {
      socket.close();
      socketRef.current = null;
    };
  }, [authed, refresh, updateTurn]);

  const plannerName = useMemo(() => {
    return plannerDetail || health?.planner?.detail || health?.planner?.name || "planner";
  }, [health, plannerDetail]);

  async function onLogin(address: string, password: string, mode: "login" | "signup") {
    const account = mode === "signup" ? await signup(address, password) : await login(address, password);
    setEmail(account.email);
    setAuthed(true);
    await refresh();
  }

  async function signOut() {
    socketRef.current?.close();
    activeRef.current = null;
    setRunning(false);
    await logout();
    setAuthed(false);
    setEmail("");
    setTurns([]);
  }

  const connected = connection.state === "open";

  function send(goal: string) {
    const text = goal.trim();
    if (!text || running) return;
    if (text.length > MAX_GOAL_CHARS) {
      setBanner(`That goal is ${text.length} characters. The limit is ${MAX_GOAL_CHARS}.`);
      return;
    }
    const turn = newTurn(text);
    if (!socketRef.current?.send(text)) {
      setBanner("Not connected to Klaus. Wait for the connection or press Retry.");
      return;
    }
    setBanner("");
    setDraft("");
    activeRef.current = turn.id;
    setTurns((current) => [...current, turn]);
    setRunning(true);
  }

  if (!authed) {
    return <Gate health={health} healthError={healthError} onSubmit={onLogin} />;
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <Mark />
          <div>
            <p className="wordmark">Klaus</p>
            <p className="tagline">Agent console</p>
          </div>
        </div>
        <p className="planner" title={plannerName}>
          {plannerName}
        </p>
        <ConnectionBadge
          state={connection.state}
          attempt={connection.attempt}
          onRetry={() => socketRef.current?.retry()}
        />
        <span className="whoami">{email}</span>
        <button className="ghost" type="button" onClick={() => void signOut()}>
          Sign out
        </button>
      </header>

      <div className="shell">
        <aside className="rail">
          <div className="rail-tabs" role="tablist" aria-label="Sidebar">
            <button
              type="button"
              role="tab"
              aria-selected={panel === "workers"}
              className={panel === "workers" ? "tab active" : "tab"}
              onClick={() => setPanel("workers")}
            >
              Workers
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={panel === "history"}
              className={panel === "history" ? "tab active" : "tab"}
              onClick={() => setPanel("history")}
            >
              History
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={panel === "runs"}
              className={panel === "runs" ? "tab active" : "tab"}
              onClick={() => setPanel("runs")}
            >
              Runs
            </button>
          </div>
          {panel === "workers" ? (
            <WorkerList workers={workers} integrations={integrations} />
          ) : panel === "history" ? (
            <HistoryList tasks={tasks} onPick={setDraft} />
          ) : (
            <RunList refreshKey={tasks} selected={openRun} onPick={setOpenRun} />
          )}
        </aside>

        <main className="stage">
          {banner ? <p className="banner">{banner}</p> : null}
          {openRun ? <RunViewer id={openRun} onClose={() => setOpenRun(null)} /> : null}
          <div className="console" hidden={openRun !== null}>
          <Transcript turns={turns} onExample={send} disabled={running || !connected} />
          <form
            className="composer"
            onSubmit={(event) => {
              event.preventDefault();
              send(draft);
            }}
          >
            <label className="sr" htmlFor="goal">
              Task
            </label>
            <textarea
              id="goal"
              rows={1}
              placeholder="Ask Klaus to do something"
              value={draft}
              maxLength={MAX_GOAL_CHARS}
              aria-describedby="composer-hint"
              disabled={running}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  send(draft);
                }
              }}
            />
            <button
              className="send"
              type="submit"
              aria-label={running ? "Klaus is working on the current task" : "Send task"}
              disabled={running || !connected || !draft.trim()}
            >
              {running ? "Working" : "Send"}
            </button>
          </form>
          <p className="hint" id="composer-hint">
            Enter to send · Shift+Enter for a new line · {draft.length}/{MAX_GOAL_CHARS}
          </p>
          </div>
        </main>
      </div>
    </div>
  );
}

const CONNECTION_LABEL: Record<ConnectionState, string> = {
  connecting: "Connecting",
  open: "Connected",
  reconnecting: "Reconnecting",
  offline: "Offline",
};

function ConnectionBadge({
  state,
  attempt,
  onRetry,
}: {
  state: ConnectionState;
  attempt: number;
  onRetry: () => void;
}) {
  const label =
    state === "reconnecting" ? `Reconnecting ${attempt}/${MAX_RECONNECTS}` : CONNECTION_LABEL[state];
  return (
    <span className={`conn ${state}`} role="status" aria-live="polite">
      <span className="dot" aria-hidden="true" />
      {label}
      {state === "offline" ? (
        <button className="textlink" type="button" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </span>
  );
}

function Gate({
  health,
  healthError,
  onSubmit,
}: {
  health: Health | null;
  healthError: string;
  onSubmit: (email: string, password: string, mode: "login" | "signup") => Promise<void>;
}) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const closed = health !== null && !health.auth_configured;
  const canSignup = Boolean(health?.public_signups);

  return (
    <div className="gate">
      <section className="pitch">
        <div className="brand">
          <Mark size={22} />
          <p className="wordmark">Klaus</p>
        </div>
        <h1>
          Plans the work.
          <br />
          Then does it.
        </h1>
        <p className="lede">
          A personal agent with a tool registry, a planner, and a console that shows every step.
          Discord stays available for the same goals.
        </p>
        <ul className="points">
          <li>Natural-language goals become worker actions</li>
          <li>Outlook, Notion, and the browser when you are signed in as the owner</li>
          <li>Demo planner runs with no API key</li>
        </ul>
      </section>
      <section className="gate-panel">
        <form
          className="login"
          onSubmit={(event) => {
            event.preventDefault();
            setBusy(true);
            setError("");
            onSubmit(email.trim(), password, mode)
              .catch((reason: unknown) => {
                setError(reason instanceof Error ? reason.message : "Sign-in failed.");
              })
              .finally(() => setBusy(false));
          }}
        >
          <h2>{mode === "signup" ? "Create account" : "Sign in"}</h2>
          <p className="meta">
            {health
              ? `v${health.version} · ${health.planner?.name ?? health.status}`
              : healthError || "Connecting…"}
          </p>
          {closed ? (
            <p className="banner">
              No owner account yet. Set KLAUS_OWNER_EMAIL and KLAUS_OWNER_PASSWORD, then restart.
            </p>
          ) : null}
          <label htmlFor="email">Email</label>
          <input
            id="email"
            type="email"
            autoComplete="username"
            value={email}
            disabled={closed || busy}
            onChange={(event) => setEmail(event.target.value)}
          />
          <label htmlFor="password">Password</label>
          <input
            id="password"
            type="password"
            autoComplete={mode === "signup" ? "new-password" : "current-password"}
            value={password}
            disabled={closed || busy}
            onChange={(event) => setPassword(event.target.value)}
          />
          {mode === "signup" ? <p className="hint">At least 12 characters.</p> : null}
          {error ? <p className="banner">{error}</p> : null}
          <button className="send" type="submit" disabled={closed || busy || !email.trim() || password.length < (mode === "signup" ? 12 : 8)}>
            {busy ? "Checking" : mode === "signup" ? "Create account" : "Enter console"}
          </button>
          {canSignup ? (
            <button
              className="textlink"
              type="button"
              onClick={() => setMode(mode === "login" ? "signup" : "login")}
            >
              {mode === "login" ? "Create an account" : "Have an account? Sign in"}
            </button>
          ) : (
            <p className="fine">Private deployment. Signups are closed.</p>
          )}
        </form>
      </section>
    </div>
  );
}

function WorkerList({
  workers,
  integrations,
}: {
  workers: WorkerInfo[];
  integrations: Integrations | null;
}) {
  return (
    <div className="rail-body">
      {integrations ? (
        <ul className="flags">
          <Flag label="OpenAI" on={integrations.openai_configured} />
          <Flag label="Discord" on={integrations.discord_configured} />
          <Flag label="Notion" on={integrations.notion_configured} />
          <Flag label="Phone" on={integrations.ntfy_configured} />
        </ul>
      ) : null}
      {workers.map((worker) => (
        <details key={worker.name} className="worker" open={worker.name === "utility"}>
          <summary>
            <span className={`dot ${worker.status}`} />
            <span className="worker-name">{worker.name}</span>
            <span className="worker-status">{worker.status}</span>
          </summary>
          <p className="detail">{worker.detail}</p>
          <ul className="actions">
            {Object.entries(worker.actions).map(([action, description]) => (
              <li key={action}>
                <code>{action}</code>
                <span>{description}</span>
              </li>
            ))}
          </ul>
        </details>
      ))}
    </div>
  );
}

function Flag({ label, on }: { label: string; on: boolean }) {
  return (
    <li className={on ? "flag on" : "flag"}>
      {label}
      <span>{on ? "on" : "off"}</span>
    </li>
  );
}

function HistoryList({
  tasks,
  onPick,
}: {
  tasks: TaskSummary[];
  onPick: (goal: string) => void;
}) {
  if (!tasks.length) {
    return <p className="empty-rail">No tasks yet. The first one you send lands here.</p>;
  }
  return (
    <ul className="history">
      {tasks.map((task) => (
        <li key={task.id}>
          <button type="button" onClick={() => onPick(task.goal)}>
            <span className={`dot ${task.status === "success" ? "ok" : "degraded"}`} />
            <span className="history-goal">{task.goal}</span>
            <span className="history-meta">
              {task.latency_ms != null ? `${task.latency_ms} ms` : task.status}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function ApprovalPrompt({ request }: { request: ApprovalRequest }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const decide = (approve: boolean) => {
    setBusy(true);
    decideApproval(request.id, approve).catch((err: Error) => {
      setError(err.message);
      setBusy(false);
    });
  };
  return (
    <div className="approval" role="alertdialog" aria-label="Approval needed">
      <p>
        <strong>Approval needed</strong> ({request.reason}):{" "}
        <code>
          {request.worker}.{request.action}
        </code>
      </p>
      {Object.keys(request.args).length ? <pre>{JSON.stringify(request.args)}</pre> : null}
      <div className="approval-actions">
        <button type="button" disabled={busy} onClick={() => decide(true)}>
          Approve
        </button>
        <button type="button" className="ghost" disabled={busy} onClick={() => decide(false)}>
          Deny
        </button>
      </div>
      {error ? <p className="form-error">{error}</p> : null}
    </div>
  );
}

function Transcript({
  turns,
  onExample,
  disabled,
}: {
  turns: Turn[];
  onExample: (goal: string) => void;
  disabled: boolean;
}) {
  const endRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns]);

  if (!turns.length) {
    return (
      <section className="empty">
        <p className="eyebrow">Ready</p>
        <h2>What should Klaus take care of?</h2>
        <p>
          The planner picks a registered worker, runs it, and streams each tool call into a card.
          Without an OpenAI key, try one of these.
        </p>
        <div className="examples">
          {EXAMPLES.map((example) => (
            <button key={example} type="button" disabled={disabled} onClick={() => onExample(example)}>
              {example}
            </button>
          ))}
        </div>
      </section>
    );
  }

  return (
    <section className="transcript" aria-live="polite">
      {turns.map((turn) => (
        <article key={turn.id} className="turn">
          <div className="bubble user">
            <span className="who">You</span>
            <p>{turn.goal}</p>
          </div>
          {turn.steps.length ? (
            <ol className="steps">
              {turn.steps.map((step, index) => (
                <li key={`${step.worker}-${step.action}-${index}`} className={step.status}>
                  <div className="step-head">
                    <span className={`dot ${step.status}`} />
                    <code>
                      {step.worker}.{step.action}
                    </code>
                    <span className="step-status">
                      {step.status}
                      {step.durationMs != null ? ` · ${step.durationMs} ms` : ""}
                    </span>
                  </div>
                  {step.reason ? <p className="reason">{step.reason}</p> : null}
                  {step.args ? <p className="kwargs">{step.args}</p> : null}
                  {step.output ? <pre>{step.output}</pre> : null}
                </li>
              ))}
            </ol>
          ) : turn.status === "running" ? (
            <p className="thinking">
              <span className="dot running" /> Planning
            </p>
          ) : null}
          {turn.approval ? <ApprovalPrompt request={turn.approval} /> : null}
          {turn.answer ? (
            <div className={`bubble agent ${turn.status}`} role={turn.status === "error" ? "alert" : undefined}>
              <span className="who">{turn.status === "error" ? "Klaus · error" : "Klaus"}</span>
              <pre>{turn.answer}</pre>
              {turn.latencyMs != null ? <p className="latency">{turn.latencyMs} ms</p> : null}
            </div>
          ) : null}
        </article>
      ))}
      <div ref={endRef} />
    </section>
  );
}
