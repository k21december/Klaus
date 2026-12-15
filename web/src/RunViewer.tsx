import { useEffect, useState } from "react";
import { fetchRunTrace, fetchRuns } from "./api";
import type { ReplayStep, RunTrace, TaskSummary } from "./types";

const usd = (value: number | undefined) => `$${(value ?? 0).toFixed(6)}`;

/** Rail list of recent runs (owner: every account's; others: their own). */
export function RunList({
  refreshKey,
  selected,
  onPick,
}: {
  refreshKey: unknown;
  selected: string | null;
  onPick: (id: string) => void;
}) {
  const [runs, setRuns] = useState<TaskSummary[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    fetchRuns()
      .then((rows) => {
        setRuns(rows);
        setError("");
      })
      .catch((err: Error) => setError(err.message));
  }, [refreshKey]);

  if (error) return <p className="empty-rail">{error}</p>;
  if (!runs) return <p className="empty-rail">Loading runs…</p>;
  if (!runs.length) return <p className="empty-rail">No runs yet. Send a task, then open it here.</p>;
  return (
    <ul className="history runs">
      {runs.map((run) => (
        <li key={run.id}>
          <button
            type="button"
            aria-current={run.id === selected ? "true" : undefined}
            data-run-id={run.id}
            onClick={() => onPick(run.id)}
          >
            <span className={`dot ${run.status === "success" ? "ok" : "degraded"}`} />
            <span className="history-goal">{run.goal}</span>
            <span className="history-meta">{usd(run.cost_usd)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Replays one run step by step from its trace: plans, LLM calls, tool calls, the answer. */
export function RunViewer({ id, onClose }: { id: string; onClose: () => void }) {
  const [trace, setTrace] = useState<RunTrace | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    setTrace(null);
    setError("");
    fetchRunTrace(id)
      .then(setTrace)
      .catch((err: Error) => setError(err.message));
  }, [id]);

  return (
    <section className="viewer" aria-label="Run viewer">
      <div className="viewer-head">
        <button className="ghost" type="button" onClick={onClose}>
          Back to console
        </button>
        <code className="viewer-id">{id}</code>
      </div>
      {error ? <p className="banner">{error}</p> : null}
      {!trace && !error ? <p className="thinking">Loading trace…</p> : null}
      {trace ? (
        <>
          <h2 className="viewer-goal">{trace.replay.goal || trace.run.goal}</h2>
          <p className="viewer-totals">
            {trace.replay.totals.llm_calls} LLM calls · {trace.replay.totals.tokens_in} in /{" "}
            {trace.replay.totals.tokens_out} out tokens · {usd(trace.replay.totals.cost_usd)} ·{" "}
            {trace.replay.totals.tool_calls} tool calls · {Math.round(trace.replay.totals.duration_ms)} ms
          </p>
          <ol className="replay">
            {trace.replay.steps.map((step, index) => (
              <li key={index} className={`replay-step ${step.kind}`} data-kind={step.kind}>
                <span className="replay-n">{index + 1}</span>
                <div className="replay-body">
                  <ReplayRow step={step} />
                </div>
              </li>
            ))}
          </ol>
        </>
      ) : null}
    </section>
  );
}

function ReplayRow({ step }: { step: ReplayStep }) {
  switch (step.kind) {
    case "plan":
      return (
        <>
          <p className="replay-title">Plan · round {step.round}</p>
          <p className="kwargs">
            {step.steps.map((s) => `${s.worker}.${s.action}`).join(", ") || "no steps: goal is done"}
          </p>
        </>
      );
    case "reflect":
      return (
        <>
          <p className="replay-title">Reflect</p>
          <p className="reason">Saw: {step.observed}</p>
          <p className="reason">Next: {step.next}</p>
        </>
      );
    case "llm":
      return (
        <>
          <p className="replay-title">
            LLM · {step.purpose} · <code>{step.model}</code>
          </p>
          <p className="kwargs">
            {step.tokens_in} in / {step.tokens_out} out · {usd(step.cost_usd)} ·{" "}
            {Math.round(step.duration_ms)} ms
          </p>
          {step.error ? <p className="banner">{step.error}</p> : null}
        </>
      );
    case "tool":
      return (
        <>
          <p className="replay-title">
            Tool · <code>{step.worker}.{step.action}</code> · {step.status}
          </p>
          <p className="kwargs">
            {Math.round(step.duration_ms)} ms
            {step.retries ? ` · ${step.retries} retries` : ""}
            {step.queue_wait_s != null ? ` · queue wait ${step.queue_wait_s.toFixed(3)} s` : ""}
          </p>
          <pre>{JSON.stringify(step.args, null, 1)}</pre>
          {step.result ? <pre>{step.result}</pre> : null}
          {step.error ? <p className="banner">{step.error}</p> : null}
        </>
      );
    case "final":
      return (
        <>
          <p className="replay-title">
            Answer · {step.successes}/{step.total} steps ok · {step.latency_ms} ms
          </p>
          <pre>{step.answer}</pre>
        </>
      );
    case "error":
      return <p className="banner">{step.message}</p>;
  }
}
